from __future__ import annotations
import smtplib
import asyncio
from email.message import EmailMessage
from typing import Dict, Any
from ..config import settings


def _send_sync(payload: Dict[str, Any]) -> Dict[str, Any]:
    to = payload.get("to_email")
    subject = payload.get("subject") or "Message from Erster Mond"
    body = payload.get("body", "")
    if not to:
        return {"ok": False, "provider": "gmail_smtp", "error": "missing email"}
    if not settings.gmail_smtp_user or not settings.gmail_smtp_password:
        return {"ok": False, "provider": "gmail_smtp", "error": "SMTP not configured"}

    msg = EmailMessage()
    msg["From"] = f"{settings.gmail_from_name} <{settings.gmail_smtp_user}>"
    msg["To"] = to
    msg["Subject"] = subject
    # plain text; can be extended to HTML
    msg.set_content(body)
    # basic HTML alternative
    html = "<br>".join(body.splitlines())
    msg.add_alternative(f"<html><body><p>{html}</p></body></html>", subtype="html")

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
