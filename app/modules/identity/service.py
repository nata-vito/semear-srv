import httpx
import jwt
from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import normalize_phone_e164
from app.core.exceptions import DomainException
from app.core.security import create_access_token, decode_token
from app.modules.audit.service import record_audit_log
from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.identity.repository import IdentityRepository
from app.modules.identity.schemas import (
    AuthTokenResponse,
    DevGoogleLoginRequest,
    OnboardingRequest,
    PendingTicketSummary,
    SessionUserResponse,
)
from app.modules.notifications.service import notify_church_admins
from app.modules.tenants.models import Tenant
from app.modules.tickets.models import AdminAccessTicket, TicketStatus


async def verify_google_id_token(id_token: str) -> dict[str, str]:
    """Verify Google ID token via Google's tokeninfo endpoint."""
    settings = get_settings()
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            "https://oauth2.googleapis.com/tokeninfo",
            params={"id_token": id_token},
        )
    if resp.status_code != 200:
        raise DomainException(
            message="Token do Google inválido ou expirado.",
            code="INVALID_GOOGLE_TOKEN",
            status_code=status.HTTP_401_UNAUTHORIZED,
            hint="Tente entrar com sua conta Google novamente.",
        )

    data = resp.json()
    if settings.APP_ENV == "production" and not settings.GOOGLE_CLIENT_ID:
        raise DomainException(
            message="Login com Google não configurado no servidor.",
            code="GOOGLE_OAUTH_NOT_CONFIGURED",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if settings.GOOGLE_CLIENT_ID and data.get("aud") != settings.GOOGLE_CLIENT_ID:
        raise DomainException(
            message="Token do Google não pertence a esta aplicação.",
            code="GOOGLE_AUDIENCE_MISMATCH",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    if str(data.get("email_verified", "")).lower() != "true":
        raise DomainException(
            message="O e-mail da conta Google precisa estar verificado.",
            code="GOOGLE_EMAIL_NOT_VERIFIED",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    return {
        "sub": data["sub"],
        "email": data["email"].lower(),
        "name": data.get("name") or data["email"].split("@")[0],
        "picture": data.get("picture"),
    }


async def _build_session_response(
    db: AsyncSession,
    *,
    user: User,
    tenant: Tenant,
    membership: TenantMembership,
) -> SessionUserResponse:
    repo = IdentityRepository(db)
    pending_ticket = await repo.get_pending_admin_ticket(tenant.id, user.id)
    latest_ticket = await repo.get_latest_admin_ticket(tenant.id, user.id)

    def _to_summary(t: AdminAccessTicket | None) -> PendingTicketSummary | None:
        if t is None:
            return None
        return PendingTicketSummary(
            ticket_id=t.id,
            status=t.status.value,
            requested_role=t.requested_role.value,
            justification=t.justification,
            review_notes=t.review_notes,
            reviewed_at=t.reviewed_at,
        )

    return SessionUserResponse(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        avatar_url=user.avatar_url,
        phone=user.phone,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        role=membership.role.value,
        congregation=membership.congregation,
        onboarding_completed=membership.onboarding_completed,
        is_first_access=not membership.onboarding_completed,
        pending_admin_ticket=_to_summary(pending_ticket),
        latest_admin_ticket=_to_summary(latest_ticket),
    )


async def authenticate_with_google_profile(
    db: AsyncSession,
    *,
    tenant: Tenant,
    google_sub: str,
    email: str,
    full_name: str,
    avatar_url: str | None = None,
) -> AuthTokenResponse:
    repo = IdentityRepository(db)
    normalized_email = email.lower().strip()

    user = await repo.get_user_by_google_sub(google_sub)
    if user is None:
        user = await repo.get_user_by_email(normalized_email)
        if user is not None:
            # Bind pre-registered admin (google_sub='pending:...') on first real Google sign-in
            user.google_sub = google_sub
            if avatar_url:
                user.avatar_url = avatar_url
        else:
            user = User(
                google_sub=google_sub,
                email=normalized_email,
                full_name=full_name.strip(),
                avatar_url=avatar_url,
                is_active=True,
            )
            db.add(user)
            await db.flush()

    membership = await repo.get_membership(tenant.id, user.id)
    if membership is None:
        membership = TenantMembership(
            tenant_id=tenant.id,
            user_id=user.id,
            role=TenantRole.MEMBER,
            onboarding_completed=False,
            is_active=True,
        )
        db.add(membership)
        await db.flush()

    await db.commit()

    access_token = create_access_token(
        subject=user.id,
        extra_claims={"tenant_id": tenant.id, "role": membership.role.value},
    )
    session_data = await _build_session_response(
        db,
        user=user,
        tenant=tenant,
        membership=membership,
    )
    return AuthTokenResponse(access_token=access_token, session=session_data)


async def dev_google_login(
    db: AsyncSession,
    *,
    tenant: Tenant,
    payload: DevGoogleLoginRequest,
) -> AuthTokenResponse:
    settings = get_settings()
    if settings.APP_ENV not in ("development", "test"):
        raise DomainException(
            message="Login simulado não é permitido em produção.",
            code="DEV_AUTH_DISABLED",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    email = str(payload.email).lower()
    sub = payload.google_sub or f"dev-google:{email}"
    return await authenticate_with_google_profile(
        db,
        tenant=tenant,
        google_sub=sub,
        email=email,
        full_name=payload.full_name,
    )


async def complete_onboarding(
    db: AsyncSession,
    *,
    tenant: Tenant,
    user: User,
    membership: TenantMembership,
    payload: OnboardingRequest,
) -> SessionUserResponse:
    repo = IdentityRepository(db)

    user.full_name = payload.full_name.strip()
    user.phone = normalize_phone_e164(payload.phone)
    membership.congregation = payload.congregation.strip() if payload.congregation else None
    membership.onboarding_completed = True

    if payload.request_admin_access and membership.role != TenantRole.CHURCH_ADMIN:
        existing_ticket = await repo.get_pending_admin_ticket(tenant.id, user.id)
        if existing_ticket is None:
            ticket = AdminAccessTicket(
                tenant_id=tenant.id,
                requester_user_id=user.id,
                requested_role=TenantRole.CHURCH_ADMIN,
                status=TicketStatus.PENDING,
                justification=(
                    payload.admin_justification.strip()
                    if payload.admin_justification
                    else "Solicitação de acesso administrativo no primeiro acesso."
                ),
            )
            db.add(ticket)
            await db.flush()
            await record_audit_log(
                db,
                tenant_id=tenant.id,
                actor_user_id=user.id,
                action="ADMIN_TICKET_CREATED",
                entity_type="AdminAccessTicket",
                entity_id=ticket.id,
                after_data={
                    "requested_role": ticket.requested_role.value,
                    "justification": ticket.justification,
                },
            )
            await notify_church_admins(
                db,
                tenant_id=tenant.id,
                kind="ADMIN_TICKET_CREATED",
                title="Nova solicitação de acesso ADM",
                body=f"{user.full_name} solicitou acesso administrativo no cadastro inicial.",
                link_path="/admin/tickets",
            )

    await db.commit()
    return await _build_session_response(
        db,
        user=user,
        tenant=tenant,
        membership=membership,
    )


async def get_current_session(
    db: AsyncSession,
    *,
    tenant: Tenant,
    user: User,
    membership: TenantMembership,
) -> SessionUserResponse:
    return await _build_session_response(
        db,
        user=user,
        tenant=tenant,
        membership=membership,
    )


async def refresh_access_session(
    db: AsyncSession,
    *,
    tenant: Tenant,
    refresh_token: str | None,
) -> AuthTokenResponse:
    if not refresh_token:
        raise DomainException(
            message="Refresh token ausente.",
            code="REFRESH_TOKEN_MISSING",
            status_code=status.HTTP_401_UNAUTHORIZED,
            hint="Realize login novamente.",
        )

    try:
        payload = decode_token(refresh_token)
        user_id = payload.get("sub")
        if not user_id or payload.get("type") != "refresh":
            raise ValueError("Invalid refresh token")
    except (jwt.PyJWTError, ValueError) as exc:
        raise DomainException(
            message="Sessão expirada. Faça login novamente.",
            code="INVALID_REFRESH_TOKEN",
            status_code=status.HTTP_401_UNAUTHORIZED,
        ) from exc

    token_tenant_id = payload.get("tenant_id")
    if token_tenant_id and token_tenant_id != tenant.id:
        raise DomainException(
            message="Refresh token pertence a outra igreja.",
            code="TENANT_TOKEN_MISMATCH",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    user_res = await db.execute(select(User).where(User.id == user_id, User.is_active.is_(True)))
    user = user_res.scalar_one_or_none()
    if user is None:
        raise DomainException(
            message="Usuário não encontrado ou inativo.",
            code="USER_NOT_FOUND",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    repo = IdentityRepository(db)
    membership = await repo.get_membership(tenant.id, user.id)
    if membership is None or not membership.is_active:
        raise DomainException(
            message="Vínculo com a igreja não encontrado.",
            code="MEMBERSHIP_NOT_FOUND",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    new_access_token = create_access_token(
        subject=user.id,
        extra_claims={"tenant_id": tenant.id, "role": membership.role.value},
    )
    session_data = await _build_session_response(
        db,
        user=user,
        tenant=tenant,
        membership=membership,
    )
    return AuthTokenResponse(access_token=new_access_token, session=session_data)
