import csv
import io
import json

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import emit_log
from app.modules.audit.models import AuditLog
from app.modules.audit.schemas import AuditLogItemResponse
from app.modules.identity.models import User


async def record_audit_log(
    db: AsyncSession,
    *,
    tenant_id: str | None,
    actor_user_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str,
    before_data: dict | None = None,
    after_data: dict | None = None,
) -> AuditLog:
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_data=before_data,
        after_data=after_data,
    )
    db.add(entry)
    emit_log(
        "audit.recorded",
        category="audit",
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        audit_tenant_id=tenant_id,
        actor_user_id=actor_user_id,
    )
    return entry


async def list_audit_logs(
    db: AsyncSession,
    *,
    tenant_id: str,
    action: str | None = None,
    entity_type: str | None = None,
    search: str | None = None,
    limit: int = 100,
) -> list[AuditLogItemResponse]:
    stmt = (
        select(AuditLog, User.full_name, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.tenant_id == tenant_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    if action and action.strip():
        stmt = stmt.where(AuditLog.action == action.strip())
    if entity_type and entity_type.strip():
        stmt = stmt.where(AuditLog.entity_type == entity_type.strip())
    if search and search.strip():
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                AuditLog.action.ilike(q),
                AuditLog.entity_type.ilike(q),
                AuditLog.entity_id.ilike(q),
                User.full_name.ilike(q),
                User.email.ilike(q),
            )
        )

    res = await db.execute(stmt)
    return [
        AuditLogItemResponse(
            log_id=log.id,
            action=log.action,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            actor_user_id=log.actor_user_id,
            actor_name=actor_name,
            actor_email=actor_email,
            before_data=log.before_data,
            after_data=log.after_data,
            created_at=log.created_at,
        )
        for log, actor_name, actor_email in res.all()
    ]


async def export_audit_logs_csv(
    db: AsyncSession,
    *,
    tenant_id: str,
    church_name: str,
    action: str | None = None,
    entity_type: str | None = None,
) -> bytes:
    logs = await list_audit_logs(
        db,
        tenant_id=tenant_id,
        action=action,
        entity_type=entity_type,
        limit=1000,
    )
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Relatório de Auditoria (AuditLog)", church_name])
    writer.writerow(["Data/Hora", "Ação", "Entidade", "ID Entidade", "Usuário", "Antes", "Depois"])
    for item in logs:
        actor = item.actor_name or item.actor_email or "Sistema"
        before_json = json.dumps(item.before_data, ensure_ascii=False) if item.before_data else ""
        after_json = json.dumps(item.after_data, ensure_ascii=False) if item.after_data else ""
        writer.writerow([
            item.created_at.isoformat(),
            item.action,
            item.entity_type,
            item.entity_id,
            actor,
            before_json,
            after_json,
        ])
    return buf.getvalue().encode("utf-8-sig")
