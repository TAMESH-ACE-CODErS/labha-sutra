from __future__ import annotations
import os, sys, time
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_admin_access.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app
from app.config import settings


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
        assert ok_ms < 100, f"unexpectedly slow PIN check: {ok_ms:.1f}ms"
        assert c.get("/api/admin/session").json()["authenticated"] is True
