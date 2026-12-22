from __future__ import annotations
import httpx
from typing import Dict, Any
from ..config import settings


async def send_whatsapp(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Adapter for WAHA-like local API. Safe no-op when not configured."""
    to = payload.get("to_phone")
    body = payload.get("body", "")
    if not settings.waha_base_url or not to:
        return {"ok": False, "provider": "waha", "error": "WAHA not configured or missing phone"}

    # WAHA sendText shape (common default). Adjust per your WAHA version.
    url = f"{settings.waha_base_url.rstrip('/')}/api/sendText"
    headers = {"Content-Type": "application/json"}
    if settings.waha_api_key:
        headers["X-Api-Key"] = settings.waha_api_key
    data = {
        "chatId": f"{to.replace('+','')}@c.us",
        "text": body,
        "session": settings.waha_session,
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(url, json=data, headers=headers)
        if r.status_code >= 200 and r.status_code < 300:
            return {"ok": True, "provider": "waha", "status_code": r.status_code, "response": _safe_json(r)}
        return {"ok": False, "provider": "waha", "status_code": r.status_code, "response": _safe_json(r)}
    except Exception as e:
        return {"ok": False, "provider": "waha", "error": str(e)}


def _safe_json(r: httpx.Response):
    try:
        return r.json()
    except Exception:
        return {"text": r.text[:500]}
