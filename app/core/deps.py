import re
from typing import Annotated

import jwt
from fastapi import Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import DomainException, TenantNotFoundException
from app.core.logging import emit_log, set_log_context
from app.core.security import decode_token
from app.core.tenant import extract_request_domain
from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.tenants.models import Tenant
from app.modules.tenants.repository import TenantRepository

ACCESS_COOKIE_NAME = "semear_access_token"
REFRESH_COOKIE_NAME = "semear_refresh_token"


def normalize_phone_e164(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if len(digits) in (10, 11):
        return f"+55{digits}"
    if digits.startswith("55") and len(digits) in (12, 13):
        return f"+{digits}"
    return f"+{digits}"


async def get_current_tenant(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Tenant:
    domain = extract_request_domain(request)
    repo = TenantRepository(db)
    tenant = await repo.get_active_by_verified_domain(domain)
    if tenant is None:
        raise TenantNotFoundException(domain)
    set_log_context(tenant_id=tenant.id)
    return tenant


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    token: str | None = None
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    elif ACCESS_COOKIE_NAME in request.cookies:
        token = request.cookies.get(ACCESS_COOKIE_NAME)

    if not token:
        raise DomainException(
            message="Autenticação necessária.",
            code="UNAUTHORIZED",
            status_code=status.HTTP_401_UNAUTHORIZED,
            hint="Faça login via Google OAuth ou envie Authorization: Bearer <token>.",
        )

    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        if not user_id or payload.get("type") != "access":
            raise ValueError("Invalid token claims")
    except (jwt.PyJWTError, ValueError) as exc:
        raise DomainException(
            message="Token de sessão inválido ou expirado.",
            code="INVALID_TOKEN",
            status_code=status.HTTP_401_UNAUTHORIZED,
            hint="Realize o login novamente para renovar sua sessão.",
        ) from exc

    request.state.access_token_payload = payload

    result = await db.execute(select(User).where(User.id == user_id, User.is_active.is_(True)))
    user = result.scalar_one_or_none()
    if user is None:
        raise DomainException(
            message="Usuário não encontrado ou inativo.",
            code="USER_NOT_FOUND",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    set_log_context(user_id=user.id)
    return user


async def get_current_membership(
    request: Request,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TenantMembership:
    payload = getattr(request.state, "access_token_payload", None) or {}
    token_tenant_id = payload.get("tenant_id")
    if token_tenant_id and token_tenant_id != tenant.id:
        emit_log(
            "auth.token_mismatch",
            level="WARNING",
            category="auth",
            token_tenant_id=token_tenant_id,
            target_tenant_id=tenant.id,
        )
        raise DomainException(
            message="Token de sessão não pertence a esta igreja.",
            code="TENANT_TOKEN_MISMATCH",
            status_code=status.HTTP_401_UNAUTHORIZED,
            hint="Realize login novamente no domínio da sua igreja.",
        )

    stmt = select(TenantMembership).where(
        TenantMembership.tenant_id == tenant.id,
        TenantMembership.user_id == user.id,
        TenantMembership.is_active.is_(True),
    )
    result = await db.execute(stmt)
    membership = result.scalar_one_or_none()
    if membership is None:
        raise DomainException(
            message="Usuário não possui vínculo ativo com esta igreja.",
            code="MEMBERSHIP_NOT_FOUND",
            status_code=status.HTTP_403_FORBIDDEN,
            hint="Acesse o login pelo domínio da sua igreja para criar seu cadastro.",
        )
    set_log_context(role=membership.role.value)
    return membership


async def require_church_admin(
    membership: Annotated[TenantMembership, Depends(get_current_membership)],
) -> TenantMembership:
    if membership.role != TenantRole.CHURCH_ADMIN:
        raise DomainException(
            message="Acesso restrito a administradores da igreja.",
            code="FORBIDDEN_ADMIN_ONLY",
            status_code=status.HTTP_403_FORBIDDEN,
            hint="Solicite acesso administrativo no seu perfil para aprovação no painel de tickets.",
        )
    return membership
