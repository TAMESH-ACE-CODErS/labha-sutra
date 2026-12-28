"""Zero-silent-failure regression tests: strict +91 validation, explicit events, gateway mode."""
import os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_zero_silent_failure.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app
from app.services.parser import normalize_phone, phone_validation_reason, render_template

H = {'X-API-Key': 'labha-admin-dev-key'}


def test_strict_indian_phone_validation():
    assert normalize_phone("+91 70205 36632") == "+917020536632"
    assert normalize_phone("917020536632") == "+917020536632"
    assert normalize_phone("07020536632") == "+917020536632"
    assert normalize_phone("7020536632") == "+917020536632"
    assert normalize_phone("+91-70205-36632") == "+917020536632"
    assert normalize_phone("+919370746512") == "+919370746512"
    assert normalize_phone("12345") is None
    assert normalize_phone("+91 1234567890") is None  # starts with 1, invalid
    assert normalize_phone("09876543210") == "+919876543210"
    # Non-India international numbers are accepted only with an explicit + country code
    assert normalize_phone("+1 415 555 2671") == "+14155552671"
    assert normalize_phone("4155552671") is None  # no country code -> strict India rules
    assert "INVALID_PHONE" in phone_validation_reason("12345")


def test_country_phone_validation():
    from app.services.parser import validate_country_phone, country_info
    assert country_info("+91")["name"] == "India"
    assert country_info("91")["name"] == "India"
    assert country_info("US") is None
    assert validate_country_phone("+91", "7020536632") == (True, None)
    ok, reason = validate_country_phone("+91", "12345")
    assert ok is False and "10 digits" in reason
    ok, reason = validate_country_phone("+91", "1234567890")
    assert ok is False and "6-9" in reason
    assert validate_country_phone("+1", "4155552671") == (True, None)
    assert validate_country_phone("+971", "501234567")[0] is True
    # Unknown country codes are accepted generically (all-countries support) as long as E.164 length is valid.
    assert validate_country_phone("+999", "123456789")[0] is True
    assert validate_country_phone("+999", "12")[0] is False  # too short for E.164


def test_ax_column_placeholder():
    row = {"Name": "Tamesh", "Phone": "+917020536632", "Objective": "Cold demo pitch"}
    assert render_template("Hi [A], about [C]", row) == "Hi Tamesh, about Cold demo pitch"
    assert render_template("Hi [A1]", row) == "Hi Tamesh"
    assert render_template("Hi [AX]", row) == "Hi Tamesh"
    assert render_template("[AX] / [A] / [A1]", row) == "Tamesh / Tamesh / Tamesh"


def test_health_gateway_mode_and_favicon():
    with TestClient(app) as client:
        r = client.get('/health')
        assert r.status_code == 200
        d = r.json()
        assert d['whatsapp_mode'] in {'LIVE', 'MOCK'}
        assert d['email_mode'] in {'SMTP READY', 'MOCK'}
        assert 'gateways' in d and 'warning' in d['gateways']['whatsapp']
        if d['whatsapp_mode'] == 'MOCK':
            assert "No real WhatsApp gateway connected" in d['gateways']['whatsapp']['warning']
        fav = client.get('/favicon.ico')
        assert fav.status_code == 200
        assert 'image/svg+xml' in fav.headers['content-type']
        assert '<svg' in fav.text and 'radialGradient' in fav.text


def test_single_lead_validation_and_event_logging():
    with TestClient(app) as client:
        tenant = client.post('/tenants', json={'name': 'ZSF Tenant'}, headers=H).json()
        camp = client.post('/campaigns', json={'tenant_id': tenant['id'], 'name': 'ZSF Campaign'}, headers=H).json()
        tpl = client.post('/templates', json={
            'campaign_id': camp['id'], 'name': 'ZSF Intro', 'channel': 'WHATSAPP',
            'body_template': 'Hi [Name], note about [Objective]. [A] [C]',
            'fallback_map': {'Name': 'there', 'Objective': 'follow-up'},
        }, headers=H).json()

        good = client.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'Tamesh Bhave', 'phone': '+91 7020536632', 'email': 'tamesh@example.com',
            'objective': 'Cold demo pitch',
        }, headers=H)
        assert good.status_code == 200, good.text
        g = good.json()
        assert g['validation_status'] == 'VALID_MOBILE'
        assert g['normalized_phone'] == '+917020536632'
        assert g['event']['event_type'] == 'IMPORTED'

        bad = client.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'Bad Number', 'phone': '12345', 'objective': 'Test invalid',
        }, headers=H)
        assert bad.status_code == 200, bad.text
        b = bad.json()
        assert b['validation_status'] == 'INVALID_PHONE'
        assert b['ok'] is False
        assert 'INVALID_PHONE' in b['error_reason']
        assert b['event']['event_type'] == 'INVALID_PHONE'
        assert 'INVALID_PHONE' in (b['event']['error_reason'] or '')

        # Pre-flight summary has all 4 buckets
        pf = client.get(f"/campaigns/{camp['id']}/preflight").json()
        assert pf['counts'] == {'valid_mobile': 1, 'invalid_format': 1, 'duplicate': 0, 'suppressed': 0}

        # Dry-run never marks any lead SENT; invalid phone gets explicit INVALID_PHONE event
        send = client.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': True, 'confirm': False,
        }, headers=H).json()
        assert send['dry_run_effective'] is True
        assert send['sent'] == 0
        assert send['invalid_phone_count'] == 1
        assert send['dry_run'] == 1
        assert send['gateway_mode'] in {'LIVE', 'MOCK'}

        track = client.get(f"/campaigns/{camp['id']}/tracking").json()
        by_phone = {r['phone']: r for r in track['rows']}
        assert by_phone['+917020536632']['event_type'] == 'DRY_RUN'
        assert by_phone['+917020536632']['row_color'] == '#fff2cc'
        assert by_phone['12345']['event_type'] == 'INVALID_PHONE'
        assert by_phone['12345']['row_color'] == '#f4cccc'
        assert 'INVALID_PHONE' in (by_phone['12345']['error_reason'] or '')

        report = client.get(f"/campaigns/{camp['id']}/leakage-report").json()
        ll = report['lead_leakage']
        assert ll['invalid_phone_count'] == 1
        assert ll['unreached_failed_send_leaks'] >= 1
        assert 'failed_count' in ll and 'not_on_whatsapp_count' in ll
