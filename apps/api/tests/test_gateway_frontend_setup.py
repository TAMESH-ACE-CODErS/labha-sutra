"""Gateway setup tests: WAHA QR proxy + Gmail SMTP config/test.

No live sends. No real .env or DB mutation: uses tmp env file and monkeypatched settings/senders.
"""
import os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_gateway_setup.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
import app.main as main_mod


H = {"X-API-Key": "labha-admin-dev-key"}


def _client():
    return TestClient(app)


def test_email_config_get_masks_password(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "email_provider", "gmail_smtp")
    monkeypatch.setattr(settings, "gmail_smtp_user", "owner@gmail.com")
    monkeypatch.setattr(settings, "gmail_smtp_password", "super-secret-app-password")

    with _client() as c:
        r = c.get("/api/gateways/email/config", headers=H)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["gmail_user"] == "owner@gmail.com"
    assert data["configured"] is True
    assert data["password_set"] is True
    assert "gmail_app_password" not in data
    assert "super-secret-app-password" not in r.text


def test_email_config_save_upserts_only_two_env_keys(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("SECRET_KEY=keep-me\nADMIN_API_KEY=keep-api\n# comment\nGMAIL_SMTP_USER=old@gmail.com\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "gmail_smtp_user", "")
    monkeypatch.setattr(settings, "gmail_smtp_password", "")

    with _client() as c:
        r = c.post("/api/gateways/email/config", headers=H, json={
            "gmail_user": "NEW@GMAIL.COM",
            "gmail_app_password": "abcd efgh ijkl mnop",
        })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["gmail_user"] == "new@gmail.com"
    assert data["configured"] is True
    assert "gmail_app_password" not in data
    assert "abcdefghijklmnop" not in r.text
    saved = env_path.read_text(encoding="utf-8")
    assert "SECRET_KEY=keep-me" in saved
    assert "ADMIN_API_KEY=keep-api" in saved
    assert "# comment" in saved
    assert "GMAIL_SMTP_USER=new@gmail.com" in saved
    assert "GMAIL_SMTP_PASSWORD=abcdefghijklmnop" in saved
    assert saved.count("GMAIL_SMTP_USER=") == 1
    assert saved.count("GMAIL_SMTP_PASSWORD=") == 1
    assert settings.gmail_smtp_user == "new@gmail.com"
    assert settings.gmail_smtp_password == "abcdefghijklmnop"


def test_email_config_save_creates_env_when_missing(monkeypatch, tmp_path):
    env_path = tmp_path / "missing" / ".env"
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "gmail_smtp_user", "")
    monkeypatch.setattr(settings, "gmail_smtp_password", "")

    with _client() as c:
        r = c.post("/api/gateways/email/config", headers=H, json={
            "gmail_user": "first@gmail.com",
            "gmail_app_password": "abcdefghijklmnop",
        })
    assert r.status_code == 200, r.text
    assert env_path.exists()
    saved = env_path.read_text(encoding="utf-8")
    assert "GMAIL_SMTP_USER=first@gmail.com" in saved
    assert "GMAIL_SMTP_PASSWORD=abcdefghijklmnop" in saved
    assert "SECRET_KEY" not in saved


def test_email_config_rejects_injection_and_invalid_inputs(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("SECRET_KEY=keep-me\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "gmail_smtp_user", "before@gmail.com")
    monkeypatch.setattr(settings, "gmail_smtp_password", "beforepass")

    with _client() as c:
        inj = c.post("/api/gateways/email/config", headers=H, json={
            "gmail_user": "ok@gmail.com\nOTHER_KEY=evil",
            "gmail_app_password": "abcdefghijklmnop",
        })
        assert inj.status_code == 400
        assert "OTHER_KEY" not in env_path.read_text(encoding="utf-8")

        bad_email = c.post("/api/gateways/email/config", headers=H, json={
            "gmail_user": "not-an-email",
            "gmail_app_password": "abcdefghijklmnop",
        })
        assert bad_email.status_code == 400

        bad_pwd = c.post("/api/gateways/email/config", headers=H, json={
            "gmail_user": "ok@gmail.com",
            "gmail_app_password": "short",
        })
        assert bad_pwd.status_code == 400

    saved = env_path.read_text(encoding="utf-8")
    assert saved == "SECRET_KEY=keep-me\n"
    assert settings.gmail_smtp_user == "before@gmail.com"
    assert settings.gmail_smtp_password == "beforepass"


def test_email_test_connection_success_auth_failure_timeout(monkeypatch):
    monkeypatch.setattr(settings, "email_provider", "gmail_smtp")
    monkeypatch.setattr(settings, "gmail_smtp_user", "saved@gmail.com")
    monkeypatch.setattr(settings, "gmail_smtp_password", "savedpassword1234")

    class FakeSMTP:
        def __init__(self, host, port, timeout=0):
            self.host = host; self.port = port; self.timeout = timeout
            self.actions = []
        def __enter__(self): return self
        def __exit__(self, exc_type, exc, tb): return False
        def ehlo(self): self.actions.append("ehlo")
        def starttls(self): self.actions.append("starttls")
        def login(self, user, password): self.actions.append(("login", user, password))
        def quit(self): self.actions.append("quit")
        def sendmail(self, *a, **k): raise AssertionError("sendmail must not be called")
        def send_message(self, *a, **k): raise AssertionError("send_message must not be called")

    import smtplib
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    with _client() as c:
        ok = c.post("/api/gateways/email/test", headers=H, json={"gmail_user": "x@gmail.com", "gmail_app_password": "abcdefghijklmnop"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["ok"] is True
    assert "abcdefghijklmnop" not in ok.text

    class AuthFailSMTP(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"bad auth")
    monkeypatch.setattr(smtplib, "SMTP", AuthFailSMTP)
    with _client() as c:
        bad = c.post("/api/gateways/email/test", headers=H, json={"gmail_user": "x@gmail.com", "gmail_app_password": "abcdefghijklmnop"})
    assert bad.status_code == 200
    b = bad.json()
    assert b["ok"] is False
    assert "login failed" in b["detail"].lower()
    assert "abcdefghijklmnop" not in bad.text
    assert "535" not in bad.text

    class TimeoutSMTP(FakeSMTP):
        def __init__(self, *a, **k): raise TimeoutError("nope")
    monkeypatch.setattr(smtplib, "SMTP", TimeoutSMTP)
    with _client() as c:
        to = c.post("/api/gateways/email/test", headers=H, json={"gmail_user": "x@gmail.com", "gmail_app_password": "abcdefghijklmnop"})
    assert to.status_code == 200
    t = to.json()
    assert t["ok"] is False
    assert "connection failed" in (t["detail"].lower()) or "smtp" in t["detail"].lower()
    assert "abcdefghijklmnop" not in to.text


def test_waha_qr_start_and_unreachable(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_provider", "waha")

    async def fake_create(name=None):
        return {"ok": True, "detail": "Session 'default' started"}
    async def fake_hook(name=None, url=None):
        return {"ok": True, "detail": "webhook ok"}
    async def fake_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "SCAN_QR_CODE", "detail": "Session 'default' is SCAN_QR_CODE"}
    async def fake_qr(name=None):
        return {"ok": True, "qr": "data:image/png;base64,AAA=", "detail": "Scan this QR"}

    monkeypatch.setattr(main_mod, "waha_create_session", fake_create)
    monkeypatch.setattr(main_mod, "ensure_waha_webhook", fake_hook)
    monkeypatch.setattr(main_mod, "waha_session_status", fake_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", fake_qr)

    with _client() as c:
        start = c.post("/api/gateways/waha/session/start", headers=H)
        assert start.status_code == 200, start.text
        s = start.json()
        assert s["ok"] is True
        assert s["status"]["status"] == "SCAN_QR_CODE"

        qr = c.get("/api/gateways/waha/qr", headers=H)
        assert qr.status_code == 200
        q = qr.json()
        assert q["ok"] is True
        assert q["qr"].startswith("data:image")

    async def bad_status(name=None):
        return {"ok": False, "reachable": False, "exists": False, "status": None, "detail": "WAHA unreachable: ConnectError"}
    async def bad_qr(name=None):
        return {"ok": False, "detail": "WAHA unreachable: ConnectError"}
    monkeypatch.setattr(main_mod, "waha_session_status", bad_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", bad_qr)
    with _client() as c:
        qr2 = c.get("/api/gateways/waha/qr", headers=H)
    assert qr2.status_code == 200
    body = qr2.json()
    assert body["ok"] is False
    assert "unreachable" in body["detail"].lower()


def test_waha_already_linked_returns_clean_state(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_provider", "waha")
    async def linked_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "WORKING", "detail": "Session 'default' is WORKING"}
    async def no_qr(name=None):
        return {"ok": False, "detail": "QR not available"}
    monkeypatch.setattr(main_mod, "waha_session_status", linked_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", no_qr)
    with _client() as c:
        r = c.get("/api/gateways/waha/qr", headers=H)
    assert r.status_code == 200
    data = r.json()
    assert data["state"] == "WORKING"
    assert data["qr"] is None


def test_gateway_routes_require_auth_for_non_loopback(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "gmail_smtp_user", "")
    monkeypatch.setattr(settings, "gmail_smtp_password", "")
    with TestClient(app, client=("203.0.113.9", 50000)) as c:
        r = c.get("/api/gateways/email/config")
        assert r.status_code == 401
        r2 = c.post("/api/gateways/waha/session/start")
        assert r2.status_code == 401
