import json
from datetime import UTC, date, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import (
    get_current_tenant,
    normalize_phone_e164,
    require_church_admin,
)
from app.core.exceptions import DomainException
from app.core.logging import emit_log, mask_phone
from app.modules.identity.models import TenantMembership
from app.modules.tenants.models import Tenant
from app.modules.whatsapp_bot.engine import generate_proactive_summary, process_inbound_event
from app.modules.whatsapp_bot.meta_client import (
    InboundEvent,
    InboundMedia,
    parse_meta_webhook_payload,
    send_meta_reply,
    verify_meta_signature,
)
from app.modules.whatsapp_bot.models import PendingMediaStatus, SessionState, WhatsAppSession
from app.modules.whatsapp_bot.repository import WhatsAppBotRepository
from app.modules.whatsapp_bot.schemas import (
    ProactiveSummaryResponse,
    SimulatorTurnResponse,
    WhatsAppBotStatusResponse,
    WhatsAppLogItemResponse,
)

router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Global Bot"])


def _ensure_simulator_enabled() -> None:
    if get_settings().APP_ENV.strip().lower() not in ("development", "test"):
        raise DomainException(
            message="O simulador do WhatsApp está desabilitado neste ambiente.",
            code="SIMULATOR_DISABLED",
            status_code=status.HTTP_403_FORBIDDEN,
        )


async def _ensure_simulator_phone_allowed_for_tenant(
    repo: WhatsAppBotRepository,
    *,
    phone_e164: str,
    tenant_id: str,
) -> None:
    memberships = await repo.find_memberships_by_phone(phone_e164)
    if memberships and all(t.id != tenant_id for _u, _m, t in memberships):
        raise DomainException(
            message="Este telefone pertence exclusivamente a outra igreja.",
            code="SIMULATOR_PHONE_CROSS_TENANT",
            status_code=status.HTTP_403_FORBIDDEN,
            hint="Use o telefone de um membro da sua igreja ou um número ainda não cadastrado.",
        )


@router.get(
    "/webhook",
    response_class=PlainTextResponse,
    operation_id="whatsapp_webhook_verify",
    summary="Desafio de verificação do webhook oficial Meta WhatsApp Cloud API",
)
async def verify_webhook_endpoint(
    hub_mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    hub_verify_token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    hub_challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> PlainTextResponse:
    settings = get_settings()
    if hub_mode == "subscribe" and hub_verify_token == settings.WHATSAPP_VERIFY_TOKEN:
        return PlainTextResponse(content=hub_challenge or "", status_code=status.HTTP_200_OK)
    raise DomainException(
        message="Token de verificação do webhook Meta inválido.",
        code="WHATSAPP_VERIFY_FAILED",
        status_code=status.HTTP_403_FORBIDDEN,
    )


@router.post(
    "/webhook",
    operation_id="whatsapp_webhook_receive",
    summary="Recebe mensagens e fotos no número único global Semear via Meta WhatsApp Cloud API",
)
async def receive_webhook_endpoint(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
) -> dict:
    raw_body = await request.body()
    settings = get_settings()
    if not verify_meta_signature(
        raw_body,
        x_hub_signature_256,
        settings.WHATSAPP_APP_SECRET,
        app_env=settings.APP_ENV,
    ):
        raise DomainException(
            message="Assinatura Meta Cloud API inválida.",
            code="WHATSAPP_SIGNATURE_INVALID",
            status_code=status.HTTP_403_FORBIDDEN,
        )

    payload = json.loads(raw_body.decode("utf-8") or "{}")
    events = parse_meta_webhook_payload(payload)
    processed = 0
    for event in events:
        turn = await process_inbound_event(db, event)
        for reply in turn.replies:
            await send_meta_reply(turn.phone_e164, reply)
        processed += 1
    emit_log("whatsapp.webhook.received", category="whatsapp", events_processed=processed)
    return {"status": "ok", "processed": processed}


@router.get(
    "/admin/status",
    response_model=WhatsAppBotStatusResponse,
    operation_id="whatsapp_admin_status",
    summary="ADM consulta o status do Bot Global WhatsApp na igreja atual",
)
async def whatsapp_admin_status_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> WhatsAppBotStatusResponse:
    settings = get_settings()
    repo = WhatsAppBotRepository(db)
    sessions_count, queued_count, messages_count = await repo.get_status_counts_for_tenant(tenant.id)
    mode = (
        "META_CLOUD_API"
        if (settings.WHATSAPP_ACCESS_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID)
        else "SIMULATOR"
    )
    return WhatsAppBotStatusResponse(
        mode=mode,
        display_number=settings.WHATSAPP_BOT_DISPLAY_NUMBER,
        webhook_path=f"{settings.API_V1_PREFIX}/whatsapp/webhook",
        active_sessions_count=sessions_count,
        queued_media_count=queued_count,
        messages_count=messages_count,
        tenant_name=tenant.name,
    )


@router.get(
    "/admin/logs",
    response_model=list[WhatsAppLogItemResponse],
    operation_id="whatsapp_admin_logs",
    summary="ADM lista o histórico recente de interações WhatsApp da igreja",
)
async def whatsapp_admin_logs_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[WhatsAppLogItemResponse]:
    repo = WhatsAppBotRepository(db)
    rows = await repo.list_logs_for_tenant(tenant.id, limit=limit)
    return [
        WhatsAppLogItemResponse(
            log_id=r.id,
            phone_e164=r.phone_e164,
            direction=r.direction.value,
            message_type=r.message_type,
            content_text=r.content_text,
            interactive_payload=r.interactive_payload,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post(
    "/admin/proactive-summary",
    response_model=ProactiveSummaryResponse,
    operation_id="whatsapp_admin_proactive_summary",
    summary="Gera e envia o resumo financeiro proativo para os ADMs da igreja",
)
async def whatsapp_proactive_summary_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> ProactiveSummaryResponse:
    today = date.today()
    return await generate_proactive_summary(
        db,
        tenant=tenant,
        year=year or today.year,
        month=month or today.month,
    )


@router.post(
    "/simulator/message",
    response_model=SimulatorTurnResponse,
    operation_id="whatsapp_simulator_message",
    summary="Simula uma mensagem (texto, foto/PDF, áudio ou clique de botão) no Bot Global",
)
async def whatsapp_simulator_message_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    sender_phone: Annotated[str, Form()],
    text: Annotated[str | None, Form()] = None,
    action_id: Annotated[str | None, Form()] = None,
    audio_transcript: Annotated[str | None, Form()] = None,
    media: Annotated[UploadFile | None, File()] = None,
) -> SimulatorTurnResponse:
    _ensure_simulator_enabled()
    phone_e164 = normalize_phone_e164(sender_phone)
    if not phone_e164:
        raise DomainException(
            message="Telefone do remetente inválido.",
            code="INVALID_PHONE",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    repo = WhatsAppBotRepository(db)
    await _ensure_simulator_phone_allowed_for_tenant(
        repo,
        phone_e164=phone_e164,
        tenant_id=tenant.id,
    )

    inbound_media: InboundMedia | None = None
    msg_type = "text"
    if action_id:
        msg_type = "interactive"
    elif media is not None and media.filename:
        raw_bytes = await media.read()
        content_type = media.content_type or "application/octet-stream"
        msg_type = "document" if "pdf" in content_type.lower() else "image"
        inbound_media = InboundMedia(
            media_id=None,
            data=raw_bytes,
            filename=media.filename,
            content_type=content_type,
        )
    elif audio_transcript is not None:
        msg_type = "audio"

    event = InboundEvent(
        sender_phone=phone_e164,
        external_message_id=f"sim_{uuid4()}",
        message_type=msg_type,
        text=text,
        action_id=action_id,
        media=inbound_media,
        audio_transcript=audio_transcript,
    )
    turn = await process_inbound_event(db, event)
    emit_log(
        "whatsapp.simulator.turn",
        category="whatsapp",
        phone_masked=mask_phone(turn.phone_e164),
        message_type=msg_type,
        session_state=turn.session_state,
        resolved_tenant_id=turn.resolved_tenant_id,
        created_transaction_id=turn.created_transaction_id,
        replies_count=len(turn.replies),
    )
    return turn


@router.post(
    "/simulator/reset",
    operation_id="whatsapp_simulator_reset",
    summary="Reinicia a sessão do simulador WhatsApp para um número",
)
async def whatsapp_simulator_reset_endpoint(
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    _admin: Annotated[TenantMembership, Depends(require_church_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    sender_phone: Annotated[str, Form()],
) -> dict:
    _ensure_simulator_enabled()
    phone_e164 = normalize_phone_e164(sender_phone)
    if not phone_e164:
        raise DomainException(
            message="Telefone inválido.",
            code="INVALID_PHONE",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    repo = WhatsAppBotRepository(db)
    await _ensure_simulator_phone_allowed_for_tenant(
        repo,
        phone_e164=phone_e164,
        tenant_id=tenant.id,
    )

    sess_res = await db.execute(
        select(WhatsAppSession).where(WhatsAppSession.phone_e164 == phone_e164)
    )
    session = sess_res.scalar_one_or_none()
    if session is not None:
        session.active_tenant_id = None
        session.state = SessionState.IDLE
        session.context_data = {}
        session.last_interaction_at = datetime.now(UTC)
        for media_item in await repo.list_queued_media(session.id):
            media_item.status = PendingMediaStatus.DISCARDED
        await db.commit()

    return {"status": "reset", "phone_e164": phone_e164}
