from __future__ import annotations
import re
from typing import Dict, Any, Optional
import httpx
from ..config import settings

MOCK_DETAIL = "No real WhatsApp gateway connected — messages will NOT arrive on phones"


def _provider() -> str:
    return (settings.whatsapp_provider or "waha").lower().strip()


def _provider_label(provider: str) -> str:
    return {
        "waha": "WAHA",
        "evolution": "Evolution",
        "cloud_api": "Meta WhatsApp Cloud API",
    }.get(provider, provider.upper())


async def _probe_waha(client: httpx.AsyncClient) -> Dict[str, Any]:
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"live": False, "detail": "WAHA_BASE_URL is empty"}
    headers = {"X-Api-Key": settings.waha_api_key} if settings.waha_api_key else {}
    try:
        r = await client.get(f"{base}/api/sessions", headers=headers)
        if r.status_code >= 300:
            return {"live": False, "detail": f"WAHA returned HTTP {r.status_code}"}
        data = r.json()
        sessions = data if isinstance(data, list) else (data.get("sessions") or [])
        wanted = (settings.waha_session or "default").strip()
        working = [s for s in sessions if isinstance(s, dict)
                   and (not wanted or s.get("name") == wanted)
                   and str(s.get("status", "")).upper() in {"WORKING", "CONNECTED"}]
        if working:
            return {"live": True, "detail": f"WAHA session '{wanted}' is WORKING"}
        return {"live": False, "detail": "WAHA reachable, but no linked WORKING session (scan QR first)"}
    except Exception as e:
        return {"live": False, "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


async def _probe_evolution(client: httpx.AsyncClient) -> Dict[str, Any]:
    base = (settings.evolution_base_url or "").rstrip("/")
    instance = (settings.evolution_instance or "default").strip()
    if not base:
        return {"live": False, "detail": "EVOLUTION_BASE_URL is empty"}
    headers = {"apikey": settings.evolution_api_key} if settings.evolution_api_key else {}
    try:
        r = await client.get(f"{base}/instance/connectionState/{instance}", headers=headers)
        if r.status_code >= 300:
            return {"live": False, "detail": f"Evolution returned HTTP {r.status_code}"}
        state = str((r.json() or {}).get("state", "")).lower()
        if state == "open":
            return {"live": True, "detail": f"Evolution instance '{instance}' is open"}
        return {"live": False, "detail": f"Evolution instance '{instance}' state is '{state or 'unknown'}' (scan QR first)"}
    except Exception as e:
        return {"live": False, "detail": f"Evolution unreachable: {type(e).__name__}: {e}"}


async def _probe_cloud_api(client: httpx.AsyncClient) -> Dict[str, Any]:
    nid = (settings.meta_whatsapp_phone_number_id or "").strip()
    token = (settings.meta_whatsapp_token or "").strip()
    if not nid or not token:
        return {"live": False, "detail": "META_WHATSAPP_PHONE_NUMBER_ID / META_WHATSAPP_TOKEN missing"}
    try:
        r = await client.get(f"https://graph.facebook.com/v20.0/{nid}",
                             headers={"Authorization": f"Bearer {token}"})
        if r.status_code < 300:
            return {"live": True, "detail": f"Meta Cloud API phone id '{nid}' reachable"}
        return {"live": False, "detail": f"Meta Cloud API returned HTTP {r.status_code}: {r.text[:160]}"}
    except Exception as e:
        return {"live": False, "detail": f"Meta Cloud API unreachable: {type(e).__name__}: {e}"}


async def probe_whatsapp_gateway() -> Dict[str, Any]:
    """Fast live probe of the configured WhatsApp gateway.

    Returns mode LIVE only when the gateway is reachable AND linked/ready.
    """
    provider = _provider()
    async with httpx.AsyncClient(timeout=2.5) as client:
        if provider == "evolution":
            probe = await _probe_evolution(client)
        elif provider == "cloud_api":
            probe = await _probe_cloud_api(client)
        else:
            probe = await _probe_waha(client)
    return {
        "mode": "LIVE" if probe["live"] else "MOCK",
        "provider": provider,
        "provider_label": _provider_label(provider),
        "detail": probe["detail"],
        "warning": None if probe["live"] else MOCK_DETAIL,
    }


async def gateway_status() -> Dict[str, Any]:
    wa = await probe_whatsapp_gateway()
    smtp_ready = bool(settings.gmail_smtp_user and settings.gmail_smtp_password)
    email = {
        "mode": "SMTP READY" if smtp_ready else "MOCK",
        "provider": "gmail_smtp",
        "detail": f"SMTP configured for {settings.gmail_smtp_user}" if smtp_ready
                  else "GMAIL_SMTP_USER / GMAIL_SMTP_PASSWORD not set — email messages will NOT be sent",
        "warning": None if smtp_ready else "No SMTP credentials — email messages will NOT arrive",
    }
    return {
        "whatsapp": wa,
        "email": email,
        "whatsapp_mode": wa["mode"],
        "email_mode": email["mode"],
    }


async def check_whatsapp_exists(phone: str | None) -> Dict[str, Any]:
    """Optional pre-send WhatsApp registration check for live gateways.

    If the gateway supports it and the number is not registered, returns
    exists=False so the dispatcher can log NOT_ON_WHATSAPP.
    """
    gw = await probe_whatsapp_gateway()
    if gw["mode"] != "LIVE":
        return {"checked": False, "exists": None, "provider": gw["provider"], "detail": MOCK_DETAIL}
    provider = gw["provider"]
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if not digits:
        return {"checked": False, "exists": None, "provider": provider, "detail": "Missing phone"}

    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            if provider == "waha":
                base = settings.waha_base_url.rstrip("/")
                headers = {"X-Api-Key": settings.waha_api_key} if settings.waha_api_key else {}
                r = await client.get(
                    f"{base}/api/contacts/check-exists",
                    params={"session": settings.waha_session, "phone": digits},
                    headers=headers,
                )
                if r.status_code >= 300:
                    return {"checked": False, "exists": None, "provider": provider,
                            "detail": f"check-exists HTTP {r.status_code}"}
                data = r.json() or {}
                exists = bool(data.get("numberExists", data.get("exists", False)))
                return {"checked": True, "exists": exists, "provider": provider,
                        "detail": "Registered on WhatsApp" if exists else "Number is NOT registered on WhatsApp"}
            if provider == "evolution":
                base = settings.evolution_base_url.rstrip("/")
                headers = {"apikey": settings.evolution_api_key} if settings.evolution_api_key else {}
                r = await client.get(
                    f"{base}/chat/findContacts/{settings.evolution_instance}",
                    params={"phone": digits},
                    headers=headers,
                )
                if r.status_code >= 300:
                    return {"checked": False, "exists": None, "provider": provider,
                            "detail": f"findContacts HTTP {r.status_code}"}
                data = r.json()
                exists = bool(data) if isinstance(data, list) else bool(data or [])
                return {"checked": True, "exists": exists, "provider": provider,
                        "detail": "Registered on WhatsApp" if exists else "Number is NOT registered on WhatsApp"}
        except Exception as e:
            return {"checked": False, "exists": None, "provider": provider,
                    "detail": f"Existence check failed: {type(e).__name__}: {e}"}
    # Cloud API has no reliable public existence endpoint; rely on send response errors.
    return {"checked": False, "exists": None, "provider": provider,
            "detail": "Existence check not available on Meta Cloud API; delivery errors are logged explicitly"}


async def send_whatsapp(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Send via configured live gateway. Never claims success in MOCK mode."""
    to = payload.get("to_phone")
    body = payload.get("body", "")
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        # WAHA not configured at all -> pure mock mode
        return {
            "ok": False, "provider": "none", "mode": "MOCK",
            "event_type": "MOCK_SENT",
            "error_reason": "MOCK_SENT: " + MOCK_DETAIL,
            "error": MOCK_DETAIL,
        }
    gw = await probe_whatsapp_gateway()
    if gw["mode"] != "LIVE" or not to:
        return {
            "ok": False, "provider": gw["provider"], "mode": "MOCK",
            "event_type": "FAILED",
            "error_reason": "FAILED: GATEWAY_UNREACHABLE: " + (gw["detail"] or "No live WhatsApp gateway connected"),
            "error": "No live WhatsApp gateway connected — message was NOT sent to the phone.",
        }
    digits = re.sub(r"\D", "", str(to))
    provider = gw["provider"]
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            if provider == "waha":
                base = settings.waha_base_url.rstrip("/")
                headers = {"Content-Type": "application/json"}
                if settings.waha_api_key:
                    headers["X-Api-Key"] = settings.waha_api_key
                r = await client.post(f"{base}/api/sendText", json={
                    "chatId": f"{digits}@c.us",
                    "text": body,
                    "session": settings.waha_session,
                }, headers=headers)
            elif provider == "evolution":
                base = settings.evolution_base_url.rstrip("/")
                headers = {"Content-Type": "application/json", "apikey": settings.evolution_api_key}
                r = await client.post(f"{base}/message/sendText/{settings.evolution_instance}", json={
                    "number": digits,
                    "text": body,
                }, headers=headers)
            else:  # cloud_api
                nid = settings.meta_whatsapp_phone_number_id
                headers = {
                    "Authorization": f"Bearer {settings.meta_whatsapp_token}",
                    "Content-Type": "application/json",
                }
                r = await client.post(f"https://graph.facebook.com/v20.0/{nid}/messages", json={
                    "messaging_product": "whatsapp",
                    "to": digits,
                    "type": "text",
                    "text": {"body": body},
                }, headers=headers)
        if 200 <= r.status_code < 300:
            return {"ok": True, "provider": provider, "mode": "LIVE",
                    "event_type": "SENT", "status_code": r.status_code, "response": _safe_json(r)}
        detail = f"GATEWAY_ERROR: {_provider_label(provider)} HTTP {r.status_code}"
        return {"ok": False, "provider": provider, "mode": "LIVE",
                "event_type": "FAILED", "error_reason": detail,
                "error": detail, "status_code": r.status_code, "response": _safe_json(r)}
    except Exception as e:
        detail = f"GATEWAY_ERROR: {_provider_label(provider)} unreachable: {e}"
        return {"ok": False, "provider": provider, "mode": "LIVE",
                "event_type": "FAILED", "error_reason": detail, "error": detail}


def _safe_json(r: httpx.Response):
    try:
        return r.json()
    except Exception:
        return {"text": r.text[:500]}
