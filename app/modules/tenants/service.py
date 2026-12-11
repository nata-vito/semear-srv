from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import normalize_phone_e164
from app.core.exceptions import DomainException
from app.core.tenant import (
    get_cached_tenant_config,
    invalidate_tenant_cache,
    set_cached_tenant_config,
)
from app.modules.audit.service import record_audit_log
from app.modules.finance.models import Category, TransactionKind
from app.modules.identity.models import TenantMembership, TenantRole, User
from app.modules.tenants.models import CustomDomain, DomainVerificationStatus, Tenant
from app.modules.tenants.repository import TenantRepository
from app.modules.tenants.schemas import (
    ChurchSummaryResponse,
    PublicTenantConfigResponse,
    RegisterChurchRequest,
    RegisterChurchResponse,
    TenantThemeSchema,
    UpdateChurchBrandingRequest,
)

DEFAULT_CATEGORIES: list[tuple[str, TransactionKind]] = [
    ("Dízimo", TransactionKind.INCOME),
    ("Oferta", TransactionKind.INCOME),
    ("Missões", TransactionKind.INCOME),
    ("Campanhas", TransactionKind.INCOME),
    ("Aluguel", TransactionKind.EXPENSE),
    ("Energia e Água", TransactionKind.EXPENSE),
    ("Manutenção", TransactionKind.EXPENSE),
    ("Ação Social", TransactionKind.EXPENSE),
]


async def resolve_public_tenant_config(
    db: AsyncSession,
    domain: str,
) -> PublicTenantConfigResponse:
    cached = get_cached_tenant_config(domain)
    if cached:
        return PublicTenantConfigResponse(**cached)

    repo = TenantRepository(db)
    tenant = await repo.get_active_by_verified_domain(domain)

    if tenant is None:
        return PublicTenantConfigResponse(
            tenant_id=None,
            name="Semear — Gestão de Dízimos e Ofertas",
            slug="semear",
            domain=domain,
            is_platform_default=True,
            theme=TenantThemeSchema(
                primary_color="#1E40AF",
                secondary_color="#0F172A",
                accent_color="#10B981",
                logo_url=None,
                favicon_url=None,
            ),
        )

    response = PublicTenantConfigResponse(
        tenant_id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        domain=domain,
        is_platform_default=False,
        theme=TenantThemeSchema(
            primary_color=tenant.primary_color,
            secondary_color=tenant.secondary_color,
            accent_color=tenant.accent_color,
            logo_url=tenant.logo_url,
            favicon_url=tenant.favicon_url,
        ),
    )
    set_cached_tenant_config(domain, response.model_dump())
    return response


async def register_church(
    db: AsyncSession,
    payload: RegisterChurchRequest,
) -> RegisterChurchResponse:
    repo = TenantRepository(db)

    if await repo.get_by_slug(payload.slug):
        raise DomainException(
            message=f"Já existe uma igreja cadastrada com o slug '{payload.slug}'.",
            code="CHURCH_SLUG_EXISTS",
            status_code=status.HTTP_409_CONFLICT,
            hint="Escolha outro slug único para a igreja.",
        )

    if await repo.get_domain(payload.custom_domain):
        raise DomainException(
            message=f"O domínio '{payload.custom_domain}' já está vinculado a outra igreja.",
            code="CUSTOM_DOMAIN_EXISTS",
            status_code=status.HTTP_409_CONFLICT,
            hint="Informe um domínio customizado exclusivo para esta igreja.",
        )

    # Validate hex colors via TenantThemeSchema
    theme = TenantThemeSchema(
        primary_color=payload.primary_color,
        secondary_color=payload.secondary_color,
        accent_color=payload.accent_color,
        logo_url=payload.logo_url,
    )

    tenant = Tenant(
        name=payload.name.strip(),
        slug=payload.slug,
        cnpj=payload.cnpj,
        email=str(payload.email) if payload.email else None,
        phone=normalize_phone_e164(payload.phone),
        city=payload.city,
        state=payload.state.upper() if payload.state else None,
        logo_url=theme.logo_url,
        primary_color=theme.primary_color,
        secondary_color=theme.secondary_color,
        accent_color=theme.accent_color,
        is_active=True,
    )
    db.add(tenant)
    await db.flush()

    # In MVP, auto-verify custom domain so churches can start immediately.
    domain_status = DomainVerificationStatus.VERIFIED
    custom_domain = CustomDomain(
        tenant_id=tenant.id,
        domain=payload.custom_domain,
        is_primary=True,
        verification_status=domain_status,
        verified_at=datetime.now(UTC),
    )
    db.add(custom_domain)

    # Seed default financial categories for the new church
    for cat_name, cat_kind in DEFAULT_CATEGORIES:
        db.add(
            Category(
                tenant_id=tenant.id,
                name=cat_name,
                kind=cat_kind,
                is_system=True,
                is_active=True,
            )
        )

    # Create or reuse initial admin user and grant CHURCH_ADMIN membership
    admin_email = str(payload.initial_admin_email).lower()
    user_result = await db.execute(select(User).where(User.email == admin_email))
    admin_user = user_result.scalar_one_or_none()
    if admin_user is None:
        admin_user = User(
            google_sub=f"pending:{admin_email}",
            email=admin_email,
            full_name=payload.initial_admin_name.strip(),
            is_active=True,
        )
        db.add(admin_user)
        await db.flush()

    db.add(
        TenantMembership(
            tenant_id=tenant.id,
            user_id=admin_user.id,
            role=TenantRole.CHURCH_ADMIN,
            onboarding_completed=True,
            is_active=True,
        )
    )

    await record_audit_log(
        db,
        tenant_id=tenant.id,
        actor_user_id=admin_user.id,
        action="CHURCH_REGISTERED",
        entity_type="Tenant",
        entity_id=tenant.id,
        after_data={"slug": tenant.slug, "custom_domain": payload.custom_domain},
    )

    await db.commit()
    invalidate_tenant_cache(payload.custom_domain)

    return RegisterChurchResponse(
        tenant_id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        custom_domain=custom_domain.domain,
        domain_status=custom_domain.verification_status.value,
        initial_admin_email=admin_user.email,
        theme=theme,
    )


async def list_churches(db: AsyncSession) -> list[ChurchSummaryResponse]:
    repo = TenantRepository(db)
    tenants = await repo.list_active_churches()
    items: list[ChurchSummaryResponse] = []
    for t in tenants:
        primary_domain = next((d.domain for d in t.domains if d.is_primary), None)
        if not primary_domain and t.domains:
            primary_domain = t.domains[0].domain
        items.append(
            ChurchSummaryResponse(
                tenant_id=t.id,
                name=t.name,
                slug=t.slug,
                custom_domain=primary_domain,
                primary_color=t.primary_color,
                city=t.city,
                state=t.state,
            )
        )
    return items


async def update_church_branding(
    db: AsyncSession,
    *,
    tenant: Tenant,
    admin: User,
    payload: UpdateChurchBrandingRequest,
    request_domain: str,
) -> PublicTenantConfigResponse:
    if payload.name is not None:
        tenant.name = payload.name.strip()
    if payload.logo_url is not None:
        tenant.logo_url = payload.logo_url.strip() or None
    if payload.favicon_url is not None:
        tenant.favicon_url = payload.favicon_url.strip() or None
    if payload.primary_color is not None:
        tenant.primary_color = payload.primary_color
    if payload.secondary_color is not None:
        tenant.secondary_color = payload.secondary_color
    if payload.accent_color is not None:
        tenant.accent_color = payload.accent_color
    if payload.city is not None:
        tenant.city = payload.city.strip() or None
    if payload.state is not None:
        tenant.state = payload.state.upper()

    await record_audit_log(
        db,
        tenant_id=tenant.id,
        actor_user_id=admin.id,
        action="CHURCH_BRANDING_UPDATED",
        entity_type="Tenant",
        entity_id=tenant.id,
        after_data={
            "name": tenant.name,
            "primary_color": tenant.primary_color,
            "secondary_color": tenant.secondary_color,
            "accent_color": tenant.accent_color,
            "logo_url": tenant.logo_url,
        },
    )
    await db.commit()
    invalidate_tenant_cache()

    return PublicTenantConfigResponse(
        tenant_id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        domain=request_domain,
        is_platform_default=False,
        theme=TenantThemeSchema(
            primary_color=tenant.primary_color,
            secondary_color=tenant.secondary_color,
            accent_color=tenant.accent_color,
            logo_url=tenant.logo_url,
            favicon_url=tenant.favicon_url,
        ),
    )
