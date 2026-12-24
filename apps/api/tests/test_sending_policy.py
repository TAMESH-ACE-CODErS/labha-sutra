"""Safe-sending policy tests: lint, daily caps, warm-up, pacing, opt-outs.

No live sends: email sender is faked, delays are monkeypatched, and the real
.env is never touched (settings are patched in-process only).
"""
import os, sys, time
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_sending_policy.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.services.spam_lint import lint_template
import app.services.dispatcher as disp

H = {'X-API-Key': 'labha-admin-dev-key'}


def _fake_sender(calls):
    async def fake(payload):
        calls.append(payload)
        return {"ok": True, "provider": "fake_smtp", "event_type": "SENT"}
    return fake


def _scenario(c, token, n=4, opt_out_last=False):
    tenant = c.post('/tenants', json={'name': f'PolicyTenant {token}'}, headers=H).json()
    camp = c.post('/campaigns', json={'tenant_id': tenant['id'], 'name': f'PolicyCamp {token}'}, headers=H).json()
    tpl = c.post('/templates', json={
        'campaign_id': camp['id'], 'name': f'PolicyTpl {token}', 'channel': 'EMAIL',
        'subject': f'A quick follow-up {token}',
        'body_template': 'Hi [Name], {Hi|Hello}, a short follow-up with details.',
        'fallback_map': {'Name': 'there'}, 'opt_out_footer': True,
    }, headers=H).json()
    emails = [f'lead{i}-{token}@test.local' for i in range(n)]
    for i, em in enumerate(emails):
        r = c.post(f"/campaigns/{camp['id']}/leads/single", json={
            'name': f'Lead{i}', 'phone': f'98220{i+10000}', 'country_code': '+91', 'email': em,
        }, headers=H)
        assert r.json()['ok'], r.text
    if opt_out_last:
        r = c.post('/suppression', json={'email': emails[-1], 'reason': 'opt_out'}, headers=H)
        assert r.status_code == 200, r.text
    return tenant, camp, tpl, emails


def test_spam_lint_rules():
    clean = lint_template(
        subject="A quick follow-up for [Name]",
        body="Hi [Name], {Hi|Hello} — here are the details. Reply STOP if you prefer no further follow-ups.",
        opt_out_enabled=True)
    assert clean['risk'] == 'low' and clean['warnings'] == [], clean

    caps = lint_template(subject="FREE OFFER INSIDE", body="Hi [Name], see https://x.test/a")
    codes = {w['code'] for w in caps['warnings']}
    assert 'ALL_CAPS_SUBJECT' in codes and 'TRIGGER_WORDS' in codes, caps
    assert caps['risk'] == 'high'

    links = lint_template(subject="Hello [Name]",
                          body="Hi [Name], see https://a.test/1 and https://b.test/2 and www.c.test/3")
    assert any(w['code'] == 'TOO_MANY_LINKS' for w in links['warnings']), links

    no_opt = lint_template(subject="Hello", body="Hi [Name], follow up soon.", opt_out_enabled=False)
    assert any(w['code'] == 'MISSING_OPT_OUT' for w in no_opt['warnings']), no_opt

    static = lint_template(subject="Hello", body="Same message for everyone, no placeholders here.")
    assert any(w['code'] == 'STATIC_COPY' for w in static['warnings']), static

    trig = lint_template(subject="Results", body="Get 100% guaranteed results, [Name].")
    assert '100%' in trig['metrics']['trigger_words'] and 'guaranteed' in trig['metrics']['trigger_words'], trig


def test_email_daily_cap_blocks_and_override_and_opt_out(monkeypatch):
    token = os.urandom(4).hex()
    sender = f'policy-{token}@example.com'
    monkeypatch.setattr(settings, 'gmail_smtp_user', sender)
    monkeypatch.setattr(settings, 'email_daily_cap', 2)
    monkeypatch.setattr(settings, 'email_daily_warn', 1)
    monkeypatch.setattr(settings, 'email_min_delay_sec', 0)
    monkeypatch.setattr(settings, 'email_max_delay_sec', 0)
    monkeypatch.setattr(settings, 'email_warmup_mode', False)
    calls = []
    monkeypatch.setitem(disp.CHANNEL_SENDERS, 'EMAIL', _fake_sender(calls))
    async def _no_sleep(_): return None
    monkeypatch.setattr(disp.asyncio, 'sleep', _no_sleep)
    async def _no_interval(db, channel):
        return {'channel': channel, 'min_delay_sec': 0, 'max_delay_sec': 0, 'source': 'test', 'warnings': [], 'defaults': {'min_delay_sec': 0, 'max_delay_sec': 0}}
    monkeypatch.setattr(disp, 'get_send_interval', _no_interval)

    with TestClient(app) as c:
        tenant, camp, tpl, emails = _scenario(c, token, n=4, opt_out_last=True)
        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': False, 'confirm': True, 'force': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        if d.get('job_id'):
            for _ in range(100):
                job = c.get(f"/send/jobs/{d['job_id']}").json()
                if job.get('status') in ('done', 'failed', 'error'):
                    d = job.get('result') or d
                    break
                time.sleep(0.05)
        assert d['sent'] == 2, d
        assert d['blocked_daily_cap'] == 1, d
        assert d['skipped_opt_out'] == 1, d
        assert [p['to_email'] for p in calls] == emails[:2]
        # opt-out footer appended at render time
        assert 'Reply STOP' in calls[0]['body']

        tr = c.get(f"/campaigns/{camp['id']}/tracking").json()
        assert any(row['event_type'] == 'SKIPPED_OPT_OUT' for row in tr['rows']), tr

        pol = c.get('/sending/policy', params={'tenant_id': tenant['id']}).json()
        assert pol['email']['sent_today'] == 2 and pol['email']['effective_cap'] == 2
        assert pol['email']['remaining'] == 0
        assert any('cap reached' in w.lower() for w in pol['warnings'])

        # Advanced override bypasses the cap with a fresh template (new idempotency keys)
        tpl2 = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': f'PolicyTpl2 {token}', 'channel': 'EMAIL',
            'subject': f'Follow-up 2 {token}', 'body_template': 'Hi [Name], second follow-up.',
            'fallback_map': {'Name': 'there'},
        }, headers=H).json()
        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl2['id'], 'dry_run': False, 'confirm': True, 'force': True,
            'override_daily_cap': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d2 = r.json()
        if d2.get('job_id'):
            for _ in range(100):
                job = c.get(f"/send/jobs/{d2['job_id']}").json()
                if job.get('status') in ('done','failed','error'):
                    d2 = job.get('result') or d2
                    break
                time.sleep(0.05)
        assert d2['sent'] == 3 and d2['blocked_daily_cap'] == 0, d2

        # Warm-up ramp: starting today => week-1 effective cap of 5
        from datetime import date
        monkeypatch.setattr(settings, 'email_daily_cap', 30)
        monkeypatch.setattr(settings, 'email_warmup_mode', True)
        monkeypatch.setattr(settings, 'email_warmup_start_date', date.today().isoformat())
        pol = c.get('/sending/policy', params={'tenant_id': tenant['id']}).json()
        assert pol['email']['effective_cap'] == 5, pol
        assert pol['email']['warmup']['stage'] == 'warmup_week_1'


def test_paced_email_runs_as_background_job_with_delays(monkeypatch):
    from types import SimpleNamespace
    token = os.urandom(4).hex()
    monkeypatch.setattr(settings, 'gmail_smtp_user', f'paced-{token}@example.com')
    monkeypatch.setattr(settings, 'email_min_delay_sec', 10)
    monkeypatch.setattr(settings, 'email_max_delay_sec', 10)
    monkeypatch.setattr(settings, 'email_warmup_mode', False)
    monkeypatch.setattr(settings, 'email_daily_cap', 30)
    sleeps = []
    async def fake_sleep(secs):
        sleeps.append(secs)
    monkeypatch.setattr(disp, 'asyncio', SimpleNamespace(sleep=fake_sleep))
    monkeypatch.setattr(disp.random, 'randint', lambda a,b: 10)
    calls = []
    monkeypatch.setitem(disp.CHANNEL_SENDERS, 'EMAIL', _fake_sender(calls))

    with TestClient(app) as c:
        tenant, camp, tpl, emails = _scenario(c, token, n=3)
        c.post('/sending/intervals', json={'email_min_delay_sec': 10, 'email_max_delay_sec': 10}, headers=H)
        r = c.post(f"/campaigns/{camp['id']}/send", json={
            'template_id': tpl['id'], 'dry_run': False, 'confirm': True, 'force': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d.get('background') is True and d.get('job_id'), d
        job = {}
        for _ in range(100):
            job = c.get(f"/send/jobs/{d['job_id']}").json()
            if job.get('status') in ('done', 'failed'):
                break
            time.sleep(0.05)
        assert job.get('status') == 'done', job
        assert job['result']['sent'] == 3, job
        assert [p['to_email'] for p in calls] == emails
        assert sleeps == [10, 10], sleeps  # between sends only, not after the last


def test_resend_fallback_when_unconfigured(monkeypatch):
    import asyncio
    from app.adapters import email_sender
    payload = {'to_email': 'x@test.local', 'subject': 'Hi', 'body': 'Hello'}
    monkeypatch.setattr(settings, 'email_provider', 'resend')
    monkeypatch.setattr(settings, 'resend_api_key', '')
    monkeypatch.setattr(settings, 'resend_from_email', '')
    res = asyncio.run(email_sender.send_email(payload))
    assert res['ok'] is False and res['event_type'] == 'MOCK_SENT', res
    assert 'RESEND_API_KEY' in res['error_reason'] and 'RESEND_FROM_EMAIL' in res['error_reason']

    monkeypatch.setattr(settings, 'email_provider', 'carrier_pigeon')
    res = asyncio.run(email_sender.send_email(payload))
    assert res['ok'] is False and res['event_type'] == 'MOCK_SENT'
    assert 'unsupported' in res['error_reason'].lower(), res


def test_resend_send_with_fake_httpx(monkeypatch):
    import asyncio
    from app.adapters import email_sender
    captured = {}

    class FakeResp:
        status_code = 200
        text = '{"id": "resend-123"}'
        def json(self):
            return {"id": "resend-123"}

    class FakeClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, url, json=None, headers=None):
            captured.update({'url': url, 'json': json, 'headers': headers})
            return FakeResp()

    monkeypatch.setattr(email_sender.httpx, 'AsyncClient', FakeClient)
    monkeypatch.setattr(settings, 'email_provider', 'resend')
    monkeypatch.setattr(settings, 'resend_api_key', 're_test_key')
    monkeypatch.setattr(settings, 'resend_from_email', 'hello@erstermond.com')
    res = asyncio.run(email_sender.send_email({
        'to_email': 'lead@test.local', 'subject': 'Hi there', 'body': 'Hello\nWorld',
        'from_name': 'Acme', 'reply_to': 'hello@acme.test',
    }))
    assert res['ok'] is True and res['provider'] == 'resend' and res['provider_message_id'] == 'resend-123', res
    assert captured['url'] == 'https://api.resend.com/emails'
    assert captured['headers']['Authorization'] == 'Bearer re_test_key'
    body = captured['json']
    assert body['from'] == 'Acme <hello@erstermond.com>'
    assert body['to'] == ['lead@test.local'] and body['reply_to'] == 'hello@acme.test'
    assert body['text'] == 'Hello\nWorld'


def test_gateway_status_provider_states_and_sender_key(monkeypatch):
    import asyncio
    from app.adapters.whatsapp import gateway_status
    from app.services.sending_policy import sender_key_for

    monkeypatch.setattr(settings, 'email_provider', 'gmail_smtp')
    monkeypatch.setattr(settings, 'gmail_smtp_user', 'me@gmail.com')
    monkeypatch.setattr(settings, 'gmail_smtp_password', 'app-pass')
    st = asyncio.run(gateway_status())
    assert st['email']['provider'] == 'gmail_smtp' and st['email']['mode'] == 'SMTP READY'
    assert st['email_provider'] == 'gmail_smtp'
    assert sender_key_for('EMAIL') == 'me@gmail.com'

    monkeypatch.setattr(settings, 'email_provider', 'resend')
    monkeypatch.setattr(settings, 'resend_api_key', '')
    monkeypatch.setattr(settings, 'resend_from_email', '')
    st = asyncio.run(gateway_status())
    assert st['email']['mode'] == 'MOCK' and 'RESEND_API_KEY' in st['email']['detail'], st['email']
    assert sender_key_for('EMAIL') == 'resend-unconfigured'

    monkeypatch.setattr(settings, 'resend_api_key', 're_x')
    monkeypatch.setattr(settings, 'resend_from_email', 'hello@erstermond.com')
    st = asyncio.run(gateway_status())
    assert st['email']['mode'] == 'RESEND READY' and st['email_provider'] == 'resend'
    assert sender_key_for('EMAIL') == 'hello@erstermond.com'


def test_email_provider_toggle_endpoint(monkeypatch):
    monkeypatch.setattr(settings, 'email_provider', 'gmail_smtp')
    with TestClient(app) as c:
        r = c.post('/sending/policy/provider', json={'provider': 'bogus'}, headers=H)
        assert r.status_code == 400, r.text
        r = c.post('/sending/policy/provider', json={'provider': 'resend'})
        assert r.status_code == 401, r.text  # API key required
        r = c.post('/sending/policy/provider', json={'provider': 'RESEND'}, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['email_provider'] == 'resend'
        assert d['sending_policy']['email']['provider'] == 'resend'
        assert settings.email_provider == 'resend'  # runtime switch applied (monkeypatch restores after test)
