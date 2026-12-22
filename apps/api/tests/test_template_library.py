"""Tests for the reusable template library and country-code phone validation."""
import os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_template_lib.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app

H = {'X-API-Key': 'labha-admin-dev-key'}


def test_template_library_global_multi_channel_search_and_use():
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={'name': 'TplTest Tenant'}, headers=H).json()
        camp1 = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': 'TplCamp1'}, headers=H).json()
        camp2 = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': 'TplCamp2'}, headers=H).json()

        # create global template with multiple channels
        tpl = c.post('/templates', json={
            'campaign_id': camp1['id'], 'name': 'Global Follow-up',
            'channels': ['WHATSAPP', 'EMAIL'], 'is_global': True,
            'body_template': 'Hi [Name], follow up. [A] [C]',
            'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        assert tpl['is_global'] is True
        assert sorted(tpl['channels_json']) == ['EMAIL', 'WHATSAPP']

        # search finds it
        r = c.get('/templates?search=Global Follow-up')
        data = r.json()
        assert any(t['name'] == 'Global Follow-up' for t in data)

        # use in camp2
        r = c.post(f"/templates/{tpl['id']}/use", json={'campaign_id': camp2['id']}, headers=H)
        assert r.status_code == 200, r.text
        used = r.json()
        assert used['ok'] is True and used['already_in_campaign'] is False
        all_tpls = c.get('/templates').json()
        camp2_tpls = [t for t in all_tpls if t['campaign_id'] == camp2['id']]
        assert any(t['name'] == 'Global Follow-up' for t in camp2_tpls)

        # single channel template
        tpl2 = c.post('/templates', json={
            'campaign_id': camp1['id'], 'name': 'Single Channel',
            'channel': 'SMS', 'body_template': 'SMS [Name]',
        }, headers=H).json()
        assert tpl2['channels_json'] == ['SMS']
        assert tpl2['channel'] == 'SMS'

        # first channel becomes the legacy channel column
        tpl3 = c.post('/templates', json={
            'campaign_id': camp1['id'], 'name': 'Email Only',
            'channels': ['EMAIL'], 'body_template': 'Mail [Name]',
        }, headers=H).json()
        assert tpl3['channel'] == 'EMAIL'
        assert tpl3['channels_json'] == ['EMAIL']

        # search matches channel and global flag too
        assert any(t['name'] == 'Email Only' for t in c.get('/templates?search=email').json())
        assert any(t['name'] == 'Global Follow-up' for t in c.get('/templates?search=global').json())

        # idempotency: using again returns already_in_campaign
        r = c.post(f"/templates/{tpl['id']}/use", json={'campaign_id': camp2['id']}, headers=H)
        assert r.json()['already_in_campaign'] is True


def test_single_lead_country_code_and_digits_only():
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={'name': 'CountryTest'}, headers=H).json()
        camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': 'CountryCamp'}, headers=H).json()

        # valid: country_code +91, phone digits 7020536632
        r = c.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'T', 'phone': '7020536632', 'country_code': '+91',
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['ok'] is True
        assert d['normalized_phone'] == '+917020536632'
        assert d['country_code'] == '+91'
        assert d['validation_status'] == 'VALID_MOBILE'

        # invalid: phone 12345
        r2 = c.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'Bad', 'phone': '12345', 'country_code': '+91',
        }, headers=H)
        d2 = r2.json()
        assert d2['ok'] is False
        assert d2['validation_status'] == 'INVALID_PHONE'
        assert d2['event']['event_type'] == 'INVALID_PHONE'

        # backward compatible: full international phone
        r3 = c.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'Legacy', 'phone': '+91 7020536632',
        }, headers=H)
        d3 = r3.json()
        assert d3['ok'] is True
        assert d3['normalized_phone'] == '+917020536632'

        # country_code persists on the Lead
        leads = c.get(f"/campaigns/{camp['id']}/leads").json()
        assert any(l.get('country_code') == '+91' for l in leads), leads

        # non-India country: valid international number
        r4 = c.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': 'US Lead', 'phone': '4155552671', 'country_code': '+1',
        }, headers=H)
        d4 = r4.json()
        assert d4['ok'] is True
        assert d4['normalized_phone'] == '+14155552671'
        assert d4['country_code'] == '+1'


def test_waha_live_send_unreachable_logs_gateway_unreachable():
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={'name': 'GwdTest'}, headers=H).json()
        camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': 'GwdCamp'}, headers=H).json()
        tpl = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': 'T', 'channel': 'WHATSAPP',
            'body_template': 'Hi [Name]', 'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        c.post(f"/campaigns/{camp['id']}/leads/single", json={'name': 'T', 'phone': '7020536632', 'country_code': '+91'}, headers=H)
        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': False, 'confirm': True, 'force': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['sent'] == 0
        # with WAHA_BASE_URL set but unreachable, expect GATEWAY_UNREACHABLE in error_reason
        det = d.get('details', [])
        assert any('GATEWAY_UNREACHABLE' in str(x) for x in det), d
        tr = c.get(f"/campaigns/{camp['id']}/tracking").json()
        for row in tr['rows']:
            if row['event_type'] in ('FAILED', 'MOCK_SENT'):
                assert 'GATEWAY_UNREACHABLE' in (row['error_reason'] or '') or 'No real WhatsApp gateway' in (row['error_reason'] or ''), row
