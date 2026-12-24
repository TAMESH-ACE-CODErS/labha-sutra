from __future__ import annotations
import smtplib
import asyncio
import mimetypes
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, Any

from ..config import settings

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


def _read_attachment(att: Dict[str, Any]) -> tuple[str, bytes, str]:
    """Return (filename, bytes, mime) for a local /uploads/ file or an http(s) URL."""
    url = str(att.get("url") or "")
    filename = str(att.get("filename") or Path(url.split("?")[0]).name or "attachment")
    mime = str(att.get("mime") or mimetypes.guess_type(filename)[0] or "application/octet-stream")
    if url.startswith("/uploads/"):
        path = UPLOAD_DIR / Path(url).name
        if not path.is_file():
            raise FileNotFoundError(f"local upload not found: {path.name}")
        return filename, path.read_bytes(), mime
    if url.startswith("http://") or url.startswith("https://"):
        with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310 - operator-supplied template URL
            data = resp.read(MAX_ATTACHMENT_BYTES + 1)
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise ValueError("remote attachment exceeds 20 MB")
        return filename, data, mime
    raise ValueError(f"unsupported attachment URL: {url[:80]}")


def _payload_attachments(payload: Dict[str, Any]) -> list:
    atts = [a for a in (payload.get("attachments") or []) if isinstance(a, dict) and a.get("url")]
    if not atts and payload.get("media_url"):
        atts = [{"url": str(payload["media_url"])}]
    return atts


def _send_sync(payload: Dict[str, Any]) -> Dict[str, Any]:
    to = payload.get("to_email")
    subject = payload.get("subject") or "Message from Erster Mond"
    body = payload.get("body", "")
    if not to:
        return {"ok": False, "provider": "gmail_smtp", "error": "missing email"}
    if not settings.gmail_smtp_user or not settings.gmail_smtp_password:
        return {"ok": False, "provider": "gmail_smtp", "error": "SMTP not configured"}

    from_name = str(payload.get("from_name") or settings.gmail_from_name or "").replace("<", "").replace(">", "").strip()
    msg = EmailMessage()
    msg["From"] = f"{from_name} <{settings.gmail_smtp_user}>" if from_name else settings.gmail_smtp_user
    reply_to = str(payload.get("reply_to") or "").strip()
    if reply_to and "@" in reply_to:
        msg["Reply-To"] = reply_to
    msg["To"] = to
    msg["Subject"] = subject
    # plain text; can be extended to HTML
    msg.set_content(body)
    # basic HTML alternative
    html = "<br>".join(body.splitlines())
    msg.add_alternative(f"<html><body><p>{html}</p></body></html>", subtype="html")

    for att in _payload_attachments(payload):
        try:
            filename, data, mime = _read_attachment(att)
        except Exception as e:
            return {"ok": False, "provider": "gmail_smtp",
                    "error": f"FAILED: ATTACHMENT_UNREADABLE {att.get('filename') or att.get('url')}: {e}"}
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "octet-stream",
                           filename=filename)

    with smtplib.SMTP(settings.gmail_smtp_host, settings.gmail_smtp_port, timeout=30) as s:
        s.starttls()
        s.login(settings.gmail_smtp_user, settings.gmail_smtp_password)
        s.send_message(msg)
    return {"ok": True, "provider": "gmail_smtp"}


async def send_email(payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(_send_sync, payload)
    except Exception as e:
        return {"ok": False, "provider": "gmail_smtp", "error": str(e)}
