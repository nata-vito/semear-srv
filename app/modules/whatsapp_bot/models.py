import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.models_base import TimestampMixin, UUIDPrimaryKeyMixin


class SessionState(str, enum.Enum):
    IDLE = "IDLE"
    AWAITING_TENANT_CHOICE = "AWAITING_TENANT_CHOICE"
    AWAITING_CONTRIBUTION_DETAILS = "AWAITING_CONTRIBUTION_DETAILS"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    AWAITING_OUTFLOW_DETAILS = "AWAITING_OUTFLOW_DETAILS"
    AWAITING_MEMBER_CHOICE = "AWAITING_MEMBER_CHOICE"


class PendingMediaStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    CONSUMED = "CONSUMED"
    DISCARDED = "DISCARDED"


class MessageDirection(str, enum.Enum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class WhatsAppSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-phone conversation state machine for the global single-number WhatsApp bot."""

    __tablename__ = "whatsapp_sessions"

    phone_e164: Mapped[str] = mapped_column(String(30), unique=True, index=True, nullable=False)
    active_tenant_id: Mapped[str | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    state: Mapped[SessionState] = mapped_column(
        Enum(SessionState, native_enum=False),
        default=SessionState.IDLE,
        nullable=False,
    )
    context_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_interaction_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )


class WhatsAppPendingMedia(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Photo-First queued receipts/invoices attached to a WhatsApp session."""

    __tablename__ = "whatsapp_pending_media"
    __table_args__ = (
        Index("ix_wa_pending_media_session_status", "session_id", "status"),
    )

    session_id: Mapped[str] = mapped_column(
        ForeignKey("whatsapp_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    tenant_id: Mapped[str | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    external_message_id: Mapped[str] = mapped_column(
        String(160),
        unique=True,
        index=True,
        nullable=False,
    )
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    caption: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[PendingMediaStatus] = mapped_column(
        Enum(PendingMediaStatus, native_enum=False),
        default=PendingMediaStatus.QUEUED,
        index=True,
        nullable=False,
    )


class WhatsAppMessageLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Auditable log of inbound and outbound WhatsApp interactions."""

    __tablename__ = "whatsapp_message_logs"
    __table_args__ = (
        Index("ix_wa_message_logs_tenant_created", "tenant_id", "created_at"),
    )

    tenant_id: Mapped[str | None] = mapped_column(
        ForeignKey("tenants.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    phone_e164: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    direction: Mapped[MessageDirection] = mapped_column(
        Enum(MessageDirection, native_enum=False),
        nullable=False,
    )
    message_type: Mapped[str] = mapped_column(String(30), nullable=False)
    external_message_id: Mapped[str | None] = mapped_column(
        String(160),
        unique=True,
        nullable=True,
    )
    content_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    interactive_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
