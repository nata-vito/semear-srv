from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_tenant, require_church_admin
from app.modules.audit.schemas import AuditLogItemResponse
from app.modules.audit.service import export_audit_logs_csv, list_audit_logs
from app.modules.identity.models import TenantMembership
from app.modules.tenants.models import Tenant

router = APIRouter(prefix="/audit", tags=["Audit Trail"])


@router.get(
    "/logs",
    response_model=list[AuditLogItemResponse],
    operation_id="audit_list_logs",
    summary="ADM consulta a trilha imutável de auditoria da igreja",
)
async def list_audit_logs_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    action: Annotated[str | None, Query()] = None,
    entity_type: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditLogItemResponse]:
    return await list_audit_logs(
        db=db,
        tenant_id=tenant.id,
        action=action,
        entity_type=entity_type,
        search=search,
        limit=limit,
    )


@router.get(
    "/logs/export",
    operation_id="audit_export_logs_csv",
    summary="ADM exporta a trilha de auditoria da igreja em CSV",
)
async def export_audit_logs_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    action: Annotated[str | None, Query()] = None,
    entity_type: Annotated[str | None, Query()] = None,
) -> Response:
    csv_bytes = await export_audit_logs_csv(
        db=db,
        tenant_id=tenant.id,
        church_name=tenant.name,
        action=action,
        entity_type=entity_type,
    )
    filename = f"auditoria_{tenant.slug}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
