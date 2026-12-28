"""Campaign CRUD, international phone validation, and fault-tolerant batch send tests.

No live sends and no real .env/DB access: uses the shared pytest SQLite test DB
and in-process settings patches only.
"""
import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_campaign_crud.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.parser import normalize_phone, phone_validation_reason, validate_country_phone

H = {"X-API-Key": "labha-admin-dev-key"}


def _phone(n: int) -> str:
    return f"98220{10000 + n % 80000}"


def _base(c, token: str):
    tenant = c.post("/tenants", json={"name": f"CrudTenant {token}", "plan_mode": "PAYG"}, headers=H)
    assert tenant.status_code == 200, tenant.text
    return tenant.json()


def test_campaign_crud_lifecycle():
    token = os.urandom(3).hex()
    with TestClient(app) as c:
        tenant = _base(c, token)
        # CREATE
        r = c.post("/campaigns", json={
            "tenant_id": tenant["id"],
            "name": f"Outreach {token}",
            "campaign_type": "OUTREACH",
            "description": "First campaign",
            "default_country_code": "+91",
            "channel": "WHATSAPP",
            "status": "DRAFT",
        }, headers=H)
        assert r.status_code == 200, r.text
        camp = r.json()
        assert camp["campaign_type"] == "OUTREACH"
        assert camp["status"] == "DRAFT"
        assert camp["default_country_code"] == "+91"

        # LIST includes stats
        lst = c.get("/campaigns", params={"tenant_id": tenant["id"]}, headers=H)
        assert lst.status_code == 200
        row = [x for x in lst.json() if x["id"] == camp["id"]][0]
        assert row["stats"]["leads"] == 0
        assert row["campaign_type"] == "OUTREACH"

        # GET detail
        got = c.get(f"/campaigns/{camp['id']}", headers=H)
        assert got.status_code == 200
        assert got.json()["name"] == f"Outreach {token}"
        assert got.json()["stats"]["leads"] == 0

        # PATCH type/status/default_country_code
        p = c.patch(f"/campaigns/{camp['id']}", json={
            "campaign_type": "SUPPORT",
            "status": "ACTIVE",
            "default_country_code": "+1",
            "description": "Updated",
        }, headers=H)
        assert p.status_code == 200, p.text
        upd = p.json()
        assert upd["campaign_type"] == "SUPPORT"
        assert upd["status"] == "ACTIVE"
        assert upd["default_country_code"] == "+1"

        # DELETE (safe delete)
        d = c.delete(f"/campaigns/{camp['id']}", headers=H)
        assert d.status_code == 200, d.text
        assert d.json()["ok"] is True
        missing = c.get(f"/campaigns/{camp['id']}", headers=H)
        assert missing.status_code == 404


def test_international_phone_validation_defaults():
    # +91 default for bare 10-digit Indian number
    assert normalize_phone("7020536632") == "+917020536632"
    assert normalize_phone("07020536632", default_country_code="+91") == "+917020536632"
    # explicit international E.164
    assert normalize_phone("+14155551234") == "+14155551234"
    assert normalize_phone("+447911123456") == "+447911123456"
    # local number with non-India default country code
    assert normalize_phone("4155551234", default_country_code="+1") == "+14155551234"
    assert normalize_phone("07911123456", default_country_code="+44") == "+447911123456"
    # invalid cases
    assert normalize_phone("12345") is None
    assert normalize_phone("+91 1234567890") is None  # bad Indian mobile start
    assert normalize_phone("abcd") is None
    assert phone_validation_reason("12345")
    assert validate_country_phone("+91", "7020536632")[0] is True
    assert validate_country_phone("+44", "7911123456")[0] is True
    assert validate_country_phone("+1", "4155551234")[0] is True


def test_batch_send_skips_invalid_number_and_continues(monkeypatch):
    monkeypatch.setattr(settings, "dry_run_default", False)
    token = os.urandom(3).hex()
    with TestClient(app) as c:
        tenant = _base(c, token)
        camp = c.post("/campaigns", json={"tenant_id": tenant["id"], "name": f"Batch {token}", "channel": "WHATSAPP", "status": "ACTIVE"}, headers=H).json()
        tpl = c.post("/templates", json={"campaign_id": camp["id"], "name": "T", "channel": "WHATSAPP", "body_template": "Hi [Name]"}, headers=H).json()

        good_phone = _phone(int(token, 16))
        # one valid, one invalid
        c.post(f"/campaigns/{camp['id']}/leads/import", files={"file": ("leads.csv", f"Name,Phone\nGood,{good_phone}\nBad,12345\n".encode(), "text/csv")}, headers=H)
        leads = c.get(f"/campaigns/{camp['id']}/leads", headers=H).json()
        # invalid row should be skipped during import (fault-tolerant) while valid remains
        assert any(l.get("normalized_phone") == "+91" + good_phone for l in leads)
        assert not any(str(l.get("raw_phone") or "").strip() == "12345" and l.get("normalized_phone") == "+9112345" for l in leads)

        # dry-run send on the campaign should complete cleanly for valid lead
        r = c.post(f"/campaigns/{camp['id']}/send", json={"template_id": tpl["id"], "dry_run": True, "confirm": False, "force": True}, headers=H)
        assert r.status_code == 200, r.text
        data = r.json()
        # summary present and no crash
        assert "summary_text" in data
        assert data["dry_run"] >= 1
        assert data["failed"] == 0
