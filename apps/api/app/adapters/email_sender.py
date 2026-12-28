from __future__ import annotations
import base64
import html as _html
from typing import Any, Dict

import httpx

from ..config import settings
from .email_smtp import _payload_attachments, _read_attachment
from .email_smtp import send_email as _send_via_gmail_smtp

PROVIDER_LABELS = {"gmail_smtp": "Gmail SMTP", "resend": "Resend"}
SUPPORTED_PROVIDERS = ("gmail_smtp", "resend")


def active_email_provider() -> str:
    return (settings.email_provider or "gmail_smtp").strip().lower()


def _mock_fallback(provider: str, reason: str) -> Dict[str, Any]:
    detail = f"MOCK_SENT: {reason} — email NOT sent"
    return {"ok": False, "provider": provider or "unknown", "mode": "MOCK",
            "event_type": "MOCK_SENT", "error_reason": detail, "error": detail}


def provider_status() -> Dict[str, Any]:
    """Status block used by gateway_status()/health. Never raises on bad config."""
    provider = active_email_provider()
    label = PROVIDER_LABELS.get(provider, provider.upper())
    if provider == "gmail_smtp":
        configured = bool(settings.gmail_smtp_user and settings.gmail_smtp_password)
        return {
            "mode": "SMTP READY" if configured else "MOCK",
            "provider": provider, "provider_label": label, "configured": configured,
            "detail": f"SMTP configured for {settings.gmail_smtp_user}" if configured
                      else "GMAIL_SMTP_USER / GMAIL_SMTP_PASSWORD not set — email messages will NOT be sent",
            "warning": None if configured else "No SMTP credentials — email messages will NOT arrive",
        }
    if provider == "resend":
        missing = [name for name, val in (("RESEND_API_KEY", settings.resend_api_key),
                                          ("RESEND_FROM_EMAIL", settings.resend_from_email)) if not (val or "").strip()]
        configured = not missing
        return {
            "mode": "RESEND READY" if configured else "MOCK",
            "provider": provider, "provider_label": label, "configured": configured,
            "detail": f"Resend configured for sender {settings.resend_from_email}" if configured
                      else f"EMAIL_PROVIDER=resend but {'/'.join(missing)} missing — emails will NOT be sent (MOCK/DRY_RUN)",
            "warning": None if configured else "Resend selected but not configured — emails will NOT arrive",
        }
    return {
        "mode": "MOCK", "provider": provider, "provider_label": label, "configured": False,
        "detail": f"Unsupported EMAIL_PROVIDER='{provider}' (supported: {', '.join(SUPPORTED_PROVIDERS)}) — emails will NOT be sent",
        "warning": "Unknown email provider — emails will NOT arrive",
    }


async def _send_via_resend(payload: Dict[str, Any]) -> Dict[str, Any]:
    to = payload.get("to_email")
    if not to:
        return {"ok": False, "provider": "resend", "event_type": "FAILED",
                "error_reason": "FAILED: missing email", "error": "missing email"}
    key = (settings.resend_api_key or "").strip()
    from_email = (settings.resend_from_email or "").strip()
    missing = [name for name, val in (("RESEND_API_KEY", key), ("RESEND_FROM_EMAIL", from_email)) if not val]
    if missing:
        return _mock_fallback("resend", f"EMAIL_PROVIDER=resend but {'/'.join(missing)} missing in .env "
                                        f"(set them or switch EMAIL_PROVIDER=gmail_smtp)")

    from_name = str(payload.get("from_name") or settings.gmail_from_name or "").replace("<", "").replace(">", "").strip()
    body_text = str(payload.get("body", "") or "")
    html_fallback = _html.escape(body_text).replace("\n", "<br>")
    request: Dict[str, Any] = {
        "from": f"{from_name} <{from_email}>" if from_name else from_email,
        "to": [to],
        "subject": payload.get("subject") or "Message from Erster Mond",
        "text": body_text,
        "html": payload.get("html_body") or f"<html><body><p>{html_fallback}</p></body></html>",
    }
    reply_to = str(payload.get("reply_to") or "").strip()
    if reply_to and "@" in reply_to:
        request["reply_to"] = reply_to

    attachments = []
    for att in _payload_attachments(payload):
        try:
            filename, data, _mime = _read_attachment(att)
        except Exception as e:
            detail = f"FAILED: ATTACHMENT_UNREADABLE {att.get('filename') or att.get('url')}: {e}"
            return {"ok": False, "provider": "resend", "event_type": "FAILED",
                    "error_reason": detail, "error": detail}
        attachments.append({"filename": filename, "content": base64.b64encode(data).decode()})
    if attachments:
        request["attachments"] = attachments

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post("https://api.resend.com/emails", json=request, headers={
                "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            })
        try:
            data = r.json() or {}
        except Exception:
            data = {"text": r.text[:300]}
        if 200 <= r.status_code < 300 and data.get("id"):
            return {"ok": True, "provider": "resend", "event_type": "SENT",
                    "provider_message_id": data.get("id"), "response": data}
        detail = f"FAILED: RESEND_ERROR HTTP {r.status_code}: {str(data.get('message') or r.text[:200])}"
        return {"ok": False, "provider": "resend", "event_type": "FAILED",
                "error_reason": detail, "error": detail, "response": data}
    except Exception as e:
        detail = f"FAILED: RESEND_ERROR unreachable: {type(e).__name__}: {e}"
        return {"ok": False, "provider": "resend", "event_type": "FAILED",
                "error_reason": detail, "error": detail}


async def send_email(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Provider-router matching the dispatcher CHANNEL_SENDERS contract.

    gmail_smtp  -> existing SMTP transport (smtp.gmail.com etc.)
    resend      -> Resend REST API (needs RESEND_API_KEY + RESEND_FROM_EMAIL)
    anything else / resend unconfigured -> explicit MOCK_SENT fallback, never raises.
    """
    provider = active_email_provider()
    if provider == "gmail_smtp":
        return await _send_via_gmail_smtp(payload)
    if provider == "resend":
        return await _send_via_resend(payload)
    return _mock_fallback(provider, f"unsupported EMAIL_PROVIDER='{provider}' "
                                    f"(supported: {', '.join(SUPPORTED_PROVIDERS)})")
