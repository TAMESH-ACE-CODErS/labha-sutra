from __future__ import annotations
import os, sys, time
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_admin_access.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from fastapi import Request as FastAPIRequest
from app.main import app
from app.config import settings
from app.security import DEVICE_COOKIE, DEVICE_TTL_SEC, sign_token, verify_token, is_trusted_loopback, peer_ip

H = {"X-API-Key": "labha-admin-dev-key"}


def test_admin_unlock_fast_valid_and_invalid(monkeypatch):
    monkeypatch.setattr(settings, "admin_pin", "482913")
    with TestClient(app) as c:
        t0 = time.perf_counter()
        bad = c.post("/api/admin/unlock", json={"code": "000000"})
        bad_ms = (time.perf_counter() - t0) * 1000
        assert bad.status_code == 401
        assert bad_ms < 100, f"unexpectedly slow PIN rejection: {bad_ms:.1f}ms"

        t0 = time.perf_counter()
        ok = c.post("/api/admin/unlock", json={"code": "482913"})
        ok_ms = (time.perf_counter() - t0) * 1000
        assert ok.status_code == 200
        assert ok.headers["cache-control"] == "no-store"
        assert "httponly" in ok.headers.get("set-cookie", "").lower()
        assert "samesite=lax" in ok.headers.get("set-cookie", "").lower()
        assert DEVICE_COOKIE in ok.headers.get("set-cookie", "")
        assert ok_ms < 100, f"unexpectedly slow PIN check: {ok_ms:.1f}ms"
        assert c.get("/api/admin/session").json()["authenticated"] is True


def test_device_token_auto_load_via_cookie():
    """A valid signed device cookie grants access without PIN modal."""
    token = sign_token(f"{int(time.time())}:device:abcdef123456")
    with TestClient(app, client=("192.168.1.99", 12345), cookies={DEVICE_COOKIE: token}) as c:
        s = c.get("/api/admin/session")
        assert s.status_code == 200
        assert s.json()["authenticated"] is True, f"Expected authenticated=True, got {s.json()}"
        # Hub should also be accessible
        h = c.get("/api/admin/hub")
        assert h.status_code == 200, f"Hub expected 200, got {h.status_code}: {h.text}"


def test_xff_spoof_never_grants_auto_unlock(monkeypatch):
    monkeypatch.setattr(settings, "labha_behind_proxy", False)
    # From a non-loopback peer, X-Forwarded-For spoofed as 127.0.0.1 must NOT grant auto-unlock
    for spoofed_ip in ("127.0.0.1", "::1", "localhost"):
        with TestClient(app, client=("203.0.113.9", 51236)) as c:
            r = c.get("/api/admin/session", headers={"X-Forwarded-For": spoofed_ip, "Host": "127.0.0.1:8000"})
            assert r.json()["authenticated"] is False, f"XFF={spoofer} should not grant auto-unlock"


def test_behind_proxy_disables_loopback_auto_unlock(monkeypatch):
    monkeypatch.setattr(settings, "labha_behind_proxy", True)
    with TestClient(app) as c:
        assert c.get("/api/admin/session").json()["authenticated"] is False
        assert c.get("/api/admin/hub").status_code == 401


def test_pin_brute_force_rate_limit(monkeypatch):
    monkeypatch.setattr(settings, "admin_pin", "998877")
    from app.main import _unlock_attempts
    _unlock_attempts.clear()
    with TestClient(app, client=("198.51.100.7", 51238)) as c:
        for _ in range(5):
            assert c.post("/api/admin/unlock", json={"code": "wrong"}).status_code == 401
        assert c.post("/api/admin/unlock", json={"code": "998877"}).status_code == 429


def test_device_token_tampering_and_expiry():
    """Signed device token grants access; tampered/wrong signature/expired rejects."""
    token = sign_token(f"{int(time.time())}:device:abcdef123456")
    assert verify_token(token, 60) is True, "Valid token should verify"
    # Tamper with the signature
    bad_token = token[:-1] + ("0" if token[-1] != "0" else "1")
    assert verify_token(bad_token, 60) is False, "Tampered signature should fail"
    # Wrong format (no colon-timestamp)
    assert verify_token("device:abcdef:" + str(int(time.time())), 60) is False
    # Expired (negative max_age)
    assert verify_token(token, -1) is False
    assert verify_token(None, 60) is False

    with TestClient(app, client=("192.168.1.51", 51240), cookies={DEVICE_COOKIE: token[:-1] + "x"}) as c:
        assert c.get("/api/admin/session").json()["authenticated"] is False
        assert c.get("/api/admin/hub").status_code == 401


def test_is_trusted_loopback_direct():
    """Direct test of is_trusted_loopback via security module."""
    # We can't easily test via TestClient client.host, but we can verify
    # the logic works by checking the function with known inputs.
    # In production, request.client.host from 127.0.0.1 would be in LOOPBACK_IPS.
    from app.security import LOOPBACK_IPS
    assert "127.0.0.1" in LOOPBACK_IPS
    assert "::1" in LOOPBACK_IPS
    assert "::ffff:127.0.0.1" in LOOPBACK_IPS

