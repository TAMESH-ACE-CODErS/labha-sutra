"""Shared auth/sanitization helpers. Never trust proxy headers for loopback identity."""
from __future__ import annotations
import hashlib, hmac, time
from fastapi import Request

from .config import settings

DEVICE_COOKIE = "labha_device_token"
DEVICE_TTL_SEC = 60 * 60 * 24 * 30  # 30 days
LOOPBACK_IPS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def _secret() -> bytes:
    return (settings.session_secret or settings.secret_key or "dev-secret").encode("utf-8")


def sign_token(payload: str) -> str:
    sig = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_token(token: str | None, max_age: int) -> bool:
    if not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    expected = sign_token(payload).rsplit(".", 1)[1]
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        ts = int(payload.split(":")[0])
    except Exception:
        return False
    age = time.time() - ts
    return 0 <= age <= max_age


def peer_ip(request: Request) -> str:
    # shortcut: X-Forwarded-For is deliberately ignored — spoofable on LAN/exposed setups.
    return request.client.host if request.client else "unknown"


def is_trusted_loopback(request: Request) -> bool:
    # Behind a local reverse proxy every remote visitor would look like 127.0.0.1.
    if settings.labha_behind_proxy:
        return False
    return peer_ip(request) in LOOPBACK_IPS


def cookie_secure(request: Request) -> bool:
    return request.url.scheme == "https"


def sanitize_export_cell(value) -> str:
    """Neutralize CSV/XLSX formula injection from user-entered text."""
    s = str(value if value is not None else "")
    if s and s.lstrip(" \t\r\n")[:1] in {"=", "+", "-", "@"}:
        return "'" + s
    return s


def verify_webhook_hmac(raw_body: bytes, secret: str, provided: str | None) -> bool:
    if not secret:
        return True
    if not provided:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided.strip(), expected)
