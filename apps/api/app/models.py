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
    email_from_name: Mapped[str] = mapped_column(String(120), default="")  # platform relay display name (cloud mode)
    reply_to_email: Mapped[str | None] = mapped_column(String(254), nullable=True)  # replies go to the business (cloud mode)
    email_mode: Mapped[str] = mapped_column(String(20), default="platform")  # platform | own_smtp (own_smtp = BYO, phase 2)
    waha_session: Mapped[str | None] = mapped_column(String(80), nullable=True)  # per-tenant WAHA session (cloud mode); None = settings default
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    campaigns = relationship("Campaign", back_populates="tenant", cascade="all,delete")


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    campaign_type: Mapped[str] = mapped_column(String(30), default="OUTREACH")  # OUTREACH|SUPPORT|FEEDBACK|FOLLOW_UP|CUSTOM
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_country_code: Mapped[str] = mapped_column(String(8), default="+91")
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
    owner_operator: Mapped[str] = mapped_column(String(20), default="Unassigned")  # Tamesh | Pratham | Unassigned
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tenant = relationship("Tenant", back_populates="campaigns")
    templates = relationship("Template", back_populates="campaign", cascade="all,delete")
    leads = relationship("Lead", back_populates="campaign", cascade="all,delete")


class Template(Base):
    __tablename__ = "templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    channel: Mapped[str] = mapped_column(String(30), default="WHATSAPP")  # WHATSAPP|EMAIL|WHATSAPP_CHANNEL
    is_global: Mapped[bool] = mapped_column(Boolean, default=False)  # reusable across projects
    channels_json: Mapped[list] = mapped_column(JSON, default=list)  # ["WHATSAPP", "EMAIL"]
    niche: Mapped[str] = mapped_column(String(40), default="general", index=True)  # dental|gym|salon|clinic|general...
    weight_pct: Mapped[int] = mapped_column(Integer, default=100)  # weighted rotation weight 0-100
    sequence_step: Mapped[int] = mapped_column(Integer, default=1)  # follow-up sequence position 1,2,3...
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)  # paused from rotation when False
    subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    body_template: Mapped[str] = mapped_column(Text)
    fallback_map: Mapped[dict] = mapped_column(JSON, default=dict)  # {"A":"fellow business"}
    media_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # legacy: first attachment URL
    attachments_json: Mapped[list] = mapped_column(JSON, default=list)  # [{kind:image|document|video, url, filename, mime, size, caption}]
    opt_out_footer: Mapped[bool] = mapped_column(Boolean, default=True)  # auto-append settings.opt_out_footer at render (Email/WhatsApp)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # soft delete (Trash); permanent delete removes the row
    cta_links: Mapped[list] = mapped_column(JSON, default=list)  # [{"label":"Book","url":"..."}]
    # Email HTML template support (EMAIL channel only; backward compatible with plain body_template)
    html_body: Mapped[str | None] = mapped_column(Text, nullable=True)  # sanitized HTML version (plain text stays in body_template)
    preheader: Mapped[str | None] = mapped_column(String(500), nullable=True)  # shown next to subject in inbox preview
    inline_images_json: Mapped[list] = mapped_column(JSON, default=list)  # [{cid, filename, mime, data_b64 or url, size}]
    include_signature: Mapped[bool] = mapped_column(Boolean, default=True)  # include Erster Mond signature block in rendered HTML
    updated_by: Mapped[str | None] = mapped_column(String(50), nullable=True)  # last editor name
    prev_html_body: Mapped[str | None] = mapped_column(Text, nullable=True)  # 1-step rollback for html_body
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    campaign = relationship("Campaign", back_populates="templates")


class SendDailyTotal(Base):
    """Daily sent counters per channel/sender/tenant — backs the safe-sending daily caps.

    sender_key is global per sending account (e.g. the SMTP user) because provider
    daily limits / account locks apply to the sender, not to individual tenants.
    """
    __tablename__ = "send_daily_totals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    day: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD in tenant/default timezone
    channel: Mapped[str] = mapped_column(String(30), index=True)  # EMAIL | WHATSAPP | WHATSAPP_CHANNEL
    sender_key: Mapped[str] = mapped_column(String(254), index=True)
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=True)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("day", "channel", "sender_key", "tenant_id", name="uq_send_daily_totals"),
    )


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
    owner: Mapped[str] = mapped_column(String(20), default="Unassigned", index=True)  # Tamesh | Pratham | Unassigned
    tier: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)  # HOT | WARM | COLD | DO_NOT_CONTACT
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0-100
    score_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    suggested_next_action: Mapped[str | None] = mapped_column(String(200), nullable=True)
    needs_intervention: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    intervention_handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    score_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # gemini | rules
    niche: Mapped[str] = mapped_column(String(40), default="general", index=True)
    city: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    # Multi-channel free outreach (imported columns + generated opening line + stop gate)
    demo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    observation: Mapped[str | None] = mapped_column(Text, nullable=True)
    instagram_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    opening_line: Mapped[str | None] = mapped_column(String(600), nullable=True)
    opening_line_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # gemini | rules | manual
    opening_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outreach_stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outreach_stop_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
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


class Alert(Base):
    """Operator intervention alerts (reply/HOT-SLA/WAHA-down/gmail-limit/delivery-fail).

    dedupe_key is unique: repeat triggers for the same event return the existing row
    instead of spamming Tamesh/Pratham.
    """
    __tablename__ = "alerts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), index=True, nullable=True)
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), index=True, nullable=True)
    alert_type: Mapped[str] = mapped_column(String(40), index=True)  # REPLY_POSITIVE|HOT_SLA_BREACH|WAHA_DOWN|GMAIL_RATE_LIMIT|DELIVERY_FAILED_REPEAT
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(20), default="high")  # high | medium | low
    status: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)  # OPEN | ACKED | RESOLVED
    assigned_owner: Mapped[str | None] = mapped_column(String(20), nullable=True)
    channels_sent: Mapped[list] = mapped_column(JSON, default=list)  # e.g. ["whatsapp:+91••••6632", "email:ops@..."]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acked_by: Mapped[str | None] = mapped_column(String(20), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SendLog(Base):
    """One row per send attempt (live or dry) recording the chosen template/demo/competitor.

    Written by the dispatcher alongside Event; powers per-template conversion tracking.
    """
    __tablename__ = "send_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), index=True, nullable=True)
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True, nullable=True)
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True, nullable=True)
    template_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    template_name: Mapped[str] = mapped_column(String(200), default="")
    channel: Mapped[str] = mapped_column(String(30), index=True)
    demo_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    demo_url: Mapped[str] = mapped_column(String(500), default="")
    competitor_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    rotation_mode: Mapped[str] = mapped_column(String(20), default="single")
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)  # SENT|FAILED|MOCK_SENT|DRY_RUN|INVALID_PHONE...
    delay_applied_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)  # randomized wait before this send (null/0 for first)
    error_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class DemoState(Base):
    """Alternating demo assignment cursor per niche (last used demo index)."""
    __tablename__ = "demo_state"
    niche: Mapped[str] = mapped_column(String(40), primary_key=True)
    last_index: Mapped[int] = mapped_column(Integer, default=-1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class OutreachTouch(Base):
    """Per-lead, per-channel manual/automated touch state for the Outreach Queue."""
    __tablename__ = "outreach_touches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20), index=True)  # EMAIL|WHATSAPP|INSTAGRAM|LINKEDIN|CALL
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)  # PENDING|QUEUED|SENT|DONE|CANCELLED|FAILED
    outcome: Mapped[str | None] = mapped_column(String(40), nullable=True)  # call: No Answer|Callback|Interested|Not Interested
    message_text: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("lead_id", "channel", name="uq_outreach_touch_lead_channel"),
    )


class InboundEvent(Base):
    """Raw inbound provider events (WAHA replies/receipts) - kept even when no lead matches."""
    __tablename__ = "inbound_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), index=True, nullable=True)
    campaign_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    channel: Mapped[str] = mapped_column(String(30), default="WHATSAPP")
    provider_event_id: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    event_kind: Mapped[str] = mapped_column(String(30), default="message")  # message | ack | session
    body_text: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str | None] = mapped_column(String(40), nullable=True)
    raw_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AppSetting(Base):
    """Runtime-editable settings persisted in SQLite (overrides env defaults)."""
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


TRACKER_STATUSES = ("PENDING", "CLAIMED_SUBMITTED", "VERIFIED", "MISSED", "BOOKED", "OPTED_OUT")
TRACKER_TRANSITIONS = {
    "PENDING": {"CLAIMED_SUBMITTED", "MISSED", "OPTED_OUT"},
    "CLAIMED_SUBMITTED": {"VERIFIED", "MISSED", "OPTED_OUT"},
    "VERIFIED": {"BOOKED", "MISSED", "OPTED_OUT"},
    "BOOKED": {"MISSED", "OPTED_OUT"},
    "MISSED": {"CLAIMED_SUBMITTED", "OPTED_OUT"},
    "OPTED_OUT": set(),
}


class Tracker(Base):
    """Module 3: form/progress tracker, follow-ups and appointments."""
    __tablename__ = "trackers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    normalized_phone: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    campaign_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    owner: Mapped[str] = mapped_column(String(20), default="Unassigned")
    status: Mapped[str] = mapped_column(String(30), default="PENDING", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    form_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    proof_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    appointment_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_channel: Mapped[str] = mapped_column(String(20), default="WHATSAPP")
    ics_uid: Mapped[str] = mapped_column(String(100), default=uid)
    stopped: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TrackerEntry(Base):
    """Audit trail of status changes, notes and proof for a tracker."""
    __tablename__ = "tracker_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    tracker_id: Mapped[str] = mapped_column(ForeignKey("trackers.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    notes: Mapped[str] = mapped_column(Text, default="")
    proof_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    actor: Mapped[str] = mapped_column(String(40), default="operator")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

