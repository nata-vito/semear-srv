import hashlib
import hmac
import logging
from dataclasses import dataclass

import httpx

from app.core.config import get_settings
from app.modules.whatsapp_bot.schemas import BotReply

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InboundMedia:
    media_id: str | None
    data: bytes | None
    filename: str
    content_type: str


@dataclass(frozen=True)
class InboundEvent:
    sender_phone: str
    external_message_id: str
    message_type: str
    text: str | None = None
    action_id: str | None = None
    media: InboundMedia | None = None
    audio_transcript: str | None = None


def verify_meta_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
    *,
    app_env: str = "development",
) -> bool:
    """Validate X-Hub-Signature-256 sent by Meta Cloud API webhooks (fail-closed outside dev/test)."""
    if not app_secret:
        return app_env.strip().lower() in ("development", "test")
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def parse_meta_webhook_payload(payload: dict) -> list[InboundEvent]:
    """Extract normalized InboundEvent items from a Meta Cloud API webhook payload."""
    events: list[InboundEvent] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                sender = msg.get("from", "")
                msg_id = msg.get("id", "")
                msg_type = msg.get("type", "unknown")
                if not sender or not msg_id:
                    continue

                if msg_type == "text":
                    body = (msg.get("text") or {}).get("body", "")
                    events.append(
                        InboundEvent(
                            sender_phone=sender,
                            external_message_id=msg_id,
                            message_type="text",
                            text=body,
                        )
                    )
                elif msg_type == "image":
                    img = msg.get("image") or {}
                    mime = img.get("mime_type") or "image/jpeg"
                    ext = ".png" if "png" in mime else (".webp" if "webp" in mime else ".jpg")
                    events.append(
                        InboundEvent(
                            sender_phone=sender,
                            external_message_id=msg_id,
                            message_type="image",
                            text=img.get("caption"),
                            media=InboundMedia(
                                media_id=img.get("id"),
                                data=None,
                                filename=f"whatsapp_image_{msg_id[:8]}{ext}",
                                content_type=mime,
                            ),
                        )
                    )
                elif msg_type == "document":
                    doc = msg.get("document") or {}
                    mime = doc.get("mime_type") or "application/pdf"
                    filename = doc.get("filename") or f"documento_{msg_id[:8]}.pdf"
                    events.append(
                        InboundEvent(
                            sender_phone=sender,
                            external_message_id=msg_id,
                            message_type="document",
                            text=doc.get("caption"),
                            media=InboundMedia(
                                media_id=doc.get("id"),
                                data=None,
                                filename=filename,
                                content_type=mime,
                            ),
                        )
                    )
                elif msg_type == "audio":
                    events.append(
                        InboundEvent(
                            sender_phone=sender,
                            external_message_id=msg_id,
                            message_type="audio",
                            text=None,
                        )
                    )
                elif msg_type == "interactive":
                    inter = msg.get("interactive") or {}
                    inter_type = inter.get("type")
                    action_id = None
                    title = None
                    if inter_type == "button_reply":
                        btn = inter.get("button_reply") or {}
                        action_id = btn.get("id")
                        title = btn.get("title")
                    elif inter_type == "list_reply":
                        row = inter.get("list_reply") or {}
                        action_id = row.get("id")
                        title = row.get("title")
                    events.append(
                        InboundEvent(
                            sender_phone=sender,
                            external_message_id=msg_id,
                            message_type="interactive",
                            text=title,
                            action_id=action_id,
                        )
                    )
    return events


async def download_meta_media(media_id: str) -> tuple[bytes, str, str]:
    """Fetch binary bytes for a Meta Cloud API media_id."""
    settings = get_settings()
    if not settings.WHATSAPP_ACCESS_TOKEN:
        raise ValueError("WHATSAPP_ACCESS_TOKEN not configured")

    headers = {"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"}
    meta_url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{media_id}"
    async with httpx.AsyncClient(timeout=20.0) as client:
        info_resp = await client.get(meta_url, headers=headers)
        info_resp.raise_for_status()
        info = info_resp.json()
        download_url = info["url"]
        mime = info.get("mime_type", "application/octet-stream")

        bin_resp = await client.get(download_url, headers=headers)
        bin_resp.raise_for_status()
        ext = ".pdf" if "pdf" in mime else (".png" if "png" in mime else ".jpg")
        return bin_resp.content, mime, f"comprovante_{media_id[:8]}{ext}"


async def send_meta_reply(phone_e164: str, reply: BotReply) -> bool:
    """Dispatch a reply to Meta Cloud API when configured; silently returns False in dev."""
    settings = get_settings()
    if not settings.WHATSAPP_ACCESS_TOKEN or not settings.WHATSAPP_PHONE_NUMBER_ID:
        return False

    to_digits = phone_e164.lstrip("+")
    url = (
        f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/"
        f"{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    )
    headers = {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }

    if reply.list_items:
        payload: dict = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": reply.text[:1024]},
                "action": {
                    "button": (reply.list_title or "Selecionar")[:20],
                    "sections": [
                        {
                            "title": (reply.list_title or "Opções")[:24],
                            "rows": [
                                {
                                    "id": item.id[:256],
                                    "title": item.title[:24],
                                    **(
                                        {"description": item.description[:72]}
                                        if item.description
                                        else {}
                                    ),
                                }
                                for item in reply.list_items[:10]
                            ],
                        }
                    ],
                },
            },
        }
    elif reply.buttons:
        payload = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": reply.text[:1024]},
                "action": {
                    "buttons": [
                        {
                            "type": "reply",
                            "reply": {
                                "id": btn.id[:256],
                                "title": btn.title[:20],
                            },
                        }
                        for btn in reply.buttons[:3]
                    ]
                },
            },
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "text",
            "text": {"body": reply.text[:4096]},
        }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            return resp.status_code < 300
    except httpx.HTTPError as exc:
        logger.warning("Failed sending Meta WhatsApp message: %s", exc)
        return False
