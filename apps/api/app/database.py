from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text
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
            })
            await _ensure_columns(conn, "campaigns", {
                "sheet_url": "sheet_url TEXT",
                "column_ownership_json": "column_ownership_json JSON DEFAULT '{}'",
                "config_json": "config_json JSON DEFAULT '{}'",
                "owner_category": "owner_category VARCHAR(30) DEFAULT 'CLIENT'",
                "created_for": "created_for VARCHAR(200)",
                "bundle_type": "bundle_type VARCHAR(40) DEFAULT 'AUTOMATION_ONLY'",
                "monthly_charge_inr": "monthly_charge_inr FLOAT DEFAULT 0",
            })
            await _ensure_columns(conn, "templates", {
                "is_global": "is_global BOOLEAN DEFAULT 0",
                "channels_json": "channels_json JSON DEFAULT '[]'",
            })
            await _ensure_columns(conn, "leads", {
                "country_code": "country_code VARCHAR(8)",
            })


async def get_db():
    async with SessionLocal() as session:
        yield session
