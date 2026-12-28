from __future__ import annotations
import os, sys, time
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_admin_access.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.security import DEVICE_COOKIE, DEVICE_TTL_SEC, sign_token, verify_token


def test_local_dashboard_requires_no_pin_or_api_key(monkeypatch):
    """Trusted loopback opens the dashboard and Admin Hub directly without a PIN."""
    monkeypatch.setattr(settings, "labha_behind_proxy", False)
    assert not hasattr(settings, "admin_pin")
    with TestClient(app, client=("127.0.0.1", 12345)) as c:
        s = c.get("/api/admin/session")
        assert s.status_code == 200
        assert s.json()["authenticated"] is True
        assert s.json()["trusted"] == "loopback"
        h = c.get("/api/admin/hub")
        assert h.status_code == 200, h.text
        assert h.json()["ok"] is True
        # PIN unlock/logout endpoints are permanently removed.
        assert c.post("/api/admin/unlock", json={"code": "anything"}).status_code == 404
        assert c.post("/api/admin/logout").status_code == 404


def test_device_token_auto_load_via_cookie():
    """A valid signed device cookie grants access from a non-loopback peer."""
    token = sign_token(f"{int(time.time())}:device:abcdef123456")
    with TestClient(app, client=("192.168.1.99", 12345), cookies={DEVICE_COOKIE: token}) as c:
        s = c.get("/api/admin/session")
        assert s.status_code == 200
        assert s.json()["authenticated"] is True
        assert s.json()["trusted"] == "device"
        h = c.get("/api/admin/hub")
        assert h.status_code == 200, f"Hub expected 200, got {h.status_code}: {h.text}"


def test_xff_spoof_never_grants_loopback_access(monkeypatch):
    monkeypatch.setattr(settings, "labha_behind_proxy", False)
    for _spoofed_ip in ("127.0.0.1", "::1", "localhost"):
        with TestClient(app, client=("203.0.113.9", 51236)) as c:
            r = c.get("/api/admin/session", headers={"X-Forwarded-For": _spoofed_ip, "Host": "127.0.0.1:8000"})
            assert r.json()["authenticated"] is False
            assert c.get("/api/admin/hub").status_code == 401


def test_behind_proxy_loopback_requires_api_key(monkeypatch):
    monkeypatch.setattr(settings, "labha_behind_proxy", True)
    monkeypatch.setattr(settings, "admin_api_key", "test-proxy-key")
    with TestClient(app, client=("127.0.0.1", 12345)) as c:
        assert c.get("/api/admin/session").json()["authenticated"] is False
        assert c.get("/api/admin/hub").status_code == 401
        s = c.get("/api/admin/session", headers={"X-API-Key": "test-proxy-key"})
        assert s.json()["authenticated"] is True
        assert s.json()["trusted"] == "api_key"
        assert c.get("/api/admin/hub", headers={"X-API-Key": "test-proxy-key"}).status_code == 200


def test_device_token_tampering_and_expiry():
    """Signed device token grants access; tampered/wrong signature/expired rejects."""
    token = sign_token(f"{int(time.time())}:device:abcdef123456")
    assert verify_token(token, 60) is True, "Valid token should verify"
    bad_token = token[:-1] + ("0" if token[-1] != "0" else "1")
    assert verify_token(bad_token, 60) is False, "Tampered signature should fail"
    assert verify_token("device:abcdef:" + str(int(time.time())), 60) is False
    assert verify_token(token, -1) is False
    assert verify_token(None, 60) is False

    with TestClient(app, client=("192.168.1.51", 51240), cookies={DEVICE_COOKIE: token[:-1] + "x"}) as c:
        assert c.get("/api/admin/session").json()["authenticated"] is False
        assert c.get("/api/admin/hub").status_code == 401


def test_is_trusted_loopback_direct():
    from app.security import LOOPBACK_IPS
    assert "127.0.0.1" in LOOPBACK_IPS
    assert "::1" in LOOPBACK_IPS
    assert "::ffff:127.0.0.1" in LOOPBACK_IPS
