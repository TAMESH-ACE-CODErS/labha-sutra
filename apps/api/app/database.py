from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text
import json
from .config import settings

engine = create_async_engine(settings.database_url, echo=False, future=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    pass


async def _ensure_columns(conn, table: str, columns: dict[str, str]):
    # SQLite simple migration helper: add column if missing
    res = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
    existing = {row[1] for row in res.fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {ddl}")


async def init_db():
    # import models so metadata is registered
    from . import models  # noqa: F401
    if settings.database_url.startswith("sqlite"):
        async with engine.begin() as conn:
            await conn.exec_driver_sql("PRAGMA journal_mode=WAL;")
            await conn.exec_driver_sql("PRAGMA synchronous=NORMAL;")
            await conn.exec_driver_sql("PRAGMA foreign_keys=ON;")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # lightweight migrations for existing DBs
    if settings.database_url.startswith("sqlite"):
        async with engine.begin() as conn:
            await _ensure_columns(conn, "tenants", {
                "preferences_json": "preferences_json JSON DEFAULT '{}'",
                "email_from_name": "email_from_name VARCHAR(120) DEFAULT ''",
                "reply_to_email": "reply_to_email VARCHAR(254)",
                "email_mode": "email_mode VARCHAR(20) DEFAULT 'platform'",
                "waha_session": "waha_session VARCHAR(80)",
            })
            await _ensure_columns(conn, "campaigns", {
                "owner_operator": "owner_operator VARCHAR(20) DEFAULT 'Unassigned'",
                "sheet_url": "sheet_url TEXT",
                "column_ownership_json": "column_ownership_json JSON DEFAULT '{}'",
                "config_json": "config_json JSON DEFAULT '{}'",
                "owner_category": "owner_category VARCHAR(30) DEFAULT 'CLIENT'",
                "created_for": "created_for VARCHAR(200)",
                "bundle_type": "bundle_type VARCHAR(40) DEFAULT 'AUTOMATION_ONLY'",
                "monthly_charge_inr": "monthly_charge_inr FLOAT DEFAULT 0",
                "campaign_type": "campaign_type VARCHAR(30) DEFAULT 'OUTREACH'",
                "description": "description TEXT",
                "default_country_code": "default_country_code VARCHAR(8) DEFAULT '+91'",
            })
            await _ensure_columns(conn, "templates", {
                "is_global": "is_global BOOLEAN DEFAULT 0",
                "channels_json": "channels_json JSON DEFAULT '[]'",
                "niche": "niche VARCHAR(40) DEFAULT 'general'",
                "weight_pct": "weight_pct INTEGER DEFAULT 100",
                "sequence_step": "sequence_step INTEGER DEFAULT 1",
                "is_active": "is_active BOOLEAN DEFAULT 1",
                "attachments_json": "attachments_json JSON DEFAULT '[]'",
                "opt_out_footer": "opt_out_footer BOOLEAN DEFAULT 1",
                "deleted_at": "deleted_at DATETIME",
                "html_body": "html_body TEXT",
                "preheader": "preheader VARCHAR(500)",
                "inline_images_json": "inline_images_json JSON DEFAULT '[]'",
                "include_signature": "include_signature BOOLEAN DEFAULT 1",
                "updated_by": "updated_by VARCHAR(50)",
                "prev_html_body": "prev_html_body TEXT",
            })
            await _ensure_columns(conn, "leads", {
                "country_code": "country_code VARCHAR(8)",
                "owner": "owner VARCHAR(20) DEFAULT 'Unassigned'",
                "tier": "tier VARCHAR(12)",
                "score": "score INTEGER",
                "score_reason": "score_reason VARCHAR(300)",
                "suggested_next_action": "suggested_next_action VARCHAR(200)",
                "needs_intervention": "needs_intervention BOOLEAN DEFAULT 0",
                "intervention_handled_at": "intervention_handled_at DATETIME",
                "scored_at": "scored_at DATETIME",
                "score_source": "score_source VARCHAR(20)",
                "niche": "niche VARCHAR(40) DEFAULT 'general'",
                "city": "city VARCHAR(80)",
                "tags_json": "tags_json JSON DEFAULT '[]'",
                "demo_url": "demo_url VARCHAR(500)",
                "observation": "observation TEXT",
                "instagram_url": "instagram_url VARCHAR(500)",
                "linkedin_url": "linkedin_url VARCHAR(500)",
                "opening_line": "opening_line VARCHAR(600)",
                "opening_line_source": "opening_line_source VARCHAR(20)",
                "opening_generated_at": "opening_generated_at DATETIME",
                "outreach_stopped_at": "outreach_stopped_at DATETIME",
                "outreach_stop_reason": "outreach_stop_reason VARCHAR(200)",
            })
            await _ensure_columns(conn, "send_logs", {
                "delay_applied_sec": "delay_applied_sec INTEGER",
            })
            # SMS removal (one-time data migration): strip SMS from legacy templates.
            try:
                res = await conn.exec_driver_sql("SELECT id, channel, channels_json FROM templates")
                for tid, channel, channels_json in res.fetchall():
                    try:
                        chans = json.loads(channels_json or "[]")
                    except Exception:
                        chans = []
                    if not isinstance(chans, list):
                        chans = []
                    kept = [str(c).upper() for c in chans if str(c).upper() != "SMS"]
                    if str(channel or "").upper() == "SMS" or len(kept) != len(chans):
                        new_channel = kept[0] if kept else "WHATSAPP"
                        active = 1 if kept else 0
                        await conn.exec_driver_sql(
                            "UPDATE templates SET channel=?, channels_json=?, is_active=? WHERE id=?",
                            (new_channel, json.dumps(kept or ["WHATSAPP"]), active, tid))
                await conn.exec_driver_sql("ALTER TABLE templates DROP COLUMN sms_template_id")
            except Exception:
                pass  # column may already be gone / SQLite too old — harmless orphan column


async def get_db():
    async with SessionLocal() as session:
        yield session
