"""Gateway setup tests: WAHA QR proxy + Email/WAHA config.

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


def test_email_config_save_upserts_only_selected_env_keys(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("SECRET_KEY=keep-me\nADMIN_API_KEY=keep-api\n# comment\nGMAIL_SMTP_USER=old@gmail.com\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "email_provider", "gmail_smtp")
    monkeypatch.setattr(settings, "gmail_smtp_user", "")
    monkeypatch.setattr(settings, "gmail_smtp_password", "")

    with _client() as c:
        r = c.post("/api/gateways/email/config", headers=H, json={
            "method": "gmail_app_password",
            "gmail_user": "NEW@GMAIL.COM",
            "gmail_app_password": "abcd efgh ijkl mnop",
        })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["gmail_user"] == "new@gmail.com"
    assert data["configured"] is True
    assert "abcdefghijklmnop" not in r.text
    saved = env_path.read_text(encoding="utf-8")
    assert "SECRET_KEY=keep-me" in saved
    assert "ADMIN_API_KEY=keep-api" in saved
    assert "# comment" in saved
    assert "EMAIL_PROVIDER=gmail_smtp" in saved
    assert "GMAIL_SMTP_HOST=smtp.gmail.com" in saved
    assert "GMAIL_SMTP_PORT=587" in saved
    assert "GMAIL_SMTP_USER=new@gmail.com" in saved
    assert "GMAIL_SMTP_PASSWORD=abcdefghijklmnop" in saved
    assert saved.count("GMAIL_SMTP_USER=") == 1
    assert saved.count("GMAIL_SMTP_PASSWORD=") == 1
    assert settings.gmail_smtp_user == "new@gmail.com"
    assert settings.gmail_smtp_password == "abcdefghijklmnop"


def test_email_config_rejects_injection_and_invalid_inputs(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("SECRET_KEY=keep-me\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "gmail_smtp_user", "before@gmail.com")
    monkeypatch.setattr(settings, "gmail_smtp_password", "beforepass")

    with _client() as c:
        inj = c.post("/api/gateways/email/config", headers=H, json={
            "method": "gmail_app_password",
            "gmail_user": "ok@gmail.com\nOTHER_KEY=evil",
            "gmail_app_password": "abcdefghijklmnop",
        })
        assert inj.status_code == 400
        assert "OTHER_KEY" not in env_path.read_text(encoding="utf-8")

        bad_email = c.post("/api/gateways/email/config", headers=H, json={
            "method": "gmail_app_password",
            "gmail_user": "not-an-email",
            "gmail_app_password": "abcdefghijklmnop",
        })
        assert bad_email.status_code == 400

        bad_pwd = c.post("/api/gateways/email/config", headers=H, json={
            "method": "gmail_app_password",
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
        ok = c.post("/api/gateways/email/test", headers=H, json={"method": "gmail_app_password", "gmail_user": "x@gmail.com", "gmail_app_password": "abcdefghijklmnop"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["ok"] is True
    assert "abcdefghijklmnop" not in ok.text

    class AuthFailSMTP(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"bad auth")
    monkeypatch.setattr(smtplib, "SMTP", AuthFailSMTP)
    with _client() as c:
        bad = c.post("/api/gateways/email/test", headers=H, json={"method": "gmail_app_password", "gmail_user": "x@gmail.com", "gmail_app_password": "abcdefghijklmnop"})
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
        to = c.post("/api/gateways/email/test", headers=H, json={"method": "gmail_app_password", "gmail_user": "x@gmail.com", "gmail_app_password": "abcdefghijklmnop"})
    assert to.status_code == 200
    t = to.json()
    assert t["ok"] is False
    assert "connection failed" in (t["detail"].lower()) or "smtp" in t["detail"].lower()


def test_custom_smtp_and_resend_and_mock_modes(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("SECRET_KEY=keep-me\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_env_target_path", lambda: env_path)
    monkeypatch.setattr(settings, "email_provider", "mock")
    monkeypatch.setattr(settings, "gmail_smtp_user", "")
    monkeypatch.setattr(settings, "gmail_smtp_password", "")
    monkeypatch.setattr(settings, "resend_api_key", "")
    monkeypatch.setattr(settings, "resend_from_email", "")

    # Custom SMTP save does not require 16-char Gmail app password.
    with _client() as c:
        r = c.post("/api/gateways/email/config", headers=H, json={
            "method": "custom_smtp",
            "smtp_host": "smtp.zoho.com",
            "smtp_port": 587,
            "smtp_user": "ops@example.com",
            "smtp_password": "not-16-chars",
        })
    assert r.status_code == 200, r.text
    saved = env_path.read_text(encoding="utf-8")
    assert "EMAIL_PROVIDER=gmail_smtp" in saved
    assert "GMAIL_SMTP_HOST=smtp.zoho.com" in saved
    assert "GMAIL_SMTP_PORT=587" in saved
    assert "GMAIL_SMTP_USER=ops@example.com" in saved
    assert "GMAIL_SMTP_PASSWORD=not-16-chars" in saved
    assert "SECRET_KEY=keep-me" in saved
    assert "not-16-chars" not in r.text

    # Resend save stores only resend keys/provider; masks key.
    with _client() as c:
        r2 = c.post("/api/gateways/email/config", headers=H, json={
            "method": "resend",
            "resend_api_key": "re_test_1234567890",
            "resend_from_email": "hello@example.com",
        })
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["provider"] == "resend"
    assert body["resend_key_set"] is True
    assert "re_test_1234567890" not in r2.text
    saved2 = env_path.read_text(encoding="utf-8")
    assert "EMAIL_PROVIDER=resend" in saved2
    assert "RESEND_API_KEY=re_test_1234567890" in saved2
    assert "RESEND_FROM_EMAIL=hello@example.com" in saved2

    # Mock mode
    with _client() as c:
        r3 = c.post("/api/gateways/email/config", headers=H, json={"method": "mock"})
    assert r3.status_code == 200
    assert "EMAIL_PROVIDER=mock" in env_path.read_text(encoding="utf-8")
    assert r3.json()["provider"] == "mock"


def test_resend_test_no_send_validation(monkeypatch):
    monkeypatch.setattr(settings, "resend_api_key", "re_saved_1234567890")
    monkeypatch.setattr(settings, "resend_from_email", "hello@example.com")

    class FakeResp:
        status_code = 200
        text = "{}"
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            assert url == "https://api.resend.com/domains"
            assert headers["Authorization"] == "Bearer re_test_1234567890"
            return FakeResp()
        async def post(self, *a, **k): raise AssertionError("Resend test must not send email")

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    with _client() as c:
        r = c.post("/api/gateways/email/test", headers=H, json={"method": "resend", "resend_api_key": "re_test_1234567890", "resend_from_email": "hello@example.com"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert "re_test_1234567890" not in r.text


def test_waha_qr_auto_start_retry_and_states(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_provider", "waha")

    calls = {"create": 0, "status": 0, "qr": 0}
    async def fake_create(name=None, force_restart=False):
        calls["create"] += 1
        return {"ok": True, "detail": "started"}
    async def fake_hook(name=None, url=None):
        return {"ok": True}
    async def fake_status(name=None):
        calls["status"] += 1
        # first call: missing, after start: scan qr
        if calls["create"] == 0:
            return {"ok": True, "reachable": True, "exists": False, "status": None, "detail": "missing"}
        return {"ok": True, "reachable": True, "exists": True, "status": "SCAN_QR_CODE", "detail": "scan"}
    async def fake_qr(name=None):
        calls["qr"] += 1
        if calls["qr"] == 1:
            return {"ok": False, "detail": "WAHA QR HTTP 404: not found (start the session first)"}
        return {"ok": True, "qr": "data:image/png;base64,AAA=", "detail": "Scan"}
    async def no_sleep(_): return None

    monkeypatch.setattr(main_mod, "waha_create_session", fake_create)
    monkeypatch.setattr(main_mod, "ensure_waha_webhook", fake_hook)
    monkeypatch.setattr(main_mod, "waha_session_status", fake_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", fake_qr)
    monkeypatch.setattr("asyncio.sleep", no_sleep)

    with _client() as c:
        r = c.get("/api/gateways/waha/qr", headers=H)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["qr"].startswith("data:image")
    assert calls["create"] >= 1

    # already linked
    async def linked_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "WORKING", "detail": "working"}
    async def no_qr(name=None):
        return {"ok": False, "detail": "no qr"}
    monkeypatch.setattr(main_mod, "waha_session_status", linked_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", no_qr)
    with _client() as c:
        r2 = c.get("/api/gateways/waha/qr", headers=H)
    assert r2.status_code == 200
    assert r2.json()["state"] == "WORKING"

    # unreachable
    async def bad_status(name=None):
        return {"ok": False, "reachable": False, "exists": False, "status": None, "detail": "WAHA unreachable: ConnectError"}
    async def bad_qr(name=None):
        return {"ok": False, "detail": "WAHA unreachable: ConnectError"}
    monkeypatch.setattr(main_mod, "waha_session_status", bad_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", bad_qr)
    with _client() as c:
        r3 = c.get("/api/gateways/waha/qr", headers=H)
    assert r3.status_code == 200
    body = r3.json()
    assert body["ok"] is False
    assert "unreachable" in body["detail"].lower()


def test_allowlist_route_and_alias(monkeypatch):
    # /test/allowlist is the real route; /api/test/allowlist is alias for frontend.
    async def fake_approved(db):
        return [{"id":"t1","name":"Tamesh","phone":"+917020536632","email":""}]
    monkeypatch.setattr(main_mod, "_approved_test_contacts", fake_approved)
    with _client() as c:
        r = c.get("/test/allowlist", headers=H)
        r2 = c.get("/api/test/allowlist", headers=H)
    assert r.status_code == 200
    assert r2.status_code == 200
    assert r.json()["contacts"] == r2.json()["contacts"]

def test_allowlist_crud_and_multi_recipient_test_send(monkeypatch):
    monkeypatch.setattr(main_mod.settings, "test_contact_1_phone", "")
    monkeypatch.setattr(main_mod.settings, "test_contact_2_phone", "")
    with _client() as c:
        put = c.put('/test/allowlist', headers=H, json={'contacts': [
            {'name': 'A', 'phone': '+919820000001', 'email': 'a@test.local'},
            {'name': 'B', 'phone': '+919820000002', 'email': 'b@test.local'},
            {'name': 'C', 'phone': '+919820000003', 'email': ''},
        ]})
        assert put.status_code == 200, put.text
        contacts = put.json()['contacts']
        assert len(contacts) == 3
        ids = [c['id'] for c in contacts]
        # delete one
        d = c.delete(f'/api/test/allowlist/{ids[2]}', headers=H)
        assert d.status_code == 200
        assert len(d.json()['contacts']) == 2
        # multi-recipient dry-run send (no live send)
        r = c.post('/test/send', headers=H, json={
            'recipient_ids': ids[:2], 'channel': 'WHATSAPP',
            'message': 'Hi [Name] test', 'dry_run': True, 'confirm': False,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['count'] == 2
        assert body['dry_run_effective'] is True
        assert all(x['event_type'] == 'DRY_RUN' for x in body['results'])
        assert {x['to'] for x in body['results']} == {'+919820000001', '+919820000002'}


def test_test_send_live_blocked_during_quiet_hours(monkeypatch):
    monkeypatch.setattr(main_mod.settings, "test_contact_1_phone", "")
    monkeypatch.setattr(main_mod.settings, "test_contact_2_phone", "")
    monkeypatch.setattr(main_mod, "is_quiet_hours", lambda *a, **k: True)
    with _client() as c:
        put = c.put('/test/allowlist', headers=H, json={'contacts': [
            {'name': 'A', 'phone': '+919820000001', 'email': 'a@test.local'},
        ]})
        assert put.status_code == 200, put.text
        cid = put.json()['contacts'][0]['id']
        r = c.post('/test/send', headers=H, json={
            'recipient_ids': [cid], 'channel': 'WHATSAPP',
            'message': 'Hi [Name] test', 'dry_run': False, 'confirm': True,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        # single recipient returns the result object directly
        assert body['event_type'] == 'BLOCKED_QUIET_HOURS'
        assert body['status'] == 'blocked_quiet_hours'
        assert 'quiet hours' in body['error_reason'].lower()


def test_waha_get_qr_fallback_and_binary(monkeypatch):
    # Unit-level adapter test: tries versioned endpoints in order and converts PNG bytes.
    import asyncio, base64
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    calls = []
    class FakeResp:
        def __init__(self, status_code=200, content=b"", headers=None, json_data=None, text=""):
            self.status_code = status_code
            self.content = content
            self.headers = headers or {}
            self._json = json_data
            self.text = text or ("" if json_data is None else str(json_data))
        def json(self):
            if self._json is None:
                raise ValueError("no json")
            return self._json
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            calls.append(url)
            if url.endswith("/api/default/auth/qr"):
                return FakeResp(404, text='{"statusCode":404}')
            if url.endswith("/api/sessions/default/auth/qr"):
                return FakeResp(404, text='{"statusCode":404}')
            if url.startswith("http://waha.local/api/screenshot?session=default"):
                return FakeResp(200, content=b"\x89PNGfake", headers={"content-type": "image/png"})
            return FakeResp(404, text="not found")

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    out = asyncio.run(wa.waha_get_qr("default"))
    assert out["ok"] is True
    assert out["qr"].startswith("data:image/png;base64,")
    assert base64.b64decode(out["qr"].split(",",1)[1]) == b"\x89PNGfake"
    assert calls[0].endswith("/api/default/auth/qr")
    assert calls[1].endswith("/api/sessions/default/auth/qr")
    assert "/api/screenshot?session=default" in calls[2]


def test_waha_get_qr_all_404_returns_diagnostic(monkeypatch):
    import asyncio
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    class FakeResp:
        def __init__(self, status_code=404, text="not found", content=b"", headers=None, json_data=None):
            self.status_code = status_code; self.text = text; self.content = content
            self.headers = headers or {"content-type":"application/json"}; self._json = json_data
        def json(self):
            if self._json is None: raise ValueError("no json")
            return self._json
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            if url.endswith("/api/sessions"):
                return FakeResp(200, json_data=[{"name":"default","status":"SCAN_QR_CODE"}], headers={"content-type":"application/json"})
            return FakeResp(404, text='{"message":"Cannot GET","error":"Not Found","statusCode":404}')

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    out = asyncio.run(wa.waha_get_qr("default"))
    assert out["ok"] is False
    assert "Tried:" in out["detail"]
    assert "/api/default/auth/qr" in out["detail"]
    assert "Session status:" in out["detail"]
    assert "SCAN_QR_CODE" in out["detail"]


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
def test_waha_recover_failed_session_restart_then_recreate(monkeypatch):
    import asyncio
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    calls = []

    class FakeResp:
        def __init__(self, status_code=200, text="", json_data=None, content=b"", headers=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data
            self.content = content
            self.headers = headers or {}
        def json(self):
            if self._json is None:
                raise ValueError("no json")
            return self._json

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            calls.append(("GET", url))
            if url.endswith("/api/sessions"):
                return FakeResp(200, json_data=[{"name":"default","status":"FAILED"}])
            return FakeResp(404, text="not found")
        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url))
            if url.endswith("/api/sessions/default/restart"):
                return FakeResp(500, text="restart failed")
            if url.endswith("/api/sessions/default/logout"):
                return FakeResp(200, text="ok")
            if url == "http://waha.local/api/sessions":
                return FakeResp(201, json_data={"name":"default","status":"STARTING"})
            return FakeResp(404, text="not found")
        async def delete(self, url, headers=None):
            calls.append(("DELETE", url))
            return FakeResp(200, text="deleted")

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    async def _no_sleep(*a, **k): return None
    monkeypatch.setattr(wa.asyncio, "sleep", _no_sleep)

    out = asyncio.run(wa.waha_create_session("default", force_restart=True))
    assert out["ok"] is True
    assert out.get("recreated") is True
    assert ("POST", "http://waha.local/api/sessions/default/restart") in calls
    assert ("POST", "http://waha.local/api/sessions/default/logout") in calls
    assert ("DELETE", "http://waha.local/api/sessions/default") in calls
    assert ("POST", "http://waha.local/api/sessions") in calls


def test_waha_qr_returns_clean_failed_json(monkeypatch):
    async def fake_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "FAILED", "detail": "Session 'default' is FAILED"}
    async def fake_qr(name=None):
        return {"ok": False, "needs_restart": True, "session_status": "FAILED",
                "detail": "WhatsApp session 'default' is FAILED. Restart the session to get a new QR code."}
    monkeypatch.setattr(main_mod, "waha_session_status", fake_status)
    monkeypatch.setattr(main_mod, "waha_get_qr", fake_qr)
    with _client() as c:
        r = c.get("/api/gateways/waha/qr", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert body["state"] == "FAILED"
    assert body["needs_restart"] is True
    assert "Restart session" in body["detail"]
    assert "{" not in body["detail"]  # no raw JSON wall
def test_waha_start_accepts_no_body_empty_and_query_force_restart(monkeypatch):
    async def fake_create(name=None, force_restart=False):
        return {"ok": True, "status": "STARTING", "detail": "started", "force_restart": force_restart}
    async def fake_webhook():
        return {"ok": True}
    async def fake_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "STARTING"}
    monkeypatch.setattr(main_mod, "waha_create_session", fake_create)
    monkeypatch.setattr(main_mod, "ensure_waha_webhook", fake_webhook)
    monkeypatch.setattr(main_mod, "waha_session_status", fake_status)
    with _client() as c:
        r1 = c.post("/api/gateways/waha/session/start", headers=H)
        r2 = c.post("/api/gateways/waha/session/start", headers=H, json={})
        r3 = c.post("/api/gateways/waha/session/start?force_restart=true", headers=H)
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    assert r3.status_code == 200, r3.text
    assert r1.json().get("ok") is True
    assert r2.json().get("ok") is True
    assert r3.json().get("ok") is True

def test_waha_disconnect_working_session_calls_logout(monkeypatch):
    import asyncio
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    calls = []

    class FakeResp:
        def __init__(self, status_code=200, text="", json_data=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data
        def json(self):
            if self._json is None:
                raise ValueError("no json")
            return self._json

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            calls.append(("GET", url))
            if url.endswith("/api/sessions"):
                return FakeResp(200, json_data=[{"name":"default","status":"WORKING"}])
            return FakeResp(404, text="not found")
        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url))
            return FakeResp(200, text="ok")

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    out = asyncio.run(wa.waha_disconnect_session("default", revoke=True))
    assert out["ok"] is True
    assert out["action_taken"] == "logout"
    assert out["previous_status"] == "WORKING"
    assert ("POST", "http://waha.local/api/sessions/default/logout") in calls
    assert not any(m == "DELETE" for m, _ in calls)


def test_waha_disconnect_logout_fallback_to_stop(monkeypatch):
    import asyncio
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    calls = []
    class FakeResp:
        def __init__(self, status_code=200, text="", json_data=None):
            self.status_code = status_code; self.text = text; self._json = json_data
        def json(self):
            if self._json is None: raise ValueError("no json")
            return self._json
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            if url.endswith("/api/sessions"):
                return FakeResp(200, json_data=[{"name":"default","status":"SCAN_QR_CODE"}])
            return FakeResp(404)
        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url))
            if url.endswith("/logout"):
                return FakeResp(500, text="logout failed")
            if url.endswith("/stop"):
                return FakeResp(200, text="stopped")
            return FakeResp(404)
    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    out = asyncio.run(wa.waha_disconnect_session("default", revoke=True))
    assert out["ok"] is True
    assert out["action_taken"] == "stop"
    assert ("POST", "http://waha.local/api/sessions/default/logout") in calls
    assert ("POST", "http://waha.local/api/sessions/default/stop") in calls


def test_waha_disconnect_failed_session_wipes_via_delete(monkeypatch):
    import asyncio
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    calls = []
    class FakeResp:
        def __init__(self, status_code=200, text="", json_data=None):
            self.status_code = status_code; self.text = text; self._json = json_data
        def json(self):
            if self._json is None: raise ValueError("no json")
            return self._json
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            if url.endswith("/api/sessions"):
                return FakeResp(200, json_data=[{"name":"default","status":"FAILED"}])
            return FakeResp(404)
        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url))
            return FakeResp(200, text="ok")
        async def delete(self, url, headers=None):
            calls.append(("DELETE", url))
            return FakeResp(200, text="deleted")
    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    out = asyncio.run(wa.waha_disconnect_session("default", revoke=True))
    assert out["ok"] is True
    assert out["action_taken"] == "delete"
    assert out["previous_status"] == "FAILED"
    assert ("DELETE", "http://waha.local/api/sessions/default") in calls
    assert not any(u.endswith("/logout") for m,u in calls)


def test_waha_reset_and_qr_recreates_session(monkeypatch):
    import asyncio
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    calls = []
    class FakeResp:
        def __init__(self, status_code=200, text="", json_data=None):
            self.status_code = status_code; self.text = text; self._json = json_data
        def json(self):
            if self._json is None: raise ValueError("no json")
            return self._json
    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            calls.append(("GET", url))
            if url.endswith("/api/sessions"):
                created = any(m == "POST" and u == "http://waha.local/api/sessions" for m,u in calls)
                status = "SCAN_QR_CODE" if created else "FAILED"
                return FakeResp(200, json_data=[{"name":"default","status":status}])
            return FakeResp(404)
        async def post(self, url, json=None, headers=None):
            calls.append(("POST", url))
            if url.endswith("/logout"):
                return FakeResp(404, text="nope")
            if url.endswith("/stop"):
                return FakeResp(200, text="stopped")
            if url == "http://waha.local/api/sessions":
                return FakeResp(201, json_data={"name":"default","status":"STARTING"})
            return FakeResp(200, text="ok")
        async def delete(self, url, headers=None):
            calls.append(("DELETE", url))
            return FakeResp(200, text="deleted")
    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    async def _no_sleep(*a, **k): return None
    monkeypatch.setattr(wa.asyncio, "sleep", _no_sleep)

    out = asyncio.run(wa.waha_reset_and_qr("default"))
    assert out["ok"] is True
    assert out["session"] == "default"
    assert ("POST", "http://waha.local/api/sessions") in calls
    assert ("DELETE", "http://waha.local/api/sessions/default") in calls


def test_disconnect_route_body_tolerance_and_provider_gate(monkeypatch):
    async def fake_disconnect(session_name=None, revoke=True):
        return {"ok": True, "previous_status": "WORKING", "action_taken": "logout", "detail": "unlinked"}
    async def fake_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "STOPPED"}
    monkeypatch.setattr(main_mod, "waha_disconnect_session", fake_disconnect)
    monkeypatch.setattr(main_mod, "waha_session_status", fake_status)
    monkeypatch.setattr(settings, "whatsapp_provider", "waha")
    with _client() as c:
        r1 = c.post("/api/gateways/waha/session/disconnect", headers=H)
        r2 = c.post("/api/gateways/waha/session/disconnect", headers=H, json={})
        r3 = c.post("/api/gateways/waha/session/disconnect?revoke=false", headers=H, json={})
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    assert r3.status_code == 200, r3.text
    assert r1.json()["ok"] is True
    assert "object Object" not in r1.text

    monkeypatch.setattr(settings, "whatsapp_provider", "cloud_api")
    with _client() as c:
        r4 = c.post("/api/gateways/waha/session/disconnect", headers=H)
    assert r4.status_code == 400


def test_reset_route_returns_clean_json(monkeypatch):
    async def fake_reset(session_name=None):
        return {"ok": True, "session": "default", "previous_status": "FAILED", "action_taken": "delete", "state": "STARTING", "detail": "reset"}
    async def fake_status(name=None):
        return {"ok": True, "reachable": True, "exists": True, "status": "SCAN_QR_CODE"}
    monkeypatch.setattr(main_mod, "waha_reset_and_qr", fake_reset)
    monkeypatch.setattr(main_mod, "waha_session_status", fake_status)
    monkeypatch.setattr(settings, "whatsapp_provider", "waha")
    with _client() as c:
        r1 = c.post("/api/gateways/waha/session/reset", headers=H)
        r2 = c.post("/api/gateways/waha/session/reset", headers=H, json={})
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    body = r1.json()
    assert body["ok"] is True
    assert body["state"] == "SCAN_QR_CODE"
    assert "object Object" not in r1.text


def test_probe_waha_offline_vs_reachable(monkeypatch):
    import asyncio, httpx
    import app.adapters.whatsapp as wa

    monkeypatch.setattr(wa.settings, "waha_base_url", "http://waha.local")
    monkeypatch.setattr(wa.settings, "waha_session", "default")
    monkeypatch.setattr(wa.settings, "waha_api_key", "")

    class ConnectFailClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            raise httpx.ConnectError("boom", request=httpx.Request('GET', url))

    monkeypatch.setattr(httpx, "AsyncClient", ConnectFailClient)
    out = asyncio.run(wa.probe_whatsapp_gateway("default"))
    assert out["mode"] == "MOCK"
    assert out["state"] == "OFFLINE"
    assert out["reachable"] is False
    assert "Start Docker Desktop" in (out.get("warning") or "")

    class FakeResp:
        def __init__(self, status_code=200, json_data=None, text=""):
            self.status_code = status_code; self._json = json_data; self.text = text
        def json(self):
            if self._json is None: raise ValueError("no json")
            return self._json

    class ReachableClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, exc_type, exc, tb): return False
        async def get(self, url, headers=None):
            return FakeResp(200, json_data=[{"name":"default","status":"SCAN_QR_CODE"}])

    monkeypatch.setattr(httpx, "AsyncClient", ReachableClient)
    out2 = asyncio.run(wa.probe_whatsapp_gateway("default"))
    assert out2["mode"] == "MOCK"
    assert out2["state"] == "REACHABLE"
    assert out2["reachable"] is True
