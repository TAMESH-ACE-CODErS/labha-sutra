"""Tests for the reusable template library and country-code phone validation."""
import os, sys
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_template_lib.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app

def _poll_job(c, data):
    job_id = data.get('job_id')
    if not job_id:
        return data
    import time as _t
    for _ in range(200):
        job = c.get(f"/send/jobs/{job_id}").json()
        if job.get('status') in ('done','failed','error'):
            return job.get('result') or job
        _t.sleep(0.05)
    return data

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
            'channel': 'WHATSAPP_CHANNEL', 'body_template': 'Draft [Name]',
        }, headers=H).json()
        assert tpl2['channels_json'] == ['WHATSAPP_CHANNEL']
        assert tpl2['channel'] == 'WHATSAPP_CHANNEL'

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


def test_waha_live_send_unreachable_logs_gateway_unreachable(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "waha_base_url", "http://127.0.0.1:59999")
    import app.services.dispatcher as disp
    async def _no_interval(db, channel):
        return {'channel': channel, 'min_delay_sec': 0, 'max_delay_sec': 0, 'source': 'test', 'warnings': [], 'defaults': {'min_delay_sec': 0, 'max_delay_sec': 0}}
    monkeypatch.setattr(disp, 'get_send_interval', _no_interval)
    monkeypatch.setattr(settings, "whatsapp_min_delay_sec", 0)
    monkeypatch.setattr(settings, "whatsapp_max_delay_sec", 0)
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
        d = _poll_job(c, r.json())
        assert d['sent'] == 0
        # with WAHA_BASE_URL set but unreachable, expect GATEWAY_UNREACHABLE in error_reason
        det = d.get('details', [])
        assert any('GATEWAY_UNREACHABLE' in str(x) for x in det), d
        tr = c.get(f"/campaigns/{camp['id']}/tracking").json()
        for row in tr['rows']:
            if row['event_type'] in ('FAILED', 'MOCK_SENT'):
                assert 'GATEWAY_UNREACHABLE' in (row['error_reason'] or '') or 'No real WhatsApp gateway' in (row['error_reason'] or ''), row


def test_template_crud_rename_edit_soft_and_permanent_delete():
    token = os.urandom(4).hex()
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={
            'name': f'CrudTenant {token}', 'email_from_name': 'Acme Co',
            'reply_to_email': 'hello@acme.test', 'waha_session': f'tenant-{token}',
        }, headers=H).json()
        assert tenant['email_from_name'] == 'Acme Co'
        assert tenant['reply_to_email'] == 'hello@acme.test'
        assert tenant['waha_session'] == f'tenant-{token}'

        camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'CrudCamp {token}'}, headers=H).json()
        att = {"kind": "image", "url": "https://example.com/pic.png", "filename": "pic.png",
               "mime": "image/png", "size": 123, "caption": "hi"}
        tpl = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': f'CrudTpl {token}', 'channels': ['WHATSAPP'],
            'body_template': 'Hi [Name]', 'attachments': [att],
            'niche': 'Dental', 'weight_pct': 50, 'sequence_step': 2, 'is_active': True,
        }, headers=H).json()
        assert tpl['attachments_json'][0]['filename'] == 'pic.png'
        assert tpl['media_url'] == att['url']
        assert tpl['niche'] == 'dental' and tpl['weight_pct'] == 50 and tpl['sequence_step'] == 2

        # rename + edit (PATCH)
        new_name = f'Renamed {token}'
        r = c.patch(f"/templates/{tpl['id']}", json={
            'name': new_name, 'body_template': 'Hello [Name] v2', 'channels': ['EMAIL', 'WHATSAPP'],
        }, headers=H)
        assert r.status_code == 200, r.text
        patched = r.json()
        assert patched['name'] == new_name and patched['channel'] == 'EMAIL'
        assert patched['channels_json'] == ['EMAIL', 'WHATSAPP']
        assert patched['attachments_json'][0]['url'] == att['url']  # preserved

        # empty rename rejected
        r = c.patch(f"/templates/{tpl['id']}", json={'name': '  '}, headers=H)
        assert r.status_code == 400

        # permanent delete while still active -> 409 (Trash first)
        r = c.request('DELETE', f"/templates/{tpl['id']}?permanent=true", headers=H)
        assert r.status_code == 409, r.text

        # soft delete (Trash): gone from active list, present with include_deleted
        r = c.request('DELETE', f"/templates/{tpl['id']}", headers=H)
        assert r.status_code == 200 and r.json()['deleted'] == 'soft'
        active_ids = [t['id'] for t in c.get('/templates', params={'campaign_id': camp['id']}).json()]
        assert tpl['id'] not in active_ids
        trashed = [t for t in c.get('/templates', params={'include_deleted': 'true'}).json() if t['id'] == tpl['id']]
        assert trashed and trashed[0]['deleted_at']

        # restore brings it back
        r = c.post(f"/templates/{tpl['id']}/restore", headers=H)
        assert r.status_code == 200 and r.json()['template']['deleted_at'] is None
        assert tpl['id'] in [t['id'] for t in c.get('/templates', params={'campaign_id': camp['id']}).json()]

        # trash again, then permanent delete works; afterwards it's gone entirely
        c.request('DELETE', f"/templates/{tpl['id']}", headers=H)
        r = c.request('DELETE', f"/templates/{tpl['id']}?permanent=true", headers=H)
        assert r.status_code == 200 and r.json()['deleted'] == 'permanent', r.text
        assert tpl['id'] not in [t['id'] for t in c.get('/templates', params={'include_deleted': 'true'}).json()]
        assert c.request('DELETE', f"/templates/{tpl['id']}", headers=H).status_code == 404


def test_template_attachment_upload_and_validation():
    from pathlib import Path as _Path
    from app.adapters.whatsapp import _attachment_data_uri
    with TestClient(app) as c:
        r = c.post('/templates/attachments',
                   files={'file': ('brochure.pdf', b'%PDF-fake-content', 'application/pdf')}, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['url'].startswith('/uploads/')
        assert d['mime'] == 'application/pdf' and d['kind'] == 'document'
        assert d['size'] == len(b'%PDF-fake-content')
        assert _attachment_data_uri({'url': d['url'], 'mime': d['mime'], 'filename': 'brochure.pdf'}).startswith('data:application/pdf;base64,')
        stored = _Path(__file__).resolve().parents[1] / 'uploads' / _Path(d['url']).name
        assert stored.is_file()
        stored.unlink(missing_ok=True)

        r = c.post('/templates/attachments',
                   files={'file': ('evil.exe', b'MZ', 'application/octet-stream')}, headers=H)
        assert r.status_code == 400 and 'Unsupported file type' in r.json()['detail']


def test_sms_channel_removed_rejected():
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={'name': 'NoSmsTest'}, headers=H).json()
        camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': 'NoSmsCamp'}, headers=H).json()
        r = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': 'SmsTpl', 'channel': 'SMS',
            'body_template': 'Hi [Name]', 'fallback_map': {'Name': 'there'},
        }, headers=H)
        assert r.status_code == 400 and 'Unsupported channel' in r.json()['detail'], r.text
        h = c.get('/health').json()
        assert 'sms_mode' not in h and 'sms' not in (h.get('gateways') or {})


def test_whatsapp_session_status_endpoint():
    with TestClient(app) as c:
        r = c.get('/whatsapp/session/status')
        assert r.status_code == 200, r.text
        d = r.json()
        assert 'session' in d and 'deployment_mode' in d and 'detail' in d


def test_template_filters_channels_fields_and_flags():
    token = os.urandom(4).hex()
    with TestClient(app) as c:
        tenant = c.post('/tenants', json={'name': f'FilterTenant {token}'}, headers=H).json()
        camp1 = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'FilterCamp1 {token}'}, headers=H).json()
        camp2 = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'FilterCamp2 {token}'}, headers=H).json()

        a = c.post('/templates', json={
            'campaign_id': camp1['id'], 'name': f'FilterWA {token}', 'channels': ['WHATSAPP'],
            'subject': 'SubjectAlpha', 'body_template': 'alpha body [Name]',
            'attachments': [{'kind': 'document', 'url': 'https://e.test/brochure.pdf',
                             'filename': 'brochure.pdf', 'mime': 'application/pdf', 'size': 10, 'caption': ''}],
            'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        b = c.post('/templates', json={
            'campaign_id': camp1['id'], 'name': f'FilterEmail {token}', 'channels': ['EMAIL'],
            'body_template': 'beta body [Name]', 'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        cc = c.post('/templates', json={
            'campaign_id': camp1['id'], 'name': f'FilterBoth {token}', 'channels': ['WHATSAPP', 'EMAIL'],
            'body_template': 'gamma body [Name]', 'is_global': True, 'subject': 'GammaSubject',
            'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        d = c.post('/templates', json={
            'campaign_id': camp2['id'], 'name': f'FilterDraft {token}', 'channels': ['WHATSAPP_CHANNEL'],
            'body_template': 'delta body [Name]', 'fallback_map': {'Name': 'there'},
        }, headers=H).json()

        def ids(params):
            return {t['id'] for t in c.get('/templates', params=params).json()}

        base = ids({})
        assert {a['id'], b['id'], cc['id'], d['id']} <= base

        wa = ids({'channels': 'WHATSAPP'})
        assert a['id'] in wa and cc['id'] in wa and b['id'] not in wa and d['id'] not in wa

        either = ids({'channels': 'WHATSAPP,EMAIL'})
        assert {a['id'], b['id'], cc['id']} <= either and d['id'] not in either

        both = ids({'channels': 'WHATSAPP,EMAIL', 'match_all': 'true'})
        assert cc['id'] in both and a['id'] not in both and b['id'] not in both

        glob = ids({'global_only': 'true'})
        assert cc['id'] in glob and a['id'] not in glob

        camp_only = ids({'campaign_only': 'true', 'campaign_id': camp1['id']})
        assert {a['id'], b['id']} <= camp_only and d['id'] not in camp_only
        assert a['id'] not in ids({'campaign_only': 'true'})  # no campaign context -> empty

        assert a['id'] in ids({'has_attachments': 'true'}) and b['id'] not in ids({'has_attachments': 'true'})
        assert a['id'] in ids({'has_subject': 'true'}) and b['id'] not in ids({'has_subject': 'true'})
        assert cc['id'] in ids({'has_subject': 'true'}) and b['id'] not in ids({'has_subject': 'true'})

        assert a['id'] in ids({'field': 'body', 'search': 'alpha'})
        assert a['id'] not in ids({'field': 'name', 'search': 'alpha'})
        assert a['id'] in ids({'field': 'subject', 'search': 'SubjectAlpha'})
        assert a['id'] in ids({'field': 'attachment', 'search': 'brochure'})
