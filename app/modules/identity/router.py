from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import (
    ACCESS_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    get_current_membership,
    get_current_tenant,
    get_current_user,
)
from app.core.logging import emit_log
from app.core.security import create_refresh_token
from app.modules.identity.models import TenantMembership, User
from app.modules.identity.schemas import (
    AuthTokenResponse,
    DevGoogleLoginRequest,
    GoogleLoginRequest,
    OnboardingRequest,
    SessionUserResponse,
)
from app.modules.identity.service import (
    authenticate_with_google_profile,
    complete_onboarding,
    dev_google_login,
    get_current_session,
    refresh_access_session,
    verify_google_id_token,
)
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/auth", tags=["Authentication & Onboarding"])


def _set_auth_cookies(
    response: Response,
    access_token: str,
    user_id: str,
    tenant_id: str,
) -> None:
    settings = get_settings()
    secure = settings.cookie_secure
    samesite = settings.effective_cookie_samesite
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        samesite=samesite,
        secure=secure,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    refresh_token = create_refresh_token(subject=user_id, tenant_id=tenant_id)
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        samesite=samesite,
        secure=secure,
        path=f"{settings.API_V1_PREFIX}/auth",
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
    )


@router.post(
    "/google",
    response_model=AuthTokenResponse,
    operation_id="google_login",
    summary="Autentica via Google OAuth 2.0 (ID Token) na igreja atual",
    description=(
        "Valida o ID Token do Google, identifica se é o primeiro acesso do usuário nesta igreja "
        "e cria a sessão JWT (cookies HttpOnly access + refresh)."
    ),
)
async def google_login_endpoint(
    payload: GoogleLoginRequest,
    response: Response,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthTokenResponse:
    profile = await verify_google_id_token(payload.id_token)
    result = await authenticate_with_google_profile(
        db=db,
        tenant=tenant,
        google_sub=profile["sub"],
        email=profile["email"],
        full_name=profile["name"],
        avatar_url=profile.get("picture"),
    )
    _set_auth_cookies(response, result.access_token, result.session.user_id, tenant.id)
    emit_log(
        "auth.login",
        category="auth",
        provider="google",
        tenant_id=tenant.id,
        user_id=result.session.user_id,
        role=result.session.role,
        is_first_access=result.session.is_first_access,
    )
    return result


@router.post(
    "/dev-google",
    response_model=AuthTokenResponse,
    operation_id="dev_google_login",
    summary="Login Google simulado (apenas desenvolvimento local)",
    description="Permite testar todo o fluxo de primeiro acesso, onboarding e tickets sem credenciais Google.",
)
async def dev_google_login_endpoint(
    payload: DevGoogleLoginRequest,
    response: Response,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthTokenResponse:
    result = await dev_google_login(db=db, tenant=tenant, payload=payload)
    _set_auth_cookies(response, result.access_token, result.session.user_id, tenant.id)
    emit_log(
        "auth.login",
        category="auth",
        provider="dev-google",
        tenant_id=tenant.id,
        user_id=result.session.user_id,
        role=result.session.role,
        is_first_access=result.session.is_first_access,
    )
    return result


@router.post(
    "/refresh",
    response_model=AuthTokenResponse,
    operation_id="refresh_session",
    summary="Renova o token de acesso usando o cookie HttpOnly de refresh",
)
async def refresh_session_endpoint(
    request: Request,
    response: Response,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthTokenResponse:
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    result = await refresh_access_session(
        db=db,
        tenant=tenant,
        refresh_token=refresh_token,
    )
    _set_auth_cookies(response, result.access_token, result.session.user_id, tenant.id)
    emit_log(
        "auth.refresh",
        category="auth",
        tenant_id=tenant.id,
        user_id=result.session.user_id,
        role=result.session.role,
    )
    return result


@router.post(
    "/onboarding",
    response_model=SessionUserResponse,
    operation_id="complete_onboarding",
    summary="Completa o cadastro de primeiro acesso do usuário",
    description=(
        "Salva dados obrigatórios do membro (nome, WhatsApp, congregação). Se `request_admin_access=true`, "
        "abre automaticamente um ticket no painel de aprovação ADM mantendo acesso imediato como membro."
    ),
)
async def complete_onboarding_endpoint(
    payload: OnboardingRequest,
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SessionUserResponse:
    return await complete_onboarding(
        db=db,
        tenant=tenant,
        user=user,
        membership=membership,
        payload=payload,
    )


@router.get(
    "/me",
    response_model=SessionUserResponse,
    operation_id="get_current_session",
    summary="Retorna os dados da sessão atual do usuário na igreja",
)
async def get_me_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[TenantMembership, Depends(get_current_membership)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SessionUserResponse:
    return await get_current_session(
        db=db,
        tenant=tenant,
        user=user,
        membership=membership,
    )


@router.post(
    "/logout",
    operation_id="logout",
    summary="Encerra a sessão atual",
)
async def logout_endpoint(response: Response) -> dict[str, str]:
    settings = get_settings()
    response.delete_cookie(
        key=ACCESS_COOKIE_NAME,
        samesite=settings.effective_cookie_samesite,
        secure=settings.cookie_secure,
    )
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=f"{settings.API_V1_PREFIX}/auth",
        samesite=settings.effective_cookie_samesite,
        secure=settings.cookie_secure,
    )
    emit_log("auth.logout", category="auth")
    return {"status": "logged_out"}
