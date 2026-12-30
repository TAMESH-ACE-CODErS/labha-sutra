"""Quick Single Send, lead filters, CSV export, HTML composer and MIME tests.

No live sends and no real .env/DB access: uses the shared pytest SQLite test DB,
fake channel senders, and in-process settings patches only.
"""
import asyncio
import csv
import io
import json
import os
import sys

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./_test_quick_send.db")
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from app.adapters import email_smtp
from app.config import settings
from app.database import SessionLocal, init_db
from app.main import app
from app.models import Lead
from app.services.parser import render_template_html
import app.services.dispatcher as disp

H = {'X-API-Key': 'labha-admin-dev-key'}


def _phone(n: int) -> str:
    return f"98220{10000 + n % 80000}"


def _base(c, token: str):
    tenant = c.post('/tenants', json={'name': f'QuickTenant {token}', 'plan_mode': 'INTERNAL_FREE'},
                    headers=H)
    assert tenant.status_code == 200, tenant.text
    camp = c.post('/campaigns', json={
        'tenant_id': tenant.json()['id'], 'name': f'QuickCamp {token}',
        'channel': 'EMAIL', 'max_per_contact': 10,
    }, headers=H)
    assert camp.status_code == 200, camp.text
    return tenant.json(), camp.json()


def _fake_sender(calls):
    async def fake(payload):
        calls.append(payload)
        return {"ok": True, "provider": "fake", "event_type": "SENT"}
    return fake


async def _no_interval(db, channel):
    return {'channel': channel, 'min_delay_sec': 0, 'max_delay_sec': 0, 'source': 'test',
            'warnings': [], 'defaults': {'min_delay_sec': 0, 'max_delay_sec': 0}}


async def _set_lead_meta(campaign_id: str, by_email: dict):
    await init_db()
    async with SessionLocal() as db:
        rows = (await db.execute(select(Lead).where(Lead.campaign_id == campaign_id))).scalars().all()
        for lead in rows:
            meta = by_email.get(lead.email)
            if meta:
                for key, value in meta.items():
                    setattr(lead, key, value)
        await db.commit()


def test_render_html_escapes_and_mime_nesting(monkeypatch):
    html = render_template_html(
        'Hi [Name] <img src="cid:logo">',
        {'Name': '<b>"Asha"</b>'},
        {'Name': 'there'},
    )
    assert 'Hi &lt;b&gt;&quot;Asha&quot;&lt;/b&gt;' in html
    assert '<b>' not in html

    def fake_read(att):
        name = att.get('filename') or 'file.bin'
        mime = att.get('mime') or 'application/octet-stream'
        data = b'\x89PNG\r\n\x1a\nfake' if mime.startswith('image/') else b'%PDF-1.4 fake'
        return name, data, mime

    monkeypatch.setattr(email_smtp, '_read_attachment', fake_read)
    payload = {
        'body': 'Plain fallback',
        'html_body': '<p>Hi <img src="cid:img1"></p>',
        'inline_images': [{'cid': 'img1', 'filename': 'hello.png', 'mime': 'image/png',
                           'url': '/uploads/hello.png'}],
        'attachments': [{'url': '/uploads/guide.pdf', 'filename': 'guide.pdf',
                         'mime': 'application/pdf'}],
    }
    msg = email_smtp._build_mime(payload, 'to@test.local', 'Subject', 'from@test.local')
    assert msg.get_content_type() == 'multipart/mixed'
    inner = msg.get_payload()[0]
    assert inner.get_content_type() == 'multipart/alternative'
    plain, related = inner.get_payload()
    assert plain.get_content_type() == 'text/plain'
    assert related.get_content_type() == 'multipart/related'
    html_part, image_part = related.get_payload()
    assert html_part.get_content_type() == 'text/html'
    assert 'cid:img1' in html_part.get_payload(decode=True).decode('utf-8')
    assert image_part.get_content_type() == 'image/png'
    assert image_part['Content-ID'] == '<img1>'
    assert image_part.get('Content-Disposition', '').startswith('inline')
    attachment = msg.get_payload()[1]
    assert attachment.get_content_type() == 'application/pdf'
    assert attachment.get('Content-Disposition', '').startswith('attachment')

    no_att = dict(payload)
    no_att.pop('attachments')
    msg2 = email_smtp._build_mime(no_att, 'to@test.local', 'Subject', 'from@test.local')
    assert msg2.get_content_type() == 'multipart/alternative'
    assert msg2.get_payload()[0].get_content_type() == 'text/plain'
    assert msg2.get_payload()[1].get_content_type() == 'multipart/related'


def test_quick_send_preview_is_read_only_sanitized_and_matches_demo():
    token = os.urandom(4).hex()
    n = int(token[:5], 16)
    with TestClient(app) as c:
        _tenant, camp = _base(c, token)
        r = c.post('/api/outreach/quick-send/preview', json={
            'channel': 'EMAIL', 'name': 'Asha <script>alert(1)</script>',
            'phone': _phone(n), 'country_code': '+91',
            'email': f'preview-{token}@test.local', 'niche': 'dental',
            'subject': 'Hello [Name]', 'body': 'Hi [Name], see [DEMO_URL]',
            'html_body': '<p>Hi [Name]</p><script>alert(1)</script>',
            'include_signature': True,
        })
        assert r.status_code == 200, r.text
        data = r.json()
        assert data['ok'] is True and data['channel'] == 'EMAIL'
        assert data['niche'] == 'dental'
        assert data['demo_url'].startswith('http')
        assert data['demo_url'] in data['body']
        assert data['suppressed'] is False
        assert '<script>' not in data['html']
        assert '&lt;script&gt;' in data['html']
        assert 'ERSTER MOND' in data['html']
        assert data['unresolved'] == []
        # Preview writes nothing.
        leads = c.get(f"/campaigns/{camp['id']}/leads", headers=H).json()
        assert leads == []

        r2 = c.post('/api/outreach/quick-send/preview', json={
            'channel': 'EMAIL', 'name': 'Asha', 'email': f'preview2-{token}@test.local',
            'subject': 'Hello [Name]', 'body': 'Hi [Name] [MissingThing]',
        })
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert 'MissingThing' in d2['unresolved']
        assert d2['live_blocked'] is True
        assert any('Unresolved' in reason for reason in d2['blocking_reasons'])


def test_quick_send_dry_run_upsert_and_one_off_template_cleanup():
    token = os.urandom(4).hex()
    n = int(token[:5], 16)
    email = f'quick-{token}@test.local'
    phone = _phone(n)
    with TestClient(app) as c:
        _tenant, _camp = _base(c, token)
        payload = {
            'channel': 'EMAIL', 'name': 'Quick Lead', 'phone': phone, 'country_code': '+91',
            'email': email, 'niche': 'dental', 'subject': 'Hello [Name]',
            'body': 'Hi [Name], see [DEMO_URL]',
            'html_body': '<p>Hi [Name]</p>', 'dry_run': True,
        }
        r = c.post('/api/outreach/quick-send', json=payload, headers=H)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data['dry_run_effective'] is True
        assert data['one_off_template'] is True
        assert data['lead_updated'] is False
        assert data['dispatch']['dry_run'] == 1
        assert data['dispatch']['skipped'] == 0

        # One-off template is soft-deleted after dispatch.
        templates = c.get('/templates', params={'campaign_id': data['campaign_id'],
                                                'include_deleted': 'true'}, headers=H).json()
        used = [t for t in templates if t['id'] == data['template_id']]
        assert used and used[0]['deleted_at']

        # Same contact reuses the existing lead via upsert; explicit demo override persists.
        custom_demo = f'https://demo.example.test/{token}'
        p2 = {**payload, 'demo_url': custom_demo, 'body': 'Hi [Name], see [Demo_URL]'}
        r2 = c.post('/api/outreach/quick-send', json=p2, headers=H)
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2['lead_uid'] == data['lead_uid']
        assert d2['lead_updated'] is True
        assert d2['demo_url'] == custom_demo

        p3 = {**payload, 'body': 'Hi [Name], see [Demo_URL]'}
        r3 = c.post('/api/outreach/quick-send', json=p3, headers=H)
        assert r3.status_code == 200, r3.text
        d3 = r3.json()
        assert d3['lead_uid'] == data['lead_uid']
        assert d3['demo_url'] == custom_demo
        leads = c.get(f"/campaigns/{data['campaign_id']}/leads", headers=H).json()
        assert len([l for l in leads if l['email'] == email]) == 1

        # Email-only quick send (no phone) succeeds and does not log a noisy INVALID_PHONE event.
        email2 = f'emailonly-{token}@test.local'
        r4 = c.post('/api/outreach/quick-send', json={
            'campaign_id': _camp['id'], 'channel': 'EMAIL', 'name': 'Email Only',
            'email': email2, 'subject': 'Hello [Name]', 'body': 'Hi [Name]', 'dry_run': True,
        }, headers=H)
        assert r4.status_code == 200, r4.text
        d4 = r4.json()
        assert d4['dispatch']['dry_run'] == 1
        assert d4['dispatch']['invalid_phone_count'] == 0
        events = c.get(f"/campaigns/{_camp['id']}/events").json()
        assert [e['event_type'] for e in events if e['event_type'] == 'INVALID_PHONE'] == []


def test_quick_send_live_guardrails_and_fake_send(monkeypatch):
    token = os.urandom(4).hex()
    n = int(token, 16)
    # unique 10-digit +91 numbers (start 9) to avoid shared-test-DB collisions
    uphone = lambda k: f"9{(n + k * 997) % 1000000000:09d}"
    calls = []
    monkeypatch.setitem(disp.CHANNEL_SENDERS, 'EMAIL', _fake_sender(calls))
    monkeypatch.setattr(disp, 'get_send_interval', _no_interval)
    monkeypatch.setattr(settings, 'email_warmup_mode', False)
    monkeypatch.setattr(settings, 'email_daily_cap', 500)
    monkeypatch.setattr(settings, 'gmail_smtp_user', f'quick-{token}@smtp.test')

    with TestClient(app) as c:
        _tenant, camp = _base(c, token)
        base = {
            'campaign_id': camp['id'], 'channel': 'EMAIL', 'name': 'Ravi',
            'phone': uphone(0), 'country_code': '+91',
            'email': f'live-{token}@test.local', 'niche': 'gym',
            'subject': 'Hello [Name]', 'body': 'Hi [Name], quick note.',
            'html_body': '<p>Hi [Name]</p>', 'include_signature': True,
            'force': True,
        }

        # dry_run=False without explicit confirm must stay dry-run and never call sender.
        r = c.post('/api/outreach/quick-send',
                   json={**base, 'dry_run': False, 'confirm': False}, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()['dry_run_effective'] is True
        assert calls == []

        # Unresolved placeholder hard-blocks a confirmed live send.
        r = c.post('/api/outreach/quick-send', json={
            **base, 'phone': uphone(1), 'email': f'unresolved-{token}@test.local',
            'body': 'Hi [Name] [BogusToken]', 'dry_run': False, 'confirm': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['dry_run_effective'] is False
        assert d['dispatch']['sent'] == 0 and d['dispatch']['skipped'] == 1
        assert calls == []

        # Suppressed recipient is flagged in preview and skipped on live send.
        suppressed_email = f'suppressed-{token}@test.local'
        s = c.post('/suppression', json={'email': suppressed_email, 'reason': 'test'}, headers=H)
        assert s.status_code == 200, s.text
        pv = c.post('/api/outreach/quick-send/preview', json={
            **base, 'email': suppressed_email, 'dry_run': True, 'confirm': False,
        })
        assert pv.status_code == 200 and pv.json()['suppressed'] is True
        assert pv.json()['live_blocked'] is True
        r = c.post('/api/outreach/quick-send', json={
            **base, 'phone': uphone(2), 'email': suppressed_email,
            'dry_run': False, 'confirm': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['dispatch']['sent'] == 0
        assert calls == []
        details = d['dispatch'].get('details', [])
        # Must not be sent live. Suppression is the expected reason; STOPPED is an
        # equally-safe block (shared test DB can carry stop-state from prior tests).
        statuses = {(x.get('status') or '').upper() for x in details}
        safe_skip = (
            d['dispatch'].get('skipped_opt_out', 0) >= 1
            or d['dispatch'].get('skipped_stopped', 0) >= 1
            or 'SKIPPED_OPT_OUT' in statuses
            or 'SKIPPED_STOPPED' in statuses
        )
        assert safe_skip, json.dumps(d['dispatch'], default=str)

        # Confirmed live send with an explicit fake sender succeeds once.
        r = c.post('/api/outreach/quick-send', json={
            **base, 'phone': uphone(3), 'email': f'ok-{token}@test.local',
            'dry_run': False, 'confirm': True,
        }, headers=H)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d['dry_run_effective'] is False
        assert d['dispatch']['sent'] == 1
        assert len(calls) == 1
        sent = calls[0]
        assert sent['to_email'] == f'ok-{token}@test.local'
        assert sent['subject'] == 'Hello Ravi'
        assert sent['body'].startswith('Hi Ravi')
        assert 'ERSTER MOND' in sent['html_body']


def test_lead_filters_csv_export_and_send_filter():
    token = os.urandom(4).hex()
    n = int(token[:5], 16)
    emails = [f'a-{token}@test.local', f'b-{token}@test.local', f'c-{token}@test.local']
    with TestClient(app) as c:
        _tenant, camp = _base(c, token)
        csv_body = (
            "Name,Phone,Email,Tags,Niche,City\n"
            f"Aarav Dental,{_phone(n)},{emails[0]},\"VIP, Priority\",dental,Pune\n"
            f"Bina Gym,{_phone(n + 1)},{emails[1]},cold,gym,Mumbai\n"
            f"Chetan Smile,{_phone(n + 2)},{emails[2]},VIP,dental,Nashik\n"
        ).encode('utf-8')
        imp = c.post(f"/campaigns/{camp['id']}/leads/import",
                     files={'file': ('leads.csv', csv_body, 'text/csv')}, headers=H)
        assert imp.status_code == 200, imp.text
        assert imp.json()['imported'] == 3

        leads = c.get(f"/campaigns/{camp['id']}/leads", headers=H).json()
        by_email = {l['email']: l for l in leads}
        assert set(by_email) == set(emails)
        assert {t.lower() for t in by_email[emails[0]]['tags_json']} == {'vip', 'priority'}
        assert by_email[emails[0]]['niche'] == 'dental'
        assert by_email[emails[0]]['city'] == 'Pune'

        asyncio.run(_set_lead_meta(camp['id'], {
            emails[0]: {'tier': 'HOT', 'score': 85},
            emails[1]: {'tier': 'WARM', 'score': 60},
            emails[2]: {'tier': 'WARM', 'score': 60},
        }))

        def matching(params):
            res = c.get(f"/campaigns/{camp['id']}/leads", params=params, headers=H)
            assert res.status_code == 200, res.text
            return sorted(l['email'] for l in res.json())

        assert matching({'min_score': 80}) == [emails[0]]
        assert matching({'max_score': 60}) == sorted(emails[1:])
        assert matching({'tag': 'vip'}) == sorted([emails[0], emails[2]])
        assert matching({'tag': 'vip', 'niche': 'dental', 'city': 'pune'}) == [emails[0]]
        assert matching({'tier': 'HOT'}) == [emails[0]]
        assert matching({'tag': 'cold', 'min_score': 50}) == [emails[1]]

        q = c.get(f"/campaigns/{camp['id']}/outreach-queue",
                  params={'tag': 'VIP', 'min_score': 80}, headers=H)
        assert q.status_code == 200, q.text
        assert sorted(i['lead']['email'] for i in q.json()['items']) == [emails[0]]

        tpl = c.post('/templates', json={
            'campaign_id': camp['id'], 'name': f'FilterMail {token}', 'channel': 'EMAIL',
            'subject': 'Hello [Name]', 'body_template': 'Hi [Name]',
            'fallback_map': {'Name': 'there'},
        }, headers=H)
        assert tpl.status_code == 200, tpl.text
        send = c.post(f"/campaigns/{camp['id']}/send", headers=H, json={
            'template_id': tpl.json()['id'], 'dry_run': True,
            'tier': 'HOT', 'min_score': 80, 'tag': 'VIP', 'niche': 'dental', 'city': 'Pune',
        })
        assert send.status_code == 200, send.text
        sd = send.json()
        assert sd['dry_run_effective'] is True
        assert sd['attempted'] == 1
        assert sd['details'][0]['lead_uid'] == by_email[emails[0]]['lead_uid']

        # CSV export mirrors XLSX headers, has UTF-8 BOM, and includes raw + calc columns.
        csv_res = c.get(f"/campaigns/{camp['id']}/export.csv", headers=H)
        assert csv_res.status_code == 200, csv_res.text
        assert csv_res.content.startswith(b'\xef\xbb\xbf')
        text = csv_res.content.decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(text)))
        headers = rows[0]
        for expected in ('Name', 'Phone', 'Email', 'Tags', 'Niche', 'City',
                         'Normalized Phone', 'Status', 'Tier', 'Score', 'Last Event'):
            assert expected in headers, f"missing CSV header {expected}: {headers}"
        row_a = next(row for row in rows[1:] if row[headers.index('Email')] == emails[0])
        assert row_a[headers.index('Tier')] == 'HOT'
        assert row_a[headers.index('Tags')] == 'VIP, Priority'
        assert str(row_a[headers.index('Score')]).startswith('85')
        assert row_a[headers.index('Normalized Phone')].lstrip("'") == f"+91{_phone(n)}"

        xlsx_res = c.get(f"/campaigns/{camp['id']}/export.xlsx", headers=H)
        assert xlsx_res.status_code == 200, xlsx_res.text
        wb = load_workbook(io.BytesIO(xlsx_res.content))
        xlsx_headers = [cell.value for cell in next(wb['Leads'].iter_rows(min_row=1, max_row=1))]
        assert headers == xlsx_headers


def test_template_preview_and_test_send_html_dry_run():
    token = os.urandom(4).hex()
    with TestClient(app) as c:
        _tenant, camp = _base(c, token)
        created = c.post('/templates', headers=H, json={
            'campaign_id': camp['id'], 'name': f'HtmlTpl {token}', 'channel': 'EMAIL',
            'subject': 'Hello [Name]', 'body_template': 'Hi [Name], this is a test.',
            'html_body': ('<p>Hi [Name]</p><script>alert(1)</script>'
                          '<a href="javascript:alert(1)">bad</a>'
                          '<a href="https://example.com/ok">good</a>'),
            'include_signature': True,
        })
        assert created.status_code == 200, created.text
        tpl = created.json()
        assert '<script' not in tpl['html_body']
        assert 'javascript:' not in tpl['html_body']
        assert '<p>Hi [Name]</p>' in tpl['html_body']
        assert 'https://example.com/ok' in tpl['html_body']

        pv = c.post('/templates/preview', headers=H, json={
            'template_body': 'Hi [Name], this is a test.',
            'html_body': tpl['html_body'],
            'include_signature': True,
            'fallback_map': {'Name': 'there'},
            'rows': [{'Name': '<b>Asha</b>'}],
            'subject': 'Hello [Name]',
            'opt_out_footer_enabled': True,
        })
        assert pv.status_code == 200, pv.text
        preview = pv.json()['previews'][0]
        assert '&lt;b&gt;Asha&lt;/b&gt;' in preview['html']
        assert '<b>Asha</b>' not in preview['html']
        assert 'ERSTER MOND' in preview['html']
        assert '&lt;script&gt;' not in preview['html']

        allow = c.get('/test/allowlist', headers=H)
        assert allow.status_code == 200, allow.text
        contacts = allow.json()['contacts']
        first = contacts[0] if contacts else {}
        phone = first.get('phone') if isinstance(first, dict) else (first[0] if contacts else '+917020536632')
        name = first.get('name') if isinstance(first, dict) else (first[1] if contacts else 'Test')
        ts = c.post('/test/send', headers=H, json={
            'phone': phone, 'name': name, 'email': f'owner-{token}@test.local',
            'channel': 'EMAIL', 'template_id': tpl['id'], 'dry_run': True, 'confirm': False,
        })
        assert ts.status_code == 200, ts.text
        td = ts.json()
        assert td['dry_run_effective'] is True and td['status'] == 'dry_run'
        assert td['subject'] == 'Hello Asha' or td['subject'].startswith('Hello ')
        assert 'ERSTER MOND' in td['html_body']
        assert '<script' not in td['html_body']
        assert td['body'].startswith('Hi Asha' if name == 'Asha' else 'Hi ')


