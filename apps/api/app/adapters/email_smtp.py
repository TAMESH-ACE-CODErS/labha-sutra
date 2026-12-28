from __future__ import annotations
import smtplib
import asyncio
import html as _html
import mimetypes
import urllib.request
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from pathlib import Path
from typing import Dict, Any, List, Tuple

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


def _inline_images(payload: Dict[str, Any]) -> List[Tuple[str, bytes, str, str]]:
    """Return (cid, bytes, mime, filename) for payload inline CID images."""
    out: List[Tuple[str, bytes, str, str]] = []
    for img in (payload.get("inline_images") or []):
        if not isinstance(img, dict):
            continue
        cid = str(img.get("cid") or "").strip().strip("<>")
        if not cid:
            continue
        filename, data, mime = _read_attachment(img)
        if not mime.startswith("image/"):
            continue
        out.append((cid, data, mime, filename))
    return out


def _fallback_html(body: str) -> str:
    escaped = _html.escape(body or "").replace("\n", "<br>")
    return f"<html><body><p>{escaped}</p></body></html>"


def _build_mime(payload: Dict[str, Any], to: str, subject: str, from_addr: str) -> Any:
    """multipart/alternative -> text/plain + multipart/related(text/html + CID images).

    multipart/mixed wraps the tree only when regular file attachments exist.
    """
    body = str(payload.get("body") or "")
    html_body = payload.get("html_body") or _fallback_html(body)
    inline = _inline_images(payload)

    if payload.get("html_body") or inline:
        alt = MIMEMultipart("alternative")
        alt.attach(MIMEText(body, "plain", "utf-8"))
        html_part = MIMEText(html_body, "html", "utf-8")
        if inline:
            related = MIMEMultipart("related")
            related.attach(html_part)
            for cid, data, mime, filename in inline:
                _main, _, _sub = mime.partition("/")
                img = MIMEImage(data, _subtype=_sub or "png")
                img.add_header("Content-ID", f"<{cid}>")
                img.add_header("Content-Disposition", "inline", filename=filename)
                related.attach(img)
            alt.attach(related)
        else:
            alt.attach(html_part)
        msg: Any = alt
    else:
        msg = MIMEText(body, "plain", "utf-8")

    atts = _payload_attachments(payload)
    if atts:
        mixed = MIMEMultipart("mixed")
        mixed.attach(msg)
        for att in atts:
            filename, data, mime = _read_attachment(att)
            maintype, _, subtype = mime.partition("/")
            part = MIMEBase(maintype or "application", subtype or "octet-stream")
            part.set_payload(data)
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=filename)
            mixed.attach(part)
        msg = mixed

    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = subject
    reply_to = str(payload.get("reply_to") or "").strip()
    if reply_to and "@" in reply_to:
        msg["Reply-To"] = reply_to
    return msg


def _test_smtp_sync(user: str, password: str, host: str | None = None, port: int | None = None) -> Dict[str, Any]:
    if not user or not password:
        return {"ok": False, "provider": "smtp", "detail": "SMTP username and password are required."}
    resolved_host = (host or settings.gmail_smtp_host or "smtp.gmail.com").strip() or "smtp.gmail.com"
    resolved_port = int(port or settings.gmail_smtp_port or 587)
    try:
        with smtplib.SMTP(resolved_host, resolved_port, timeout=15) as s:
            s.ehlo()
            s.starttls()
            s.ehlo()
            s.login(user, password)
            try:
                s.quit()
            except Exception:
                pass
        return {"ok": True, "provider": "smtp", "detail": f"SMTP login succeeded for {user} on {resolved_host}:{resolved_port}."}
    except smtplib.SMTPAuthenticationError:
        return {"ok": False, "provider": "smtp", "detail": "SMTP login failed. Check the username/password (for Gmail, use a 16-character App Password)."}
    except (TimeoutError, OSError, smtplib.SMTPException) as e:
        return {"ok": False, "provider": "smtp", "detail": f"SMTP connection failed ({type(e).__name__}). Check host, port, network, and credentials."}
    except Exception as e:
        return {"ok": False, "provider": "smtp", "detail": f"SMTP check failed ({type(e).__name__})."}


async def test_smtp_connection(user: str | None = None, password: str | None = None, host: str | None = None, port: int | None = None) -> Dict[str, Any]:
    """Safe SMTP handshake test. Never sends mail and never returns secrets."""
    resolved_user = (user if user is not None and str(user).strip() else settings.gmail_smtp_user or "").strip()
    resolved_password = (password if password is not None and str(password) != "" else settings.gmail_smtp_password or "")
    if not resolved_user or not resolved_password:
        return {"ok": False, "provider": "smtp", "detail": "SMTP username and password are required."}
    return await asyncio.to_thread(_test_smtp_sync, resolved_user, resolved_password, host, port)


def _send_sync(payload: Dict[str, Any]) -> Dict[str, Any]:
    to = payload.get("to_email")
    subject = payload.get("subject") or "Message from Erster Mond"
    if not to:
        return {"ok": False, "provider": "gmail_smtp", "error": "missing email"}
    if not settings.gmail_smtp_user or not settings.gmail_smtp_password:
        return {"ok": False, "provider": "gmail_smtp", "error": "SMTP not configured"}

    from_name = str(payload.get("from_name") or settings.gmail_from_name or "").replace("<", "").replace(">", "").strip()
    from_addr = f"{from_name} <{settings.gmail_smtp_user}>" if from_name else settings.gmail_smtp_user
    try:
        msg = _build_mime(payload, str(to), subject, from_addr)
    except Exception as e:
        return {"ok": False, "provider": "gmail_smtp", "error": f"FAILED: ATTACHMENT_UNREADABLE {e}"}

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
