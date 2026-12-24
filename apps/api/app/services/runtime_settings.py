from __future__ import annotations
from typing import Any, Dict, List
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import AppSetting

# (channel) -> (min_key, max_key, default_min, default_max)
CHANNEL_KEYS = {
    "EMAIL": ("email_min_delay_sec", "email_max_delay_sec", 30, 90),
    "WHATSAPP": ("whatsapp_min_delay_sec", "whatsapp_max_delay_sec", 45, 120),
}

PRESETS = {
    "safe_warmup": {"label": "Safe Warm-Up", "min": 60, "max": 180},
    "standard": {"label": "Standard", "min": 30, "max": 90},
    "cautious_fast": {"label": "Cautious Fast", "min": 20, "max": 45},
}


def _env_default(key: str, fallback: int) -> int:
    v = getattr(settings, key, fallback)
    if v is None or v == "":
        return int(fallback)
    return int(v)


def validate_interval(min_delay_sec: int, max_delay_sec: int, channel: str = "EMAIL") -> Dict[str, Any]:
    warnings: List[str] = []
    if not isinstance(min_delay_sec, int) or not isinstance(max_delay_sec, int):
        # allow numeric strings/ints coerced by caller
        raise ValueError("Delay values must be whole numbers (seconds).")
    if min_delay_sec < 10:
        raise ValueError(f"{channel} min delay must be at least 10 seconds.")
    if min_delay_sec < 30:
        warnings.append(f"{channel}: min delay below 30s is risky (deliverability/spam/bot flags). Use 30s+ unless you know the account is warm.")
    if max_delay_sec < min_delay_sec:
        raise ValueError(f"{channel} max delay must be >= min delay.")
    if max_delay_sec > 600:
        raise ValueError(f"{channel} max delay must be <= 600 seconds (10 minutes).")
    if max_delay_sec < 30:
        warnings.append(f"{channel}: max delay below 30s is aggressive; prefer 30-90s or slower for warm-up.")
    return {"min_delay_sec": min_delay_sec, "max_delay_sec": max_delay_sec, "warnings": warnings}


async def _get_setting(db: AsyncSession, key: str) -> str | None:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
    return row.value if row else None


async def _set_setting(db: AsyncSession, key: str, value: str) -> None:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
    if row is None:
        db.add(AppSetting(key=key, value=str(value)))
    else:
        row.value = str(value)
    await db.flush()


async def get_send_interval(db: AsyncSession, channel: str) -> Dict[str, Any]:
    ch = (channel or "EMAIL").upper()
    if ch not in CHANNEL_KEYS:
        ch = "EMAIL"
    min_key, max_key, dmin, dmax = CHANNEL_KEYS[ch]
    raw_min = await _get_setting(db, min_key)
    raw_max = await _get_setting(db, max_key)
    source = "db" if (raw_min is not None or raw_max is not None) else "env"
    min_v = int(raw_min) if raw_min is not None and str(raw_min).strip() != "" else _env_default(min_key, dmin)
    max_v = int(raw_max) if raw_max is not None and str(raw_max).strip() != "" else _env_default(max_key, dmax)
    warnings: List[str] = []
    # Legacy compat: 0/0 means "no pacing" (old tests/config). API save still enforces >=10.
    if int(min_v) == 0 and int(max_v) == 0:
        return {
            "channel": ch, "min_delay_sec": 0, "max_delay_sec": 0, "source": source,
            "warnings": [f"{ch}: pacing disabled (0s). Set >=10s for safe randomized pacing."],
            "defaults": {"min_delay_sec": _env_default(min_key, dmin), "max_delay_sec": _env_default(max_key, dmax)},
        }
    try:
        v = validate_interval(int(min_v), int(max_v), ch)
        min_v, max_v, warnings = v["min_delay_sec"], v["max_delay_sec"], v["warnings"]
    except Exception as e:
        warnings.append(f"Stored {ch} interval was invalid ({e}); using defaults.")
        min_v, max_v = dmin, dmax
    return {
        "channel": ch,
        "min_delay_sec": int(min_v),
        "max_delay_sec": int(max_v),
        "source": source,
        "warnings": warnings,
        "defaults": {"min_delay_sec": _env_default(min_key, dmin), "max_delay_sec": _env_default(max_key, dmax)},
    }


async def get_all_send_intervals(db: AsyncSession) -> Dict[str, Any]:
    email = await get_send_interval(db, "EMAIL")
    whatsapp = await get_send_interval(db, "WHATSAPP")
    return {"email": email, "whatsapp": whatsapp, "presets": PRESETS}


async def set_send_interval(db: AsyncSession, channel: str, min_delay_sec: int, max_delay_sec: int) -> Dict[str, Any]:
    ch = (channel or "EMAIL").upper()
    if ch not in CHANNEL_KEYS:
        raise ValueError("channel must be EMAIL or WHATSAPP")
    min_key, max_key, _, _ = CHANNEL_KEYS[ch]
    v = validate_interval(int(min_delay_sec), int(max_delay_sec), ch)
    await _set_setting(db, min_key, str(v["min_delay_sec"]))
    await _set_setting(db, max_key, str(v["max_delay_sec"]))
    await db.commit()
    out = await get_send_interval(db, ch)
    out["warnings"] = v["warnings"]
    out["source"] = "db"
    return out


def estimate_batch_duration_sec(target_count: int, min_delay_sec: int, max_delay_sec: int) -> Dict[str, Any]:
    n = max(int(target_count or 0) - 1, 0)
    avg = (int(min_delay_sec) + int(max_delay_sec)) / 2.0
    est = int(round(avg * n))
    return {
        "target_count": int(target_count or 0),
        "messages": int(target_count or 0),
        "gaps": n,
        "min_delay_sec": int(min_delay_sec),
        "max_delay_sec": int(max_delay_sec),
        "avg_delay_sec": avg,
        "estimated_total_sec": est,
        "estimated_min_sec": int(min_delay_sec) * n,
        "estimated_max_sec": int(max_delay_sec) * n,
        "label": _duration_label(est, int(min_delay_sec) * n, int(max_delay_sec) * n, int(target_count or 0)),
    }


def _duration_label(est: int, lo: int, hi: int, count: int) -> str:
    if count <= 1:
        return f"{count} lead ≈ under 1 min (no pacing gap needed)" if count == 1 else "0 leads"
    def fmt(s: int) -> str:
        m, sec = divmod(max(int(s), 0), 60)
        if m <= 0:
            return f"{sec}s"
        if sec == 0:
            return f"{m} min"
        return f"{m}m {sec}s"
    if lo == hi:
        return f"{count} leads ≈ {fmt(est)} ({lo}s gap each)"
    return f"{count} leads ≈ {fmt(lo)}–{fmt(hi)} (avg {fmt(est)})"
