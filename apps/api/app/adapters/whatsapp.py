from __future__ import annotations
import asyncio
import base64
import mimetypes
import re
from pathlib import Path
from typing import Dict, Any, Optional
import httpx
from ..config import settings
from .email_sender import provider_status as _email_provider_status

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"

MOCK_DETAIL = "No real WhatsApp gateway connected — messages will NOT arrive on phones"


def _provider() -> str:
    return (settings.whatsapp_provider or "waha").lower().strip()


def _provider_label(provider: str) -> str:
    return {
        "waha": "WAHA",
        "evolution": "Evolution",
        "cloud_api": "Meta WhatsApp Cloud API",
    }.get(provider, provider.upper())


async def _probe_waha(client: httpx.AsyncClient, session_name: str | None = None) -> Dict[str, Any]:
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"live": False, "reachable": False, "state": "OFFLINE", "detail": "WAHA_BASE_URL is empty"}
    headers = {"X-Api-Key": settings.waha_api_key} if settings.waha_api_key else {}
    try:
        r = await client.get(f"{base}/api/sessions", headers=headers)
        if r.status_code >= 300:
            return {"live": False, "reachable": True, "state": "REACHABLE", "detail": f"WAHA returned HTTP {r.status_code}"}
        data = r.json()
        sessions = data if isinstance(data, list) else (data.get("sessions") or [])
        wanted = ((session_name or settings.waha_session) or "default").strip()
        working = [s for s in sessions if isinstance(s, dict)
                   and (not wanted or s.get("name") == wanted)
                   and str(s.get("status", "")).upper() in {"WORKING", "CONNECTED"}]
        if working:
            return {"live": True, "reachable": True, "state": "LINKED", "detail": f"WAHA session '{wanted}' is WORKING"}
        return {"live": False, "reachable": True, "state": "REACHABLE", "detail": "WAHA reachable, but no linked WORKING session (scan QR first)"}
    except Exception as e:
        return {"live": False, "reachable": False, "state": "OFFLINE", "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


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


async def probe_whatsapp_gateway(session_name: str | None = None) -> Dict[str, Any]:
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
            probe = await _probe_waha(client, session_name)
    reachable = probe.get("reachable")
    state = probe.get("state") or ("LINKED" if probe["live"] else ("REACHABLE" if reachable else "OFFLINE"))
    warning = None if probe["live"] else MOCK_DETAIL
    if state == "OFFLINE" and provider == "waha":
        warning = "WAHA is not running. No real WhatsApp gateway connected - messages will NOT arrive on phones. Start Docker Desktop and run run.bat to auto-start WAHA on port 3000."
    return {
        "mode": "LIVE" if probe["live"] else "MOCK",
        "provider": provider,
        "provider_label": _provider_label(provider),
        "detail": probe["detail"],
        "warning": warning,
        "reachable": bool(reachable) if reachable is not None else bool(probe["live"]),
        "state": state,
    }


async def gateway_status() -> Dict[str, Any]:
    wa = await probe_whatsapp_gateway()
    email = _email_provider_status()
    return {
        "whatsapp": wa,
        "email": email,
        "whatsapp_mode": wa["mode"],
        "email_mode": email["mode"],
        "email_provider": email.get("provider", "gmail_smtp"),
    }


async def check_whatsapp_exists(phone: str | None, session_name: str | None = None) -> Dict[str, Any]:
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
                    params={"session": session_name or settings.waha_session, "phone": digits},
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


def _waha_headers() -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if settings.waha_api_key:
        headers["X-Api-Key"] = settings.waha_api_key
    return headers


def _session_name(session_name: str | None = None) -> str:
    return ((session_name or settings.waha_session) or "default").strip()


async def waha_session_status(session_name: str | None = None) -> Dict[str, Any]:
    """Reachability + status of one WAHA session (used by the QR connect flow)."""
    name = _session_name(session_name)
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "reachable": False, "exists": False, "status": None,
                "detail": "WAHA_BASE_URL is empty"}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(f"{base}/api/sessions", headers=_waha_headers())
        if r.status_code >= 300:
            return {"ok": False, "reachable": False, "exists": False, "status": None,
                    "detail": f"WAHA returned HTTP {r.status_code}"}
        data = r.json()
        sessions = data if isinstance(data, list) else (data.get("sessions") or [])
        for s in sessions:
            if isinstance(s, dict) and s.get("name") == name:
                status = str(s.get("status") or "")
                return {"ok": True, "reachable": True, "exists": True, "status": status,
                        "detail": f"Session '{name}' is {status or 'unknown'}"}
        return {"ok": True, "reachable": True, "exists": False, "status": None,
                "detail": f"Session '{name}' does not exist yet — start it to get a QR code"}
    except Exception as e:
        return {"ok": False, "reachable": False, "exists": False, "status": None,
                "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


WEBHOOK_EVENTS = ["message", "message.ack", "session.status"]


def _webhook_cfg(url: str | None = None) -> list:
    url = (url or settings.waha_webhook_url or "").strip()
    if not url:
        return []
    entry: Dict[str, Any] = {"url": url, "events": list(WEBHOOK_EVENTS)}
    if (settings.waha_webhook_secret or "").strip():
        entry["headers"] = {"X-Labha-Webhook-Secret": settings.waha_webhook_secret.strip()}
    return [entry]


async def ensure_waha_webhook(session_name: str | None = None, webhook_url: str | None = None) -> Dict[str, Any]:
    """Register Labha's inbound webhook on a WAHA session (idempotent).

    Tries POST /api/sessions/{name}/webhooks first; if the installed WAHA version
    only accepts webhooks at session creation, returns an explicit hint instead
    of failing silently (recreate the session, then rescan the QR).
    """
    name = _session_name(session_name)
    url = (webhook_url or settings.waha_webhook_url or "").strip()
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "WAHA_BASE_URL is empty"}
    if not url:
        return {"ok": False, "detail": "WAHA_WEBHOOK_URL is empty"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            current = await client.get(f"{base}/api/sessions/{name}", headers=_waha_headers())
            if current.status_code < 300:
                try:
                    data = current.json() or {}
                except Exception:
                    data = {}
                hooks = ((data.get("config") or {}).get("webhooks") or data.get("webhooks") or [])
                urls = [str(w.get("url") or "") for w in hooks if isinstance(w, dict)]
                if url in urls:
                    return {"ok": True, "detail": f"Webhook already registered on session '{name}': {url}"}
            entry = _webhook_cfg(url)[0]
            r = await client.post(f"{base}/api/sessions/{name}/webhooks",
                                  json={"url": entry["url"], "events": entry["events"],
                                        **({"headers": entry["headers"]} if "headers" in entry else {})},
                                  headers=_waha_headers())
        if r.status_code < 300:
            return {"ok": True, "detail": f"Webhook registered on session '{name}': {url}"}
        return {"ok": False, "detail": f"WAHA webhook registration HTTP {r.status_code}: {r.text[:200]} — "
                                       f"if this WAHA version only accepts webhooks at session creation, "
                                       f"recreate the session with the webhook (QR rescan required)"}
    except Exception as e:
        return {"ok": False, "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


async def waha_create_session(session_name: str | None = None, *, force_restart: bool = False) -> Dict[str, Any]:
    name = _session_name(session_name)
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "WAHA_BASE_URL is empty"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            st = await waha_session_status(name)
            status = str((st or {}).get("status") or "").upper()
            if force_restart or status == "FAILED":
                rr = await client.post(f"{base}/api/sessions/{name}/restart", json={}, headers=_waha_headers())
                if rr.status_code < 300:
                    return {"ok": True, "restarted": True, "detail": f"Session '{name}' restart requested (HTTP {rr.status_code})."}
                # Fallback: logout/delete + recreate (FAILED sessions often need a clean recreate).
                await client.post(f"{base}/api/sessions/{name}/logout", json={}, headers=_waha_headers())
                await client.delete(f"{base}/api/sessions/{name}", headers=_waha_headers())
                await asyncio.sleep(1.0)
                cr = await client.post(
                    f"{base}/api/sessions",
                    json={"name": name, "start": True, "config": {"webhooks": _webhook_cfg()}},
                    headers=_waha_headers(),
                )
                if cr.status_code < 300 or cr.status_code == 409:
                    return {"ok": True, "restarted": True, "recreated": True, "detail": f"Session '{name}' recreated (HTTP {cr.status_code}) ? fetch its QR code"}
                return {"ok": False, "restarted": False, "detail": f"WAHA restart failed HTTP {rr.status_code}: {rr.text[:160]}; recreate HTTP {cr.status_code}: {cr.text[:160]}"}
            # Create session (idempotent across WAHA versions).
            r = await client.post(
                f"{base}/api/sessions",
                json={"name": name, "config": {"webhooks": _webhook_cfg()}},
                headers=_waha_headers(),
            )
            if r.status_code < 300 or r.status_code == 409:
                return {"ok": True, "detail": f"Session '{name}' created/ready (HTTP {r.status_code}) ? fetch its QR code"}
            # Session may already exist but be STOPPED/FAILED; try explicit start.
            if r.status_code in (400, 422):
                for start_url in (f"{base}/api/sessions/{name}/start", f"{base}/api/sessions/start"):
                    payload = {"name": name} if start_url.endswith("/sessions/start") else None
                    sr = await client.post(start_url, json=payload, headers=_waha_headers())
                    if sr.status_code < 300:
                        return {"ok": True, "detail": f"Session '{name}' started (HTTP {sr.status_code}) ? fetch its QR code"}
                    if sr.status_code == 404:
                        continue
                return {"ok": False, "detail": f"WAHA create session HTTP {r.status_code}: {r.text[:200]}"}
            sr = await client.post(f"{base}/api/sessions/{name}/start", headers=_waha_headers())
            if sr.status_code < 300:
                return {"ok": True, "detail": f"Session '{name}' started (HTTP {sr.status_code}) ? fetch its QR code"}
        return {"ok": False, "detail": f"WAHA create session HTTP {r.status_code}: {r.text[:200]}"}
    except Exception as e:
        return {"ok": False, "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}

async def waha_get_qr(session_name: str | None = None) -> Dict[str, Any]:
    name = _session_name(session_name)
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "WAHA_BASE_URL is empty"}
    candidates = [
        f"{base}/api/{name}/auth/qr",
        f"{base}/api/sessions/{name}/auth/qr",
        f"{base}/api/screenshot?session={name}",
    ]
    tried: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for url in candidates:
                tried.append(url)
                try:
                    r = await client.get(url, headers={**_waha_headers(), "Accept": "image/png,application/json,*/*"})
                except Exception as e:
                    tried[-1] = f"{url} ({type(e).__name__})"
                    continue
                ct = (r.headers.get("content-type") or "").lower()
                if r.status_code == 404:
                    continue
                if r.status_code >= 300:
                    body = (r.text or "")
                    if r.status_code in (422, 500) and "FAILED" in body.upper():
                        st = await waha_session_status(name)
                        status = str((st or {}).get("status") or "FAILED").upper()
                        return {"ok": False, "needs_restart": True, "session_status": status,
                                "detail": f"WhatsApp session '{name}' is {status}. Restart the session to get a new QR code.",
                                "tried": tried[-3:]}
                    # keep trying other endpoints, but remember last meaningful error
                    tried[-1] = f"{url} -> HTTP {r.status_code}: {body[:120]}"
                    continue
                # Binary image response
                if ct.startswith("image/") and r.content:
                    b64 = base64.b64encode(r.content).decode("ascii")
                    mime = ct.split(";")[0].strip() or "image/png"
                    return {"ok": True, "qr": f"data:{mime};base64,{b64}", "ref": None,
                            "detail": "Scan this QR with WhatsApp ? Linked Devices", "source": url}
                # JSON response
                data = None
                try:
                    data = r.json()
                except Exception:
                    data = None
                if isinstance(data, dict):
                    value = data.get("value") or data.get("qr") or data.get("data") or data.get("image") or data.get("base64") or ""
                    if isinstance(value, str) and value.strip():
                        value = value.strip()
                        if value.startswith("data:image"):
                            qr_value = value
                        elif value.startswith("http://") or value.startswith("https://"):
                            # rare: URL to QR image; frontend expects data URI/src - pass through
                            qr_value = value
                        else:
                            # assume raw base64 png
                            qr_value = f"data:image/png;base64,{value}"
                        return {"ok": True, "qr": qr_value, "ref": data.get("ref"), "mimetype": data.get("mimetype"),
                                "detail": "Scan this QR with WhatsApp ? Linked Devices", "source": url}
                # Plain text data URI
                text = (r.text or "").strip()
                if text.startswith("data:image"):
                    return {"ok": True, "qr": text, "ref": None, "detail": "Scan this QR with WhatsApp ? Linked Devices", "source": url}
                # No usable payload; try next
                tried[-1] = f"{url} -> HTTP {r.status_code} but no QR payload (ct={ct or 'unknown'})"
        # All failed - include session state for diagnosis.
        st = await waha_session_status(name)
        status = str((st or {}).get("status") or "").upper() or None
        if status == "FAILED":
            return {"ok": False, "needs_restart": True, "session_status": "FAILED",
                    "detail": f"WhatsApp session '{name}' is FAILED. Click Restart session to reset it, then scan a new QR.",
                    "tried": tried[-3:]}
        detail = "WAHA QR not available. Tried: " + " | ".join(tried[-3:])
        detail += f". Session status: {status or 'unknown'} ({(st or {}).get('detail') or 'no detail'})."
        if status == "STARTING":
            detail += " Session is STARTING - wait a moment and retry."
        return {"ok": False, "detail": detail[:500], "status": status, "session_status": status, "tried": tried[-3:]}
    except Exception as e:
        return {"ok": False, "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}

async def waha_stop_session(session_name: str | None = None) -> Dict[str, Any]:
    name = _session_name(session_name)
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "WAHA_BASE_URL is empty"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(f"{base}/api/sessions/{name}/stop", headers=_waha_headers())
        if r.status_code < 300:
            return {"ok": True, "detail": f"Session '{name}' stopped"}
        return {"ok": False, "detail": f"WAHA stop session HTTP {r.status_code}: {r.text[:200]}"}
    except Exception as e:
        return {"ok": False, "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


async def waha_disconnect_session(session_name: str | None = None, revoke: bool = True) -> Dict[str, Any]:
    """Logout/stop a WAHA session so a stale or linked device can be cleanly re-linked."""
    name = _session_name(session_name)
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "WAHA_BASE_URL is empty"}
    try:
        st = await waha_session_status(name)
        prev = str((st or {}).get("status") or "").upper() or None
        exists = bool((st or {}).get("exists"))
        if not exists and not prev:
            return {"ok": True, "previous_status": prev, "action_taken": None, "status": None,
                    "detail": f"Session '{name}' does not exist."}
        async with httpx.AsyncClient(timeout=10.0) as client:
            # FAILED/stuck sessions are often unrecoverable by logout; wipe state.
            if exists and prev == "FAILED":
                dr = await client.delete(f"{base}/api/sessions/{name}", headers=_waha_headers())
                if dr.status_code < 300:
                    return {"ok": True, "previous_status": prev, "action_taken": "delete", "status": None,
                            "detail": f"Session '{name}' failed state wiped (DELETE)."}
            if not revoke:
                return {"ok": True, "previous_status": prev, "action_taken": None, "status": prev,
                        "detail": "revoke disabled; session left as-is."}
            lr = await client.post(f"{base}/api/sessions/{name}/logout", json={}, headers=_waha_headers())
            if lr.status_code < 300:
                return {"ok": True, "previous_status": prev, "action_taken": "logout", "status": "STOPPED",
                        "detail": f"Session '{name}' unlinked (logout)."}
            if lr.status_code in (404, 422, 500):
                sr = await client.post(f"{base}/api/sessions/{name}/stop", headers=_waha_headers())
                if sr.status_code < 300:
                    return {"ok": True, "previous_status": prev, "action_taken": "stop", "status": "STOPPED",
                            "detail": f"Logout unavailable (HTTP {lr.status_code}); stopped session."}
                dr = await client.delete(f"{base}/api/sessions/{name}", headers=_waha_headers())
                if dr.status_code < 300:
                    return {"ok": True, "previous_status": prev, "action_taken": "delete", "status": None,
                            "detail": f"Session '{name}' wiped via DELETE after logout/stop fallback."}
                return {"ok": False, "previous_status": prev, "action_taken": None, "status": prev,
                        "detail": f"WAHA logout HTTP {lr.status_code}: {(lr.text or '')[:120]}; stop HTTP {sr.status_code}: {(sr.text or '')[:120]}"}
            # Unexpected logout error: try stop as a safe fallback.
            sr = await client.post(f"{base}/api/sessions/{name}/stop", headers=_waha_headers())
            if sr.status_code < 300:
                return {"ok": True, "previous_status": prev, "action_taken": "stop", "status": "STOPPED",
                        "detail": f"Logout failed (HTTP {lr.status_code}); stopped session."}
            return {"ok": False, "previous_status": prev, "action_taken": None, "status": prev,
                    "detail": f"WAHA logout HTTP {lr.status_code}: {(lr.text or '')[:160]}"}
    except Exception as e:
        return {"ok": False, "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


async def waha_reset_and_qr(session_name: str | None = None) -> Dict[str, Any]:
    """Revoke/reset a WAHA session then recreate it so a fresh QR can be scanned."""
    name = _session_name(session_name)
    base = (settings.waha_base_url or "").rstrip("/")
    if not base:
        return {"ok": False, "detail": "WAHA_BASE_URL is empty"}
    disc = await waha_disconnect_session(name, revoke=True)
    await asyncio.sleep(1.0)
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            # Ensure stale session state is gone, then recreate cleanly.
            await client.delete(f"{base}/api/sessions/{name}", headers=_waha_headers())
            await asyncio.sleep(0.5)
            cr = await client.post(
                f"{base}/api/sessions",
                json={"name": name, "start": True, "config": {"webhooks": _webhook_cfg()}},
                headers=_waha_headers(),
            )
            ok = cr.status_code < 300 or cr.status_code == 409
            if ok:
                try:
                    await ensure_waha_webhook(name)
                except Exception:
                    pass
            st = await waha_session_status(name)
            state = str((st or {}).get("status") or "").upper() or None
            return {
                "ok": bool(ok),
                "session": name,
                "previous_status": disc.get("previous_status"),
                "action_taken": disc.get("action_taken"),
                "status": state,
                "state": state,
                "detail": f"Session '{name}' reset. Fetching a fresh QR..." if ok else f"WAHA recreate HTTP {cr.status_code}: {(cr.text or '')[:160]}",
            }
    except Exception as e:
        return {"ok": False, "session": name, "previous_status": disc.get("previous_status"),
                "action_taken": disc.get("action_taken"), "detail": f"WAHA unreachable: {type(e).__name__}: {e}"}


def _payload_attachments(payload: Dict[str, Any]) -> list:
    atts = [a for a in (payload.get("attachments") or []) if isinstance(a, dict) and a.get("url")]
    if not atts and payload.get("media_url"):
        url = str(payload["media_url"])
        mime = mimetypes.guess_type(url.split("?")[0])[0] or "image/jpeg"
        kind = "document" if mime == "application/pdf" else "image"
        atts = [{"kind": kind, "url": url, "mime": mime, "filename": Path(url.split("?")[0]).name or "media"}]
    return atts


def _local_upload_file(url: str):
    if str(url).startswith("/uploads/"):
        p = UPLOAD_DIR / Path(str(url)).name
        return p if p.is_file() else None
    return None


def _attachment_mime(att: Dict[str, Any]) -> str:
    return str(att.get("mime") or mimetypes.guess_type(str(att.get("filename") or att.get("url") or "").split("?")[0])[0] or "application/octet-stream")


def _attachment_filename(att: Dict[str, Any]) -> str:
    return str(att.get("filename") or Path(str(att.get("url") or "").split("?")[0]).name or "attachment")


def _attachment_data_uri(att: Dict[str, Any]) -> str | None:
    """Local uploaded file → data: URI (WAHA/Evolution can read it without a public URL). None if not local."""
    p = _local_upload_file(str(att.get("url") or ""))
    if p is None:
        return None
    return f"data:{_attachment_mime(att)};base64," + base64.b64encode(p.read_bytes()).decode()


def _attachment_base64(att: Dict[str, Any]) -> str | None:
    p = _local_upload_file(str(att.get("url") or ""))
    if p is None:
        return None
    return base64.b64encode(p.read_bytes()).decode()


async def _send_waha_media(client: httpx.AsyncClient, base: str, session_name: str, digits: str,
                           body: str, attachments: list):
    """Send each attachment via WAHA sendImage/sendFile. First attachment carries the body as caption."""
    last = None
    for i, att in enumerate(attachments):
        kind = str(att.get("kind") or "").lower()
        endpoint = "sendImage" if kind == "image" else "sendFile"
        data_uri = _attachment_data_uri(att)
        url = str(att.get("url") or "")
        if data_uri:
            file_obj = {"path": data_uri, "mimetype": _attachment_mime(att), "filename": _attachment_filename(att)}
        else:
            file_obj = {"url": url, "mimetype": _attachment_mime(att), "filename": _attachment_filename(att)}
        caption = body if i == 0 else str(att.get("caption") or "")
        r = await client.post(f"{base}/api/{endpoint}", json={
            "chatId": f"{digits}@c.us", "session": session_name, "caption": caption, "file": file_obj,
        }, headers=_waha_headers())
        last = _safe_json(r)
        if r.status_code >= 300:
            detail = f"FAILED: GATEWAY_ERROR WAHA {endpoint} HTTP {r.status_code}: {r.text[:200]}"
            return False, detail, last
    return True, "", last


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
    session_name = _session_name(payload.get("wa_session"))
    attachments = _payload_attachments(payload)
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            if provider == "waha":
                base = settings.waha_base_url.rstrip("/")
                if attachments:
                    ok, detail, resp = await _send_waha_media(client, base, session_name, digits, body, attachments)
                    if not ok:
                        return {"ok": False, "provider": provider, "mode": "LIVE", "event_type": "FAILED",
                                "error_reason": detail, "error": detail, "response": resp}
                    return {"ok": True, "provider": provider, "mode": "LIVE", "event_type": "SENT",
                            "attachments_sent": len(attachments), "response": resp}
                r = await client.post(f"{base}/api/sendText", json={
                    "chatId": f"{digits}@c.us",
                    "text": body,
                    "session": session_name,
                }, headers=_waha_headers())
            elif provider == "evolution":
                base = settings.evolution_base_url.rstrip("/")
                headers = {"Content-Type": "application/json", "apikey": settings.evolution_api_key}
                if attachments:
                    last = None
                    for i, att in enumerate(attachments):
                        local_b64 = _attachment_base64(att)
                        media_value = local_b64 if local_b64 is not None else str(att.get("url") or "")
                        caption = body if i == 0 else str(att.get("caption") or "")
                        r = await client.post(f"{base}/message/sendMedia/{settings.evolution_instance}", json={
                            "number": digits,
                            "mediatype": "image" if str(att.get("kind") or "").lower() == "image" else "document",
                            "caption": caption, "media": media_value,
                            "fileName": _attachment_filename(att), "mimetype": _attachment_mime(att),
                        }, headers=headers)
                        last = _safe_json(r)
                        if r.status_code >= 300:
                            detail = f"GATEWAY_ERROR: Evolution sendMedia HTTP {r.status_code}"
                            return {"ok": False, "provider": provider, "mode": "LIVE", "event_type": "FAILED",
                                    "error_reason": detail, "error": detail, "response": last}
                    return {"ok": True, "provider": provider, "mode": "LIVE", "event_type": "SENT",
                            "attachments_sent": len(attachments), "response": last}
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
                if attachments:
                    last = None
                    for i, att in enumerate(attachments):
                        url = str(att.get("url") or "")
                        if not url.startswith("http"):
                            detail = "FAILED: GATEWAY_ERROR Meta Cloud API media requires a public http(s) media URL"
                            return {"ok": False, "provider": provider, "mode": "LIVE", "event_type": "FAILED",
                                    "error_reason": detail, "error": detail}
                        kind = str(att.get("kind") or "").lower()
                        mtype = kind if kind in ("image", "document", "video") else "document"
                        media_obj = {"link": url}
                        caption = body if i == 0 else str(att.get("caption") or "")
                        if caption:
                            media_obj["caption"] = caption
                        if mtype == "document":
                            media_obj["filename"] = _attachment_filename(att)
                        r = await client.post(f"https://graph.facebook.com/v20.0/{nid}/messages", json={
                            "messaging_product": "whatsapp", "to": digits, "type": mtype, mtype: media_obj,
                        }, headers=headers)
                        last = _safe_json(r)
                        if r.status_code >= 300:
                            detail = f"GATEWAY_ERROR: Meta Cloud API HTTP {r.status_code}"
                            return {"ok": False, "provider": provider, "mode": "LIVE", "event_type": "FAILED",
                                    "error_reason": detail, "error": detail, "response": last}
                    return {"ok": True, "provider": provider, "mode": "LIVE", "event_type": "SENT",
                            "attachments_sent": len(attachments), "response": last}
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
