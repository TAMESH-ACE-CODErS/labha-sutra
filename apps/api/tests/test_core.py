import os, sys
sys.path.insert(0, os.path.dirname(__file__) + "/..")

from fastapi.testclient import TestClient
from app.main import app


def test_health():
    with TestClient(app) as client:
        r = client.get('/health')
        assert r.status_code == 200
        assert r.json()['ok'] is True


def test_root():
    with TestClient(app) as client:
        r = client.get('/api')
        assert r.status_code == 200


def test_tenant_campaign_template_flow():
    with TestClient(app) as client:
        # create tenant
        r = client.post('/tenants', json={
            'name':'Erster Mond Internal','plan_mode':'INTERNAL_FREE','deal_value_default':15000
        }, headers={'X-API-Key':'labha-admin-dev-key'})
        assert r.status_code == 200, r.text
        tenant = r.json()

        # create campaign
        r = client.post('/campaigns', json={'tenant_id':tenant['id'],'name':'Test Campaign','channel':'WHATSAPP'}, headers={'X-API-Key':'labha-admin-dev-key'})
        assert r.status_code == 200, r.text
        camp = r.json()

        # template
        r = client.post('/templates', json={
            'campaign_id':camp['id'],'name':'Intro','channel':'WHATSAPP',
            'body_template':'Hi [Name], {quick|small} note from Erster Mond about [Offer]. Reply YES for details.',
            'fallback_map':{'Name':'there','Offer':'growing your business'}
        }, headers={'X-API-Key':'labha-admin-dev-key'})
        assert r.status_code == 200, r.text
        tpl = r.json()

        # preview
        r = client.post('/templates/preview', json={
            'template_body':tpl['body_template'],
            'fallback_map':tpl['fallback_map'],
            'rows':[{'Name':'Tamesh','Offer':'Labha Sutra'},{'Offer':'lead recovery'},{'Name':'Pratham'}]
        })
        assert r.status_code == 200
        data = r.json()
        assert data['count'] == 3
        assert 'Tamesh' in data['previews'][0]['body']
        assert 'there' in data['previews'][1]['body']

        # import leads (CSV)
        csv_content = "Name,Phone,Offer\nTamesh,9876543210,Labha Sutra\nTamesh Duplicate,+91 98765 43210,Labha Sutra\nPratham,9999999999,Erster Mond\n"
        files = {'file': ('leads.csv', csv_content, 'text/csv')}
        r = client.post(f"/campaigns/{camp['id']}/leads/import", files=files, headers={'X-API-Key':'labha-admin-dev-key'})
        assert r.status_code == 200, r.text
        imp = r.json()
        assert imp['imported'] == 2
        assert imp['duplicates_skipped'] == 1

        # dry-run send
        r = client.post(f"/campaigns/{camp['id']}/send", json={'template_id':tpl['id'],'dry_run':True,'confirm':False}, headers={'X-API-Key':'labha-admin-dev-key'})
        assert r.status_code == 200, r.text
        send = r.json()
        assert send['dry_run_effective'] is True
        assert send['dry_run'] == 2

        # leakage report
        r = client.get(f"/campaigns/{camp['id']}/leakage-report")
        assert r.status_code == 200
        report = r.json()
        assert report['lead_performance']['total_leads'] == 2
        assert 'estimated_leakage_value_inr' in report['lead_leakage']

        # markdown report
        r = client.get(f"/campaigns/{camp['id']}/leakage-report?format=markdown")
        assert r.status_code == 200
        assert 'Labha Sutra' in r.text
