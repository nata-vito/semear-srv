from fastapi import APIRouter

from app.modules.ai.router import router as ai_router
from app.modules.audit.router import router as audit_router
from app.modules.finance.router import router as finance_router
from app.modules.governance.router import router as governance_router
from app.modules.health.router import router as health_router
from app.modules.identity.router import router as identity_router
from app.modules.integrations.router import router as integrations_router
from app.modules.notifications.router import router as notifications_router
from app.modules.tenants.router import router as tenants_router
from app.modules.tickets.router import router as tickets_router
from app.modules.whatsapp_bot.router import router as whatsapp_bot_router

# Single plugin-style registry: to add a new independent feature module,
# create `app/modules/<feature>/` and register its router and models here.
MODULE_ROUTERS: list[APIRouter] = [
    health_router,
    tenants_router,
    identity_router,
    tickets_router,
    finance_router,
    governance_router,
    integrations_router,
    whatsapp_bot_router,
    audit_router,
    notifications_router,
    ai_router,
]


def load_all_models() -> None:
    """Import all module models so SQLAlchemy Base.metadata & Alembic discover every table."""
    import app.modules.audit.models
    import app.modules.finance.models
    import app.modules.governance.models
    import app.modules.identity.models
    import app.modules.notifications.models
    import app.modules.tenants.models
    import app.modules.tickets.models
    import app.modules.whatsapp_bot.models  # noqa: F401


def build_v1_router() -> APIRouter:
    api_router = APIRouter()
    for module_router in MODULE_ROUTERS:
        api_router.include_router(module_router)
    return api_router
