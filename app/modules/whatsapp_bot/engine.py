import io
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers

from app.core.config import get_settings
from app.core.deps import normalize_phone_e164
from app.core.exceptions import DomainException
from app.core.storage.local import LocalStorageProvider
from app.modules.ai.extractors import extract_receipt_for_tenant
from app.modules.audit.service import record_audit_log
from app.modules.finance.admin_service import (
    _ensure_period_not_closed,
    create_admin_inflow,
    create_admin_outflow,
    get_balance_sheet,
)
from app.modules.finance.models import (
    AttachmentType,
    Category,
    PaymentMethod,
    Transaction,
    TransactionKind,
    TransactionStatus,
)
from app.modules.finance.repository import FinanceRepository, validate_receipt_file
from app.modules.finance.service import create_member_contribution, get_my_evolution
from app.modules.identity.models import TenantRole
from app.modules.tenants.models import Tenant
from app.modules.whatsapp_bot.meta_client import (
    InboundEvent,
    download_meta_media,
    send_meta_reply,
)
from app.modules.whatsapp_bot.models import (
    MessageDirection,
    PendingMediaStatus,
    SessionState,
    WhatsAppPendingMedia,
    WhatsAppSession,
)
from app.modules.whatsapp_bot.nlu import BotIntent, parse_message
from app.modules.whatsapp_bot.repository import WhatsAppBotRepository
from app.modules.whatsapp_bot.schemas import (
    BotActionOption,
    BotReply,
    ProactiveSummaryResponse,
    SimulatorTurnResponse,
)

PAYMENT_LABELS_PT = {
    PaymentMethod.PIX.value: "PIX",
    PaymentMethod.TRANSFER.value: "Transferência",
    PaymentMethod.CARD.value: "Cartão",
    PaymentMethod.CASH_ENVELOPE.value: "Dinheiro / Envelope",
}


def _get_storage() -> LocalStorageProvider:
    return LocalStorageProvider(base_dir=get_settings().LOCAL_STORAGE_PATH)


def _format_brl(value: Decimal | str | float) -> str:
    amount = Decimal(str(value)).quantize(Decimal("0.01"))
    formatted = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatted}"


def _build_upload_file(data: bytes, filename: str, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(data),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


def _category_buttons(categories: list[Category], *, include_outflow_switch: bool = False) -> list[BotActionOption]:
    limit = 2 if include_outflow_switch else 3
    buttons = [
        BotActionOption(id=f"cat:{c.id}", title=c.name[:20])
        for c in categories[:limit]
    ]
    if include_outflow_switch:
        buttons.append(BotActionOption(id="mode:outflow", title="Saída / Despesa"))
    return buttons


def _confirmation_reply(draft: dict, has_media: bool) -> BotReply:
    amount_str = _format_brl(draft["amount"])
    cat_name = draft["category_name"]
    method = PAYMENT_LABELS_PT.get(draft.get("payment_method", "PIX"), "PIX")
    kind = draft.get("kind", "INCOME")
    target_name = draft.get("target_member_name")

    if kind == "EXPENSE":
        lines = [
            "📋 *Confirmar Saída / Despesa?*",
            f"• Categoria: *{cat_name}*",
            f"• Valor: *{amount_str}*",
            f"• Pagamento: {method}",
            f"• Anexo/NF: {'Sim' if has_media else 'Sem anexo'}",
        ]
        confirm_title = "✅ Confirmar Saída"
    else:
        lines = [
            "🙏 *Confirmar Lançamento?*",
            f"• Categoria: *{cat_name}*",
            f"• Valor: *{amount_str}*",
            f"• Forma: {method}",
        ]
        if target_name:
            lines.append(f"• Membro vinculado: *{target_name}* (já confirmado)")
        else:
            lines.append(f"• Comprovante: {'Anexado' if has_media else 'Pendente'}")
        confirm_title = "✅ Confirmar"

    return BotReply(
        text="\n".join(lines),
        buttons=[
            BotActionOption(id="action:confirm", title=confirm_title),
            BotActionOption(id="action:edit", title="✏️ Corrigir"),
            BotActionOption(id="action:cancel", title="❌ Cancelar"),
        ],
    )


def _prompt_for_media_reply(
    *,
    tenant_name: str,
    income_categories: list[Category],
    is_admin: bool,
    queue_pos: int = 1,
) -> BotReply:
    prefix = (
        f"Recebi seu comprovante #{queue_pos} para *{tenant_name}*! 🙏"
        if queue_pos > 1
        else f"Recebi seu comprovante para *{tenant_name}*! 🙏"
    )
    extra = (
        "\n\nComo você é ADM, também pode digitar `saida energia 420` ou tocar em *Saída / Despesa*."
        if is_admin
        else ""
    )
    list_items = [
        BotActionOption(id=f"cat:{c.id}", title=c.name[:24], description="Categoria de entrada")
        for c in income_categories[:9]
    ]
    if is_admin:
        list_items.append(
            BotActionOption(
                id="mode:outflow",
                title="Saída / Nota Fiscal",
                description="Arquivar despesa da igreja",
            )
        )
    return BotReply(
        text=(
            f"{prefix}\n"
            "Informe o valor e o tipo (ex.: `250 dizimo` ou `50 oferta`) "
            f"ou toque na categoria abaixo:{extra}"
        ),
        buttons=_category_buttons(income_categories, include_outflow_switch=is_admin),
        list_title="Escolher categoria" if len(income_categories) > 3 else None,
        list_items=list_items if len(income_categories) > 3 else [],
    )


async def _commit_and_finalize(
    db: AsyncSession,
    *,
    repo: WhatsAppBotRepository,
    session_id: str,
    tenant_id: str | None,
    tenant_name: str | None,
    role: str | None,
    phone_e164: str,
    replies: list[BotReply],
    created_transaction_id: str | None = None,
) -> SimulatorTurnResponse:
    for reply in replies:
        payload = {
            "buttons": [b.model_dump() for b in reply.buttons],
            "list_items": [i.model_dump() for i in reply.list_items],
        }
        await repo.log_message(
            tenant_id=tenant_id,
            phone_e164=phone_e164,
            direction=MessageDirection.OUTBOUND,
            message_type="interactive" if (reply.buttons or reply.list_items) else "text",
            content_text=reply.text,
            interactive_payload=payload if (reply.buttons or reply.list_items) else None,
        )

    await db.commit()
    sess_res = await db.execute(select(WhatsAppSession).where(WhatsAppSession.id == session_id))
    fresh_session = sess_res.scalar_one()
    queued = await repo.list_queued_media(session_id)

    return SimulatorTurnResponse(
        phone_e164=phone_e164,
        resolved_tenant_id=tenant_id,
        resolved_tenant_name=tenant_name,
        resolved_role=role,
        session_state=fresh_session.state.value,
        queued_media_count=len(queued),
        replies=replies,
        created_transaction_id=created_transaction_id,
    )


async def process_inbound_event(
    db: AsyncSession,
    event: InboundEvent,
    *,
    forced_tenant_id: str | None = None,
) -> SimulatorTurnResponse:
    repo = WhatsAppBotRepository(db)
    phone_e164 = normalize_phone_e164(event.sender_phone)
    if not phone_e164:
        raise DomainException(
            message="Número de WhatsApp inválido.",
            code="INVALID_PHONE",
            status_code=400,
        )

    session = await repo.get_or_create_session(phone_e164)
    session.last_interaction_at = datetime.now(UTC)

    # Idempotency guard for Meta webhook retries
    if await repo.has_processed_message(event.external_message_id):
        queued = await repo.list_queued_media(session.id)
        return SimulatorTurnResponse(
            phone_e164=phone_e164,
            resolved_tenant_id=session.active_tenant_id,
            session_state=session.state.value,
            queued_media_count=len(queued),
            replies=[],
        )

    effective_text = (event.audio_transcript or event.text or "").strip()

    await repo.log_message(
        tenant_id=session.active_tenant_id,
        phone_e164=phone_e164,
        direction=MessageDirection.INBOUND,
        message_type=event.message_type,
        external_message_id=event.external_message_id,
        content_text=effective_text or (f"[{event.message_type}]" if event.media else None),
        interactive_payload={"action_id": event.action_id} if event.action_id else None,
    )

    # 1. Stage inbound photo/PDF immediately (Photo-First queue)
    newly_queued_media: WhatsAppPendingMedia | None = None
    if event.media is not None:
        raw_bytes = event.media.data
        content_type = event.media.content_type
        filename = event.media.filename
        if raw_bytes is None and event.media.media_id:
            raw_bytes, content_type, filename = await download_meta_media(event.media.media_id)

        if raw_bytes is not None:
            ext = validate_receipt_file(content_type, len(raw_bytes), filename)
            storage_key = f"whatsapp_drafts/{session.id}/{uuid4()}{ext}"
            stored = await _get_storage().upload(
                key=storage_key,
                data=raw_bytes,
                content_type=content_type,
            )
            newly_queued_media = await repo.enqueue_media(
                session_id=session.id,
                tenant_id=session.active_tenant_id,
                external_message_id=event.external_message_id,
                storage_key=stored.key,
                original_filename=Path(filename).name,
                content_type=stored.content_type,
                size_bytes=stored.size_bytes,
                caption=effective_text or None,
            )

    # 2. Global Multi-Tenant Resolution by E.164 Phone
    memberships = await repo.find_memberships_by_phone(phone_e164)
    if forced_tenant_id is not None:
        memberships = [item for item in memberships if item[2].id == forced_tenant_id]
        if session.active_tenant_id and session.active_tenant_id != forced_tenant_id:
            session.active_tenant_id = forced_tenant_id
            session.state = SessionState.IDLE
            session.context_data = {}
    if not memberships:
        session.active_tenant_id = None
        session.state = SessionState.IDLE
        session.context_data = {}
        reply = BotReply(
            text=(
                f"Olá! 👋 Ainda não encontrei o telefone *{phone_e164}* vinculado a nenhuma igreja no Semear.\n\n"
                "Acesse o portal da sua igreja, faça login com Google e informe este mesmo WhatsApp no cadastro "
                "para começar a lançar seus dízimos e ofertas por aqui!"
            )
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=None,
            tenant_name=None,
            role=None,
            phone_e164=phone_e164,
            replies=[reply],
        )

    membership_by_tenant = {tenant.id: (user, membership, tenant) for user, membership, tenant in memberships}

    # Handle interactive church selection
    switched_tenant_just_now = False
    if event.action_id and event.action_id.startswith("tenant:"):
        chosen_tenant_id = event.action_id.split(":", 1)[1]
        if forced_tenant_id is not None and chosen_tenant_id != forced_tenant_id:
            raise DomainException(
                message="Troca de igreja não permitida no modo isolado.",
                code="SIMULATOR_CROSS_TENANT_FORBIDDEN",
                status_code=403,
            )
        if chosen_tenant_id in membership_by_tenant:
            session.active_tenant_id = chosen_tenant_id
            session.state = SessionState.IDLE
            session.context_data = {"last_transaction_id": session.context_data.get("last_transaction_id")}
            switched_tenant_just_now = True

    # Auto-resolve 1 church or verify active church
    if len(memberships) == 1:
        active_user, active_membership, active_tenant = memberships[0]
        session.active_tenant_id = active_tenant.id
    elif session.active_tenant_id in membership_by_tenant:
        active_user, active_membership, active_tenant = membership_by_tenant[session.active_tenant_id]
    else:
        # 2+ churches and no valid active tenant yet
        session.state = SessionState.AWAITING_TENANT_CHOICE
        options = [
            BotActionOption(
                id=f"tenant:{t.id}",
                title=t.name[:24],
                description="ADM da Igreja" if m.role == TenantRole.CHURCH_ADMIN else "Membro",
            )
            for _u, m, t in memberships
        ]
        extra = " Recebi seu arquivo e vou vinculá-lo após a escolha." if newly_queued_media else ""
        reply = BotReply(
            text=f"Encontrei *{len(memberships)} igrejas* vinculadas ao seu WhatsApp.{extra}\nPara qual igreja deseja continuar?",
            buttons=options if len(options) <= 3 else [],
            list_title="Escolher Igreja" if len(options) > 3 else None,
            list_items=options if len(options) > 3 else [],
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=None,
            tenant_name=None,
            role=None,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # Ensure any newly queued media carries the resolved tenant_id
    if newly_queued_media is not None:
        newly_queued_media.tenant_id = active_tenant.id

    is_admin = active_membership.role == TenantRole.CHURCH_ADMIN
    tenant_id = active_tenant.id
    tenant_name = active_tenant.name
    role_value = active_membership.role.value

    fin_repo = FinanceRepository(db)
    income_categories = await fin_repo.list_categories(tenant_id, kind=TransactionKind.INCOME)
    expense_categories = await fin_repo.list_categories(tenant_id, kind=TransactionKind.EXPENSE)
    all_cats_by_id = {c.id: c for c in [*income_categories, *expense_categories]}

    queued_media = await repo.list_queued_media(session.id)
    ctx = dict(session.context_data or {})
    draft = dict(ctx.get("draft") or {})

    # 3. Audio without transcription hook
    if event.message_type == "audio" and not effective_text:
        reply = BotReply(
            text=(
                f"Recebi seu áudio para *{tenant_name}*! 🎙️\n"
                "No momento a transcrição automática por IA está desativada no servidor. "
                "Digite a mensagem em texto (ex.: `250 dizimo`) para eu continuar."
            )
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 4. If user just selected a church from multi-tenant prompt, greet & resume queued media if any
    if switched_tenant_just_now:
        if queued_media:
            first_media = queued_media[0]
            draft = {"kind": "INCOME", "media_id": first_media.id}
            ctx["draft"] = draft
            session.context_data = ctx
            session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
            reply = _prompt_for_media_reply(
                tenant_name=tenant_name,
                income_categories=income_categories,
                is_admin=is_admin,
            )
        else:
            reply = BotReply(
                text=f"Igreja selecionada: *{tenant_name}*! 🙏 Como posso ajudar hoje?",
                buttons=[BotActionOption(id="action:help", title="Ver comandos")],
            )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 5. Parse intent for text/captions
    parsed = parse_message(
        effective_text,
        income_categories=income_categories,
        expense_categories=expense_categories,
        is_admin=is_admin,
    )

    if parsed.intent == BotIntent.SWITCH_CHURCH and len(memberships) > 1:
        session.active_tenant_id = None
        session.state = SessionState.AWAITING_TENANT_CHOICE
        options = [BotActionOption(id=f"tenant:{t.id}", title=t.name[:24]) for _u, _m, t in memberships]
        reply = BotReply(
            text="Certo! Para qual igreja você quer alternar agora?",
            buttons=options if len(options) <= 3 else [],
            list_title="Escolher Igreja" if len(options) > 3 else None,
            list_items=options if len(options) > 3 else [],
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=None,
            tenant_name=None,
            role=None,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 6. Action / Intent: UNDO (Meu Assessor style immediate undo)
    if event.action_id == "action:undo" or parsed.intent == BotIntent.UNDO:
        last_tx_id = ctx.get("last_transaction_id")
        if not last_tx_id:
            reply = BotReply(text="Não encontrei nenhum lançamento recente nesta conversa para desfazer.")
        else:
            tx_res = await db.execute(
                select(Transaction).where(
                    Transaction.id == last_tx_id,
                    Transaction.tenant_id == tenant_id,
                )
            )
            tx = tx_res.scalar_one_or_none()
            if tx is None or tx.status == TransactionStatus.REJECTED:
                ctx.pop("last_transaction_id", None)
                session.context_data = ctx
                reply = BotReply(text="Esse lançamento já foi desfeito anteriormente.")
            elif not is_admin and tx.status != TransactionStatus.PENDING:
                reply = BotReply(
                    text="Este lançamento já foi conferido pelo tesoureiro e não pode mais ser desfeito por aqui."
                )
            else:
                try:
                    await _ensure_period_not_closed(fin_repo, tenant_id, tx.competence_date)
                except DomainException as exc:
                    reply = BotReply(text=f"Não foi possível desfazer: {exc.message}")
                    return await _commit_and_finalize(
                        db,
                        repo=repo,
                        session_id=session.id,
                        tenant_id=tenant_id,
                        tenant_name=tenant_name,
                        role=role_value,
                        phone_e164=phone_e164,
                        replies=[reply],
                    )
                prev_status = tx.status.value
                tx.status = TransactionStatus.REJECTED
                tx.rejection_reason = "Desfeito pelo usuário via WhatsApp"
                tx.reviewed_by_user_id = active_user.id
                tx.reviewed_at = datetime.now(UTC)
                await record_audit_log(
                    db,
                    tenant_id=tenant_id,
                    actor_user_id=active_user.id,
                    action="BOT_TRANSACTION_UNDONE",
                    entity_type="Transaction",
                    entity_id=tx.id,
                    before_data={"status": prev_status},
                    after_data={"status": TransactionStatus.REJECTED.value},
                )
                ctx.pop("last_transaction_id", None)
                session.context_data = ctx
                reply = BotReply(
                    text=f"↩️ Lançamento de *{_format_brl(tx.amount)}* desfeito com sucesso e registrado na auditoria de *{tenant_name}*."
                )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 7. Action / Intent: CANCEL_DRAFT
    if event.action_id == "action:cancel" or parsed.intent == BotIntent.CANCEL_DRAFT:
        target_media_id = draft.get("media_id")
        if target_media_id:
            pm = await repo.get_pending_media(target_media_id)
            if pm and pm.status == PendingMediaStatus.QUEUED:
                pm.status = PendingMediaStatus.DISCARDED
        ctx.pop("draft", None)
        session.context_data = ctx
        remaining = [m for m in await repo.list_queued_media(session.id) if m.id != target_media_id]
        if remaining:
            next_media = remaining[0]
            ctx["draft"] = {"kind": "INCOME", "media_id": next_media.id}
            session.context_data = ctx
            session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
            replies = [
                BotReply(text="Rascunho descartado."),
                _prompt_for_media_reply(
                    tenant_name=tenant_name,
                    income_categories=income_categories,
                    is_admin=is_admin,
                    queue_pos=2,
                ),
            ]
        else:
            session.state = SessionState.IDLE
            replies = [BotReply(text="Lançamento cancelado. Quando quiser, é só mandar uma foto ou mensagem!")]
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=replies,
        )

    # 8. Action / Intent: EDIT_DRAFT
    if event.action_id == "action:edit" or parsed.intent == BotIntent.EDIT_DRAFT:
        session.state = (
            SessionState.AWAITING_OUTFLOW_DETAILS
            if draft.get("kind") == "EXPENSE"
            else SessionState.AWAITING_CONTRIBUTION_DETAILS
        )
        draft.pop("amount", None)
        draft.pop("category_id", None)
        draft.pop("category_name", None)
        ctx["draft"] = draft
        session.context_data = ctx
        cats = expense_categories if draft.get("kind") == "EXPENSE" else income_categories
        reply = BotReply(
            text="Certo! Informe novamente o valor e a categoria desejada (ex.: `300 dizimo`) ou escolha abaixo:",
            buttons=_category_buttons(cats),
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 9. Action / Intent: CONFIRM_DRAFT
    if event.action_id == "action:confirm" or (
        parsed.intent == BotIntent.CONFIRM_DRAFT and session.state == SessionState.AWAITING_CONFIRMATION
    ):
        if not draft or not draft.get("category_id") or not draft.get("amount"):
            session.state = SessionState.IDLE
            reply = BotReply(text="Não há nenhum rascunho pronto para confirmar. Envie a foto e o valor primeiro.")
            return await _commit_and_finalize(
                db,
                repo=repo,
                session_id=session.id,
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                role=role_value,
                phone_e164=phone_e164,
                replies=[reply],
            )

        kind = draft.get("kind", "INCOME")
        category_id = draft["category_id"]
        category_name = draft["category_name"]
        amount = Decimal(str(draft["amount"]))
        method = PaymentMethod(draft.get("payment_method", PaymentMethod.PIX.value))
        description = draft.get("description") or "Lançado via Bot WhatsApp"
        media_id = draft.get("media_id")
        target_member_id = draft.get("target_member_id")
        target_member_name = draft.get("target_member_name")

        media_record = await repo.get_pending_media(media_id) if media_id else None
        upload: UploadFile | None = None
        if media_record is not None:
            file_path = _get_storage()._safe_path(media_record.storage_key)
            if file_path.exists():
                upload = _build_upload_file(
                    file_path.read_bytes(),
                    media_record.original_filename,
                    media_record.content_type,
                )

        if kind == "INCOME" and not target_member_id and upload is None:
            session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
            reply = BotReply(
                text="Para sua segurança, envie primeiro a *foto ou PDF do comprovante* para concluirmos este lançamento."
            )
            return await _commit_and_finalize(
                db,
                repo=repo,
                session_id=session.id,
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                role=role_value,
                phone_e164=phone_e164,
                replies=[reply],
            )

        # Capture plain scalar values before service calls that call db.commit()
        session_id_val = session.id
        media_ext_id = media_record.external_message_id if media_record else event.external_message_id
        media_record_id = media_record.id if media_record else None
        today = date.today()

        try:
            if kind == "EXPENSE":
                if not is_admin:
                    raise DomainException(
                        message="Apenas administradores podem registrar saídas.",
                        code="FORBIDDEN_ADMIN_ONLY",
                        status_code=403,
                    )
                created = await create_admin_outflow(
                    db=db,
                    tenant_id=tenant_id,
                    admin=active_user,
                    category_id=category_id,
                    amount=amount,
                    competence_date=today,
                    payment_method=method,
                    description=description,
                    invoice=upload,
                )
            elif target_member_id and is_admin:
                created = await create_admin_inflow(
                    db=db,
                    tenant_id=tenant_id,
                    admin=active_user,
                    category_id=category_id,
                    amount=amount,
                    competence_date=today,
                    payment_method=method,
                    member_user_id=target_member_id,
                    description=description,
                    attachment_type=AttachmentType.RECEIPT,
                    receipt=upload,
                )
            else:
                assert upload is not None
                created = await create_member_contribution(
                    db=db,
                    tenant_id=tenant_id,
                    user=active_user,
                    category_id=category_id,
                    amount=amount,
                    competence_date=today,
                    payment_method=method,
                    attachment_type=AttachmentType.RECEIPT,
                    description=description,
                    receipt=upload,
                    idempotency_key=f"wa:{media_ext_id}",
                )
        except DomainException as exc:
            reply = BotReply(text=f"⚠️ Não foi possível registrar: {exc.message}")
            return await _commit_and_finalize(
                db,
                repo=repo,
                session_id=session_id_val,
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                role=role_value,
                phone_e164=phone_e164,
                replies=[reply],
            )

        # Reload session & media cleanly after inner commit
        sess_res = await db.execute(select(WhatsAppSession).where(WhatsAppSession.id == session_id_val))
        session = sess_res.scalar_one()
        if media_record_id:
            pm = await repo.get_pending_media(media_record_id)
            if pm:
                pm.status = PendingMediaStatus.CONSUMED
                await db.flush()

        ctx = dict(session.context_data or {})
        ctx.pop("draft", None)
        ctx["last_transaction_id"] = created.transaction_id
        session.context_data = ctx

        if kind == "EXPENSE":
            receipt_text = (
                f"✅ *Saída registrada e arquivada!*\n"
                f"• Igreja: {tenant_name}\n"
                f"• Categoria: *{category_name}*\n"
                f"• Valor: *{_format_brl(amount)}*\n"
                f"• Status: Confirmada no Balancete"
            )
        elif target_member_name:
            receipt_text = (
                f"✅ *Entrada lançada para {target_member_name}!*\n"
                f"• Igreja: {tenant_name}\n"
                f"• Categoria: *{category_name}*\n"
                f"• Valor: *{_format_brl(amount)}*\n"
                f"• Status: Confirmado"
            )
        else:
            receipt_text = (
                f"✅ *Comprovante registrado em {tenant_name}!* 🙏\n"
                f"• Categoria: *{category_name}*\n"
                f"• Valor: *{_format_brl(amount)}*\n"
                f"• Status: *Em conferência pela tesouraria*\n"
                f"• Protocolo: `{created.transaction_id[:8]}`"
            )

        replies: list[BotReply] = [
            BotReply(
                text=receipt_text,
                buttons=[BotActionOption(id="action:undo", title="↩️ Desfazer")],
            )
        ]

        remaining_media = await repo.list_queued_media(session_id_val)
        if remaining_media:
            next_media = remaining_media[0]
            ctx["draft"] = {"kind": "INCOME", "media_id": next_media.id}
            session.context_data = ctx
            session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
            replies.append(
                _prompt_for_media_reply(
                    tenant_name=tenant_name,
                    income_categories=income_categories,
                    is_admin=is_admin,
                    queue_pos=2,
                )
            )
        else:
            session.state = SessionState.IDLE

        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session_id_val,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=replies,
            created_transaction_id=created.transaction_id,
        )

    # 10. Burst Photo ("rajada") arrival while already holding an active draft media
    if (
        newly_queued_media is not None
        and len(queued_media) >= 2
        and session.state in (
            SessionState.AWAITING_CONTRIBUTION_DETAILS,
            SessionState.AWAITING_CONFIRMATION,
            SessionState.AWAITING_OUTFLOW_DETAILS,
        )
    ):
        reply = BotReply(
            text=(
                f"📎 Comprovante #{len(queued_media)} recebido e colocado na fila! "
                "Vamos concluir primeiro o comprovante atual e em seguida já puxo este próximo."
            )
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 11. Interactive quick actions for category / outflow / member disambiguation
    if event.action_id == "mode:outflow" and is_admin:
        if not draft.get("media_id") and queued_media:
            draft["media_id"] = queued_media[0].id
        draft["kind"] = "EXPENSE"
        draft.pop("category_id", None)
        draft.pop("category_name", None)
        ctx["draft"] = draft
        session.context_data = ctx
        session.state = SessionState.AWAITING_OUTFLOW_DETAILS
        reply = BotReply(
            text="Modo *Saída / Nota Fiscal* selecionado. Informe o valor e a categoria de despesa (ex.: `420 energia`) ou toque abaixo:",
            buttons=_category_buttons(expense_categories),
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    if event.action_id and event.action_id.startswith("cat:"):
        cat_id = event.action_id.split(":", 1)[1]
        chosen_cat = all_cats_by_id.get(cat_id)
        if chosen_cat is not None:
            if not draft.get("media_id") and queued_media:
                draft["media_id"] = queued_media[0].id
            draft["kind"] = chosen_cat.kind.value
            draft["category_id"] = chosen_cat.id
            draft["category_name"] = chosen_cat.name
            ctx["draft"] = draft
            session.context_data = ctx
            if draft.get("amount"):
                session.state = SessionState.AWAITING_CONFIRMATION
                reply = _confirmation_reply(draft, has_media=bool(draft.get("media_id")))
            else:
                session.state = (
                    SessionState.AWAITING_OUTFLOW_DETAILS
                    if chosen_cat.kind == TransactionKind.EXPENSE
                    else SessionState.AWAITING_CONTRIBUTION_DETAILS
                )
                reply = BotReply(
                    text=f"Categoria *{chosen_cat.name}* selecionada! Qual é o valor em R$? (ex.: `250`)"
                )
            return await _commit_and_finalize(
                db,
                repo=repo,
                session_id=session.id,
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                role=role_value,
                phone_e164=phone_e164,
                replies=[reply],
            )

    if event.action_id and event.action_id.startswith("member:") and is_admin:
        chosen_member_id = event.action_id.split(":", 1)[1]
        member_obj = await fin_repo.get_member_in_tenant(tenant_id, chosen_member_id)
        if member_obj is not None:
            draft["target_member_id"] = member_obj.id
            draft["target_member_name"] = member_obj.full_name
            ctx["draft"] = draft
            session.context_data = ctx
            if draft.get("amount") and draft.get("category_id"):
                session.state = SessionState.AWAITING_CONFIRMATION
                reply = _confirmation_reply(draft, has_media=bool(draft.get("media_id")))
            else:
                session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
                reply = BotReply(
                    text=f"Membro *{member_obj.full_name}* selecionado. Informe o valor e categoria (ex.: `500 dizimo`)."
                )
            return await _commit_and_finalize(
                db,
                repo=repo,
                session_id=session.id,
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                role=role_value,
                phone_e164=phone_e164,
                replies=[reply],
            )

    # 12. Conversational Queries (MY_SUMMARY / ADMIN_SUMMARY)
    if parsed.intent == BotIntent.MY_SUMMARY:
        evo = await get_my_evolution(db=db, tenant_id=tenant_id, user=active_user, year=date.today().year)
        top_cats = ", ".join(
            f"{c.category_name}: {_format_brl(c.total)}" for c in evo.by_category[:3]
        ) or "Nenhum lançamento no ano ainda"
        reply = BotReply(
            text=(
                f"📊 *Seu Extrato {evo.year} — {tenant_name}*\n"
                f"• Confirmado no ano: *{_format_brl(evo.total_confirmed)}*\n"
                f"• Em conferência: *{_format_brl(evo.total_pending)}*\n"
                f"• Mês atual: *{_format_brl(evo.current_month_total)}*\n"
                f"• Lançamentos: {evo.contributions_count}\n"
                f"• Por categoria: {top_cats}"
            )
        )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    if parsed.intent == BotIntent.ADMIN_SUMMARY:
        if not is_admin:
            evo = await get_my_evolution(db=db, tenant_id=tenant_id, user=active_user, year=date.today().year)
            reply = BotReply(
                text=(
                    f"O resumo geral da igreja é exclusivo para administradores.\n"
                    f"No seu extrato pessoal ({evo.year}) em *{tenant_name}*, você tem "
                    f"*{_format_brl(evo.total_confirmed)}* confirmados e *{_format_brl(evo.total_pending)}* em conferência."
                )
            )
        else:
            today = date.today()
            sheet = await get_balance_sheet(db=db, tenant_id=tenant_id, year=today.year, month=today.month)
            pending_inflows = await fin_repo.list_church_transactions(
                tenant_id=tenant_id,
                kind=TransactionKind.INCOME,
                status_filter=TransactionStatus.PENDING,
            )
            tithe_line = ""
            if sheet.tithe_of_tithes and sheet.tithe_of_tithes.enabled:
                tithe_line = (
                    f"\n• Dízimo dos Dízimos ({sheet.tithe_of_tithes.rate}%): "
                    f"*{_format_brl(sheet.tithe_of_tithes.calculated_amount)}* "
                    f"(A repassar: *{_format_brl(sheet.tithe_of_tithes.remaining_amount)}*)"
                )
            reply = BotReply(
                text=(
                    f"🏛️ *Resumo Financeiro — {tenant_name} ({today.month:02d}/{today.year})*\n"
                    f"• Entradas Confirmadas: *{_format_brl(sheet.total_income)}*\n"
                    f"• Saídas: *{_format_brl(sheet.total_expense)}*\n"
                    f"• Saldo do Mês: *{_format_brl(sheet.closing_balance)}*\n"
                    f"• Entradas a conferir: *{len(pending_inflows)}*"
                    f"{tithe_line}"
                )
            )
        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 13. First Photo Arrival (Photo-First with or without caption!) or Text Contribution/Outflow
    is_in_draft_flow = session.state in (
        SessionState.AWAITING_CONTRIBUTION_DETAILS,
        SessionState.AWAITING_OUTFLOW_DETAILS,
        SessionState.AWAITING_CONFIRMATION,
    )

    if newly_queued_media is not None or parsed.intent in (BotIntent.CONTRIBUTION, BotIntent.OUTFLOW) or (
        is_in_draft_flow and (parsed.amount is not None or parsed.category is not None)
    ):
        # Ensure media is bound to draft if available in queue
        if not draft.get("media_id"):
            if newly_queued_media is not None:
                draft["media_id"] = newly_queued_media.id
            elif queued_media:
                draft["media_id"] = queued_media[0].id

        # Check Photo-First with empty caption immediately (with optional AI OCR when AI_ENABLED=true)
        if newly_queued_media is not None and not effective_text:
            draft.setdefault("kind", "INCOME")
            settings = get_settings()
            if settings.AI_ENABLED:
                media_path = _get_storage()._safe_path(newly_queued_media.storage_key)
                if media_path.exists():
                    extracted = await extract_receipt_for_tenant(
                        db=db,
                        tenant_id=tenant_id,
                        file_bytes=media_path.read_bytes(),
                        content_type=newly_queued_media.content_type,
                        filename=newly_queued_media.original_filename,
                    )
                    if extracted.amount is not None and extracted.category_id is not None:
                        draft["amount"] = str(extracted.amount)
                        draft["category_id"] = extracted.category_id
                        draft["category_name"] = extracted.category_name
                        draft["payment_method"] = extracted.payment_method or PaymentMethod.PIX.value
                        ctx["draft"] = draft
                        session.context_data = ctx
                        session.state = SessionState.AWAITING_CONFIRMATION
                        return await _commit_and_finalize(
                            db,
                            repo=repo,
                            session_id=session.id,
                            tenant_id=tenant_id,
                            tenant_name=tenant_name,
                            role=role_value,
                            phone_e164=phone_e164,
                            replies=[_confirmation_reply(draft, has_media=True)],
                        )

            ctx["draft"] = draft
            session.context_data = ctx
            session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
            reply = _prompt_for_media_reply(
                tenant_name=tenant_name,
                income_categories=income_categories,
                is_admin=is_admin,
            )
            return await _commit_and_finalize(
                db,
                repo=repo,
                session_id=session.id,
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                role=role_value,
                phone_e164=phone_e164,
                replies=[reply],
            )

        # Merge parsed fields into draft
        if parsed.intent == BotIntent.OUTFLOW and is_admin or session.state == SessionState.AWAITING_OUTFLOW_DETAILS and is_admin:
            draft["kind"] = "EXPENSE"
        else:
            draft.setdefault("kind", "INCOME")

        if parsed.amount is not None:
            draft["amount"] = str(parsed.amount)
        if parsed.category is not None:
            draft["category_id"] = parsed.category.id
            draft["category_name"] = parsed.category.name
            draft["kind"] = parsed.category.kind.value
        if parsed.payment_method is not None:
            draft["payment_method"] = parsed.payment_method.value
        elif "payment_method" not in draft:
            draft["payment_method"] = PaymentMethod.PIX.value

        # Resolve ADM target member if provided ("500 dizimo para Carlos")
        if parsed.target_member_query and is_admin:
            matches = await fin_repo.list_church_members(
                tenant_id,
                search=parsed.target_member_query,
                limit=5,
            )
            if not matches:
                ctx["draft"] = draft
                session.context_data = ctx
                reply = BotReply(
                    text=f"Não encontrei nenhum membro com o nome *{parsed.target_member_query}* em *{tenant_name}*. Tente informar outro nome ou sobrenome."
                )
                return await _commit_and_finalize(
                    db,
                    repo=repo,
                    session_id=session.id,
                    tenant_id=tenant_id,
                    tenant_name=tenant_name,
                    role=role_value,
                    phone_e164=phone_e164,
                    replies=[reply],
                )
            if len(matches) == 1:
                m_user, _m_ship = matches[0]
                draft["target_member_id"] = m_user.id
                draft["target_member_name"] = m_user.full_name
            else:
                ctx["draft"] = draft
                session.context_data = ctx
                session.state = SessionState.AWAITING_MEMBER_CHOICE
                member_btns = [
                    BotActionOption(id=f"member:{u.id}", title=u.full_name[:20])
                    for u, _m in matches[:3]
                ]
                reply = BotReply(
                    text=f"Encontrei *{len(matches)}* membros para *{parsed.target_member_query}*. Qual deles?",
                    buttons=member_btns,
                )
                return await _commit_and_finalize(
                    db,
                    repo=repo,
                    session_id=session.id,
                    tenant_id=tenant_id,
                    tenant_name=tenant_name,
                    role=role_value,
                    phone_e164=phone_e164,
                    replies=[reply],
                )

        ctx["draft"] = draft
        session.context_data = ctx

        has_amount = bool(draft.get("amount"))
        has_cat = bool(draft.get("category_id"))
        has_media = bool(draft.get("media_id"))
        is_adm_for_member = bool(draft.get("target_member_id")) and is_admin

        if has_amount and has_cat:
            if draft.get("kind") == "INCOME" and not has_media and not is_adm_for_member:
                session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
                reply = BotReply(
                    text=(
                        f"Anotei *{_format_brl(draft['amount'])}* em *{draft['category_name']}* para *{tenant_name}*! 👍\n"
                        "Agora envie a *foto ou PDF do comprovante* para eu finalizar."
                    )
                )
            else:
                session.state = SessionState.AWAITING_CONFIRMATION
                reply = _confirmation_reply(draft, has_media=has_media)
        elif has_amount and not has_cat:
            cats = expense_categories if draft.get("kind") == "EXPENSE" else income_categories
            session.state = (
                SessionState.AWAITING_OUTFLOW_DETAILS
                if draft.get("kind") == "EXPENSE"
                else SessionState.AWAITING_CONTRIBUTION_DETAILS
            )
            reply = BotReply(
                text=f"Anotei o valor *{_format_brl(draft['amount'])}*! Qual é a categoria?",
                buttons=_category_buttons(cats),
            )
        elif has_cat and not has_amount:
            session.state = (
                SessionState.AWAITING_OUTFLOW_DETAILS
                if draft.get("kind") == "EXPENSE"
                else SessionState.AWAITING_CONTRIBUTION_DETAILS
            )
            reply = BotReply(
                text=f"Categoria *{draft['category_name']}* anotada! Qual é o valor em R$? (ex.: `250`)"
            )
        else:
            session.state = SessionState.AWAITING_CONTRIBUTION_DETAILS
            reply = _prompt_for_media_reply(
                tenant_name=tenant_name,
                income_categories=income_categories,
                is_admin=is_admin,
            )

        return await _commit_and_finalize(
            db,
            repo=repo,
            session_id=session.id,
            tenant_id=tenant_id,
            tenant_name=tenant_name,
            role=role_value,
            phone_e164=phone_e164,
            replies=[reply],
        )

    # 14. Default / HELP greeting
    admin_tips = (
        "\n• `resumo` — ver balancete do mês e pendências"
        "\n• `saida energia 420` (+ foto) — arquivar despesa"
        "\n• `500 dizimo para Carlos` — lançar para um membro"
        if is_admin
        else ""
    )
    switch_tip = "\n• `trocar igreja` — alternar entre suas igrejas" if len(memberships) > 1 else ""
    reply = BotReply(
        text=(
            f"Olá, *{active_user.full_name.split()[0]}*! Bem-vindo ao Semear (*{tenant_name}*). 🙏\n\n"
            "Você pode:\n"
            "• Enviar a *foto ou PDF do comprovante* direto (com ou sem legenda)\n"
            "• Digitar `250 dizimo` ou `50 oferta`\n"
            "• Digitar `extrato` — consultar seus lançamentos no ano"
            f"{admin_tips}"
            f"{switch_tip}"
        )
    )
    return await _commit_and_finalize(
        db,
        repo=repo,
        session_id=session.id,
        tenant_id=tenant_id,
        tenant_name=tenant_name,
        role=role_value,
        phone_e164=phone_e164,
        replies=[reply],
    )


async def generate_proactive_summary(
    db: AsyncSession,
    *,
    tenant: Tenant,
    year: int,
    month: int,
) -> ProactiveSummaryResponse:
    repo = WhatsAppBotRepository(db)
    fin_repo = FinanceRepository(db)

    sheet = await get_balance_sheet(db=db, tenant_id=tenant.id, year=year, month=month)
    pending_inflows = await fin_repo.list_church_transactions(
        tenant_id=tenant.id,
        kind=TransactionKind.INCOME,
        status_filter=TransactionStatus.PENDING,
    )
    admins = await repo.list_admin_users_with_phone(tenant.id)

    period_label = f"{month:02d}/{year}"
    tithe_section = ""
    if sheet.tithe_of_tithes and sheet.tithe_of_tithes.enabled:
        tithe_section = (
            f"\n• Dízimo dos Dízimos ({sheet.tithe_of_tithes.rate}%): "
            f"{_format_brl(sheet.tithe_of_tithes.calculated_amount)} "
            f"(A repassar: {_format_brl(sheet.tithe_of_tithes.remaining_amount)})"
        )

    message_text = (
        f"📊 *Resumo Proativo Semear — {tenant.name} ({period_label})*\n"
        f"• Entradas Confirmadas: *{_format_brl(sheet.total_income)}*\n"
        f"• Saídas: *{_format_brl(sheet.total_expense)}*\n"
        f"• Saldo do Mês: *{_format_brl(sheet.closing_balance)}*\n"
        f"• Comprovantes aguardando conferência: *{len(pending_inflows)}*"
        f"{tithe_section}"
    )

    recipients: list[str] = []
    dispatched_meta = 0
    for admin_user, _membership in admins:
        if not admin_user.phone:
            continue
        recipients.append(f"{admin_user.full_name} ({admin_user.phone})")
        await repo.log_message(
            tenant_id=tenant.id,
            phone_e164=admin_user.phone,
            direction=MessageDirection.OUTBOUND,
            message_type="proactive_summary",
            content_text=message_text,
        )
        if await send_meta_reply(admin_user.phone, BotReply(text=message_text)):
            dispatched_meta += 1

    await db.commit()
    return ProactiveSummaryResponse(
        tenant_name=tenant.name,
        period_label=period_label,
        message_text=message_text,
        recipients_count=len(recipients),
        dispatched_via_meta=dispatched_meta,
        recipients=recipients,
    )
