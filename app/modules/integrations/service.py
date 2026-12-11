import hashlib
import secrets
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import normalize_phone_e164
from app.core.exceptions import DomainException
from app.modules.audit.service import record_audit_log
from app.modules.identity.models import IntegrationApiKey, TenantMembership, User
from app.modules.integrations.schemas import (
    AVAILABLE_SCOPES,
    ApiKeyItemResponse,
    CreateApiKeyRequest,
    CreateApiKeyResponse,
    MemberLookupResponse,
)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    token = secrets.token_urlsafe(32)
    raw_key = f"smr_live_{token}"
    prefix = raw_key[:16]
    return raw_key, prefix, hash_api_key(raw_key)


async def create_api_key(
    db: AsyncSession,
    *,
    tenant_id: str,
    admin: User,
    payload: CreateApiKeyRequest,
) -> CreateApiKeyResponse:
    invalid = [s for s in payload.scopes if s not in AVAILABLE_SCOPES]
    if invalid:
        raise DomainException(
            message=f"Escopo(s) inválido(s): {', '.join(invalid)}.",
            code="INVALID_API_KEY_SCOPE",
            status_code=status.HTTP_400_BAD_REQUEST,
            hint=f"Escopos permitidos: {', '.join(AVAILABLE_SCOPES)}.",
        )

    raw_key, prefix, key_hash = generate_api_key()
    record = IntegrationApiKey(
        tenant_id=tenant_id,
        name=payload.name.strip(),
        key_prefix=prefix,
        key_hash=key_hash,
        scopes=list(dict.fromkeys(payload.scopes)),
        created_by_user_id=admin.id,
        is_active=True,
    )
    db.add(record)
    await db.flush()

    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="API_KEY_CREATED",
        entity_type="IntegrationApiKey",
        entity_id=record.id,
        after_data={"name": record.name, "key_prefix": record.key_prefix, "scopes": record.scopes},
    )
    await db.commit()

    return CreateApiKeyResponse(
        key_id=record.id,
        name=record.name,
        key_prefix=record.key_prefix,
        scopes=record.scopes,
        is_active=record.is_active,
        last_used_at=record.last_used_at,
        created_at=record.created_at,
        raw_api_key=raw_key,
    )


async def list_api_keys(
    db: AsyncSession,
    *,
    tenant_id: str,
) -> list[ApiKeyItemResponse]:
    stmt = (
        select(IntegrationApiKey)
        .where(IntegrationApiKey.tenant_id == tenant_id)
        .order_by(IntegrationApiKey.created_at.desc())
    )
    result = await db.execute(stmt)
    return [
        ApiKeyItemResponse(
            key_id=k.id,
            name=k.name,
            key_prefix=k.key_prefix,
            scopes=k.scopes,
            is_active=k.is_active,
            last_used_at=k.last_used_at,
            created_at=k.created_at,
        )
        for k in result.scalars().all()
    ]


async def revoke_api_key(
    db: AsyncSession,
    *,
    tenant_id: str,
    key_id: str,
    admin: User,
) -> ApiKeyItemResponse:
    stmt = select(IntegrationApiKey).where(
        IntegrationApiKey.id == key_id,
        IntegrationApiKey.tenant_id == tenant_id,
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if record is None:
        raise DomainException(
            message="API Key não encontrada nesta igreja.",
            code="API_KEY_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    record.is_active = False
    await record_audit_log(
        db,
        tenant_id=tenant_id,
        actor_user_id=admin.id,
        action="API_KEY_REVOKED",
        entity_type="IntegrationApiKey",
        entity_id=record.id,
        after_data={"is_active": False},
    )
    await db.commit()

    return ApiKeyItemResponse(
        key_id=record.id,
        name=record.name,
        key_prefix=record.key_prefix,
        scopes=record.scopes,
        is_active=record.is_active,
        last_used_at=record.last_used_at,
        created_at=record.created_at,
    )


async def authenticate_api_key(
    db: AsyncSession,
    *,
    raw_key: str | None,
    required_scopes: tuple[str, ...],
) -> IntegrationApiKey:
    if not raw_key:
        raise DomainException(
            message="Cabeçalho X-API-Key obrigatório para endpoints de integração.",
            code="API_KEY_MISSING",
            status_code=status.HTTP_401_UNAUTHORIZED,
            hint="Gere uma chave em /admin/configuracoes e envie no header X-API-Key.",
        )

    key_hash = hash_api_key(raw_key.strip())
    stmt = select(IntegrationApiKey).where(
        IntegrationApiKey.key_hash == key_hash,
        IntegrationApiKey.is_active.is_(True),
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if record is None:
        raise DomainException(
            message="API Key inválida ou revogada.",
            code="INVALID_API_KEY",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    if required_scopes and not any(s in record.scopes for s in required_scopes):
        raise DomainException(
            message="Esta API Key não possui permissão (escopo) para esta operação.",
            code="API_KEY_FORBIDDEN_SCOPE",
            status_code=status.HTTP_403_FORBIDDEN,
            hint=f"Escopo necessário: {' ou '.join(required_scopes)}.",
        )

    record.last_used_at = datetime.now(UTC)
    await db.flush()
    return record


async def lookup_member_by_phone(
    db: AsyncSession,
    *,
    tenant_id: str,
    raw_phone: str,
) -> tuple[User, TenantMembership]:
    normalized = normalize_phone_e164(raw_phone)
    if not normalized:
        raise DomainException(
            message="Telefone inválido.",
            code="INVALID_PHONE",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    stmt = (
        select(User, TenantMembership)
        .join(TenantMembership, TenantMembership.user_id == User.id)
        .where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.is_active.is_(True),
            User.phone == normalized,
            User.is_active.is_(True),
        )
    )
    result = await db.execute(stmt)
    row = result.first()
    if row is None:
        raise DomainException(
            message=f"Nenhum membro cadastrado encontrado com o telefone {normalized}.",
            code="MEMBER_NOT_FOUND_BY_PHONE",
            status_code=status.HTTP_404_NOT_FOUND,
            hint="Peça ao membro para completar o cadastro inicial no portal da igreja.",
        )
    return row[0], row[1]


def to_member_lookup_response(user: User, membership: TenantMembership) -> MemberLookupResponse:
    return MemberLookupResponse(
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        phone=user.phone,
        congregation=membership.congregation,
        role=membership.role.value,
    )
