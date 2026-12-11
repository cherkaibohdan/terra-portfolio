"""Independent integration regressions, using the actual app and shared records."""
import time
import pytest
from fastapi.testclient import TestClient
from api import create_app

ORIGIN='http://127.0.0.1:8814'
@pytest.fixture
def sales_env(tmp_path):
    app=create_app(tmp_path,ORIGIN,sales_demo=True)
    clients=[]
    for n in range(3):
        c=TestClient(app,base_url=ORIGIN,headers={'Origin':ORIGIN},raise_server_exceptions=False)
        r=c.post('/api/register',json={'name':'Independent '+str(n),'email':f'independent{n}@example.test','password':'independent-test-password'})
        assert r.status_code==200,r.text
        c.headers['X-CSRF-Token']=r.json()['csrf'];clients.append(c)
    with app.state.store.connect() as db:db.execute("UPDATE users SET role='admin' WHERE email='independent0@example.test'")
    return app,*clients

def request(c,key='independent'):
    r=c.post('/api/sales/inquiries',json={'use_case':'Organize GPX files and private notes for a public railway trail','request_key':key})
    assert r.status_code==200,r.text
    return r.json()
def act(c,d,action,**extra):
    return c.post(f"/api/sales/deals/{d['id']}/{action}",json={'version':d['version'],'proposal_revision':d['proposal_revision'],**extra})
def plan(a,c):
    d=request(c);r=act(a,d,'propose',scope='Use existing free notebook tools for public visitor-site planning',cents=1900)
    assert r.status_code==200,r.text
    r=act(c,r.json(),'accept');assert r.status_code==200,r.text
    return r.json()

def test_unverified_email_match_does_not_attribute_another_campaign_response(sales_env):
    app,a,c,b=sales_env
    d=request(c,'first')
    with app.state.store.connect() as db:
        campaign=db.execute('SELECT campaign_id FROM leads WHERE id=?',(d['id'],)).fetchone()[0]
        db.execute("INSERT INTO leads(id,campaign_id,campaign_version,name,email,contact_consent,use_case,feedback,is_test,created,updated) VALUES('unverified',?,1,'Someone else','independent1@example.test',1,'Unrelated response','',0,?,?)",(campaign,time.time(),time.time()))
    later=request(c,'second')
    assert a.get('/api/sales/deals/'+later['id']).json()['source'] is None

def test_old_revision_payment_key_cannot_appear_under_reissued_plan(sales_env):
    app,a,c,b=sales_env;d=plan(a,c);old_revision=d['proposal_revision']
    r=act(c,d,'payment',request_key='original-attempt',outcome='declined',cents=1900)
    assert r.status_code==200,r.text;d=r.json()['deal']
    with app.state.store.connect() as db:db.execute('UPDATE sales_deals SET expires=? WHERE id=?',(time.time()-1,d['id']))
    d=act(a,d,'propose',scope='Reissued same-price notebook plan',cents=1900).json();d=act(c,d,'accept').json()
    assert act(c,d,'payment',request_key='original-attempt',outcome='declined',proposal_revision=old_revision,cents=1900).status_code==409

def test_legacy_completed_state_does_not_fabricate_a_verification_receipt(sales_env):
    app,a,c,b=sales_env;d=request(c)
    with app.state.store.connect() as db:db.execute("UPDATE sales_deals SET state='fulfilled' WHERE id=?",(d['id'],))
    assert c.get('/api/sales/deals/'+d['id']).json()['fulfillment']['verified'] is False

def test_studio_rejects_test_relabel_with_a_clear_recoverable_error(sales_env):
    app,a,c,b=sales_env;d=request(c)
    with app.state.store.connect() as db:lead=dict(db.execute('SELECT * FROM leads WHERE id=?',(d['id'],)).fetchone())
    r=a.patch('/api/studio/leads/'+d['id'],json={'version':lead['version'],'is_test':False})
    assert r.status_code==409,r.text
    assert a.get('/api/studio/summary').json()['totals']['real']['responses']==0

def test_internal_sales_response_does_not_duplicate_unconsented_contact(sales_env):
    app,a,c,b=sales_env;d=request(c)
    with app.state.store.connect() as db:
        lead=dict(db.execute('SELECT * FROM leads WHERE id=?',(d['id'],)).fetchone())
    assert lead['contact_consent']==0
    assert lead['email']=='' and lead['name']==''
    assert a.get('/api/sales/deals/'+d['id']).json()['customer']['email']=='independent1@example.test'
