from __future__ import annotations
import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Boolean, DateTime, ForeignKey, Text, Float, JSON, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .database import Base


def utcnow():
    return datetime.now(timezone.utc)


def uid() -> str:
    return str(uuid.uuid4())


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    plan_mode: Mapped[str] = mapped_column(String(30), default="INTERNAL_FREE")  # INTERNAL_FREE | CLIENT_PAID
    daily_limit: Mapped[int] = mapped_column(Integer, default=500)
    active_days: Mapped[int] = mapped_column(Integer, default=3650)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deal_value_default: Mapped[float] = mapped_column(Float, default=10000.0)  # INR
    quiet_hours_start: Mapped[str] = mapped_column(String(10), default="21:30")
    quiet_hours_end: Mapped[str] = mapped_column(String(10), default="09:30")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    preferences_json: Mapped[dict] = mapped_column(JSON, default=dict)  # ui_mode_default, human_lock_default, default_fallbacks, dry_run_default
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    campaigns = relationship("Campaign", back_populates="tenant", cascade="all,delete")


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    sheet_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sheet_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="DRAFT")  # DRAFT|ACTIVE|PAUSED|EXPIRED|ARCHIVED
    channel: Mapped[str] = mapped_column(String(30), default="WHATSAPP")  # default channel
    daily_limit: Mapped[int] = mapped_column(Integer, default=200)
    max_per_contact: Mapped[int] = mapped_column(Integer, default=3)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_category: Mapped[str] = mapped_column(String(30), default="CLIENT")  # ERSTER_MOND|PERSONAL|CLIENT
    created_for: Mapped[str | None] = mapped_column(String(200), nullable=True)
    bundle_type: Mapped[str] = mapped_column(String(40), default="AUTOMATION_ONLY")  # AUTOMATION_ONLY|COMBINED_PLAN
    monthly_charge_inr: Mapped[float] = mapped_column(Float, default=0.0)
    column_ownership_json: Mapped[dict] = mapped_column(JSON, default=dict)  # {column: BOT|USER|BOTH}
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)  # ramp_up, fallback_channel etc.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tenant = relationship("Tenant", back_populates="campaigns")
    templates = relationship("Template", back_populates="campaign", cascade="all,delete")
    leads = relationship("Lead", back_populates="campaign", cascade="all,delete")


class Template(Base):
    __tablename__ = "templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    channel: Mapped[str] = mapped_column(String(30), default="WHATSAPP")  # WHATSAPP|EMAIL|SMS|WHATSAPP_CHANNEL
    is_global: Mapped[bool] = mapped_column(Boolean, default=False)  # reusable across projects
    channels_json: Mapped[list] = mapped_column(JSON, default=list)  # ["WHATSAPP", "EMAIL", "SMS"]
    subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    body_template: Mapped[str] = mapped_column(Text)
    fallback_map: Mapped[dict] = mapped_column(JSON, default=dict)  # {"A":"fellow business"}
    media_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    cta_links: Mapped[list] = mapped_column(JSON, default=list)  # [{"label":"Book","url":"..."}]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    campaign = relationship("Campaign", back_populates="templates")


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    lead_uid: Mapped[str] = mapped_column(String(36), default=uid, unique=True, index=True)  # stable row identity
    raw_phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    normalized_phone: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)  # e.g. "+91", "US", "AE", "GB"
    email: Mapped[str | None] = mapped_column(String(254), nullable=True, index=True)
    raw_columns_json: Mapped[dict] = mapped_column(JSON, default=dict)
    status_color: Mapped[str] = mapped_column(String(10), default="NONE")  # NONE|RED|YELLOW|GREEN
    human_lock: Mapped[bool] = mapped_column(Boolean, default=False)
    deal_value_override: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    campaign = relationship("Campaign", back_populates="leads")
    events = relationship("Event", back_populates="lead", cascade="all,delete")

    __table_args__ = (
        Index("ix_lead_campaign_phone", "campaign_id", "normalized_phone"),
    )


class Event(Base):
    __tablename__ = "events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    channel: Mapped[str | None] = mapped_column(String(30), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lead = relationship("Lead", back_populates="events")


class Suppression(Base):
    __tablename__ = "suppression_list"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    normalized_phone: Mapped[str | None] = mapped_column(String(30), nullable=True, unique=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True, unique=True)
    reason: Mapped[str] = mapped_column(String(200), default="opt_out")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
