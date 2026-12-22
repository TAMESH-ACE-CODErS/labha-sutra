from __future__ import annotations
from typing import Dict, Any


async def send_sms(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Stub for future DLT-approved SMS provider (e.g. MSG91/TextLocal/etc.)."""
    to = payload.get("to_phone")
    if not to:
        return {"ok": False, "provider": "sms_stub", "error": "missing phone"}
    # Intentionally not sending. Wire a real provider here.
    return {
        "ok": False,
        "provider": "sms_stub",
        "error": "SMS adapter not configured. Plug in a DLT-approved provider in app/adapters/sms_stub.py.",
    }
