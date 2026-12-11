import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parent))
from api import create_app
from marketing import materials

ORIGIN='http://testserver'
BRIEF={'slug':'club-beta','name':'Club beta','segment':'Caving club members','offer':'Free Terra beta','message':'Find public cave sites and keep private notes.','cta':'Create a free account','channel':'Club newsletter','details':''}

def client(app): return TestClient(app,headers={'Origin':ORIGIN})

def register(c,email):
    result=c.post('/api/register',json={'email':email,'name':email.split('@')[0],'password':'long-test-password'})
    assert result.status_code==200,result.text
    c.headers['X-CSRF-Token']=result.json()['csrf']
    return c.get('/api/session').json()['user']

@pytest.fixture
def setup(tmp_path):
    app=create_app(tmp_path,ORIGIN)
    admin=client(app);ident=register(admin,'ops@example.com')['id']
    with app.state.store.connect() as db: db.execute("UPDATE users SET role='admin' WHERE id=?",(ident,))
    return app,admin

def new(admin,**changes):
    result=admin.post('/api/studio/campaigns',json={**BRIEF,**changes})
    assert result.status_code==200,result.text
    return result.json()

def edit(admin,campaign,**changes):
    fields={k:v for k,v in campaign['draft'].items()}
    result=admin.put('/api/studio/campaigns/'+campaign['id'],json={**fields,**changes,'version':campaign['version']})
    assert result.status_code==200,result.text
    return result.json()

def publish(admin,campaign):
    result=admin.post(f"/api/studio/campaigns/{campaign['id']}/publish",json={'version':campaign['version'],'confirmed':True})
    assert result.status_code==200,result.text
    return result.json()

def interest(c,slug='club-beta',**fields):
    page=c.get('/api/acquire/'+slug)
    version=page.json().get('version') if page.status_code==200 else None
    return c.post(f'/api/acquire/{slug}/interest',json={'use_case':'Plan a weekend trip','consent':False,'campaign_version':version,**fields})

def leads(admin): return admin.get('/api/studio/leads').json()['leads']

def test_studio_requires_admin(setup):
    app,admin=setup;campaign=new(admin)
    anonymous=client(app);member=client(app);register(member,'member@example.com')
    paths=['/api/studio/campaigns','/api/studio/campaigns/'+campaign['id'],'/api/studio/campaigns/'+campaign['id']+'/export','/api/studio/leads','/api/studio/leads/export','/api/studio/summary']
    for path in paths:
        assert anonymous.get(path).status_code==401
        assert member.get(path).status_code==403
    assert anonymous.post('/api/studio/campaigns',json={**BRIEF,'slug':'other'}).status_code==401
    assert member.post('/api/studio/campaigns',json={**BRIEF,'slug':'other'}).status_code==403
    assert member.post(f"/api/studio/campaigns/{campaign['id']}/publish",json={'version':1,'confirmed':True}).status_code==403

def test_slug_and_brief_validation(setup):
    app,admin=setup;new(admin)
    for bad in ['Club-Beta','club beta','-club','club--beta','a'*61]:
        assert admin.post('/api/studio/campaigns',json={**BRIEF,'slug':bad}).status_code==422,bad
    assert admin.post('/api/studio/campaigns',json=BRIEF).status_code==409
    assert admin.post('/api/studio/campaigns',json={**BRIEF,'slug':'x','offer':''}).status_code==422
    assert admin.post('/api/studio/campaigns',json={**BRIEF,'slug':'x','name':'Bad\r\nBcc: a@b.c'}).status_code==422
    assert admin.post('/api/studio/campaigns',json={**BRIEF,'slug':'x','message':'m'*301}).status_code==422

def test_unpublished_campaign_is_not_public(setup):
    app,admin=setup;new(admin);visitor=client(app)
    for slug in ['club-beta','missing','Bad%20Slug']:
        assert visitor.get('/api/acquire/'+slug).status_code==404
        assert visitor.post(f'/api/acquire/{slug}/visit').status_code==404
        assert interest(visitor,slug).status_code==404
    assert leads(admin)==[]

def test_stale_versions_and_review_confirmation(setup):
    app,admin=setup;campaign=new(admin);current=edit(admin,campaign,message='Second message')
    assert current['version']==2
    stale={**campaign['draft'],'message':'Third','version':1}
    assert admin.put('/api/studio/campaigns/'+campaign['id'],json=stale).status_code==409
    assert admin.post(f"/api/studio/campaigns/{campaign['id']}/publish",json={'version':1,'confirmed':True}).status_code==409
    assert admin.post(f"/api/studio/campaigns/{campaign['id']}/publish",json={'version':2}).status_code==422
    assert admin.get('/api/studio/campaigns/'+campaign['id']).json()['published'] is None

def test_edit_review_publish_acquire_interest_qualify_export(setup):
    app,admin=setup;campaign=edit(admin,new(admin),message='Reviewed message')
    published=publish(admin,campaign)
    assert published['published']['version']==2 and not published['draft_changed']
    visitor=client(app)
    page=visitor.get('/api/acquire/club-beta').json()
    assert page['title']=='Free Terra beta' and page['message']=='Reviewed message' and page['version']==2
    assert visitor.post('/api/acquire/club-beta/visit').status_code==200
    assert visitor.post('/api/acquire/club-beta/visit').status_code==200
    assert interest(visitor,name='Dana',email='Dana@Example.com',consent=True,feedback='Needs offline maps').json()=={'ok':True}
    [lead]=leads(admin)
    assert lead['email']=='dana@example.com' and lead['campaign_version']==2 and lead['status']=='inquiry' and not lead['is_test']
    assert admin.patch('/api/studio/leads/'+lead['id'],json={'version':lead['version']+1,'status':'qualified'}).status_code==409
    qualified=admin.patch('/api/studio/leads/'+lead['id'],json={'version':lead['version'],'status':'qualified','notes':'Club trip planner'}).json()
    assert qualified['status']=='qualified' and qualified['version']==2
    assert [e['action'] for e in qualified['history']]==['create','qualify,notes']
    summary=admin.get('/api/studio/summary').json()
    assert summary['totals']=={'page_requests':2,'real':{'responses':1,'qualified':1,'distinct_emails':1},'test':{'responses':0,'qualified':0,'distinct_emails':0}}
    exported=admin.get(f"/api/studio/campaigns/{campaign['id']}/export")
    assert 'attachment' in exported.headers['content-disposition']
    data=exported.json()
    assert data['version']==2 and data['materials']==published['published']['materials'] and data['materials']['method']=='template'
    responses=admin.get('/api/studio/leads/export')
    assert 'attachment' in responses.headers['content-disposition'] and responses.json()['leads'][0]['notes']=='Club trip planner'
    erased=admin.patch('/api/studio/leads/'+lead['id'],json={'version':2,'erase_contact':True}).json()
    assert erased['name']=='' and erased['email']=='' and not erased['contact_consent']
    assert 'dana@example.com' not in str(erased['history'])

def test_draft_edit_keeps_published_snapshot(setup):
    app,admin=setup;campaign=publish(admin,new(admin))
    revised=edit(admin,campaign,offer='Changed offer',message='Unreviewed message')
    assert revised['draft_changed'] and revised['published']['version']==1
    visitor=client(app)
    assert visitor.get('/api/acquire/club-beta').json()['message']==BRIEF['message']
    assert admin.get(f"/api/studio/campaigns/{campaign['id']}/export").json()['brief']['offer']=='Free Terra beta'
    assert interest(visitor).status_code==200 and leads(admin)[0]['campaign_version']==1
    republished=publish(admin,revised)
    assert visitor.get('/api/acquire/club-beta').json()['message']=='Unreviewed message'
    assert [h['action'] for h in republished['history']]==['publish','edit','publish','create']
    assert republished['history'][2]['snapshot']['brief']['offer']=='Free Terra beta'
    admin.post(f"/api/studio/campaigns/{campaign['id']}/unpublish",json={'version':republished['version']})
    assert visitor.get('/api/acquire/club-beta').status_code==404

def test_interest_consent_bounds_and_honeypot(setup):
    app,admin=setup;publish(admin,new(admin));visitor=client(app)
    assert interest(visitor,email='dana@example.com').status_code==422
    assert interest(visitor,name='Dana').status_code==422
    assert interest(visitor,name='D'*81,consent=True).status_code==422
    assert interest(visitor,email='not-an-email',consent=True).status_code==422
    assert interest(visitor,name='Dana\r\nBcc: x@y.z',consent=True).status_code==422
    assert interest(visitor,use_case='').status_code==422
    assert interest(visitor,use_case='u'*1001).status_code==422
    assert interest(visitor,extra='x').status_code==422
    assert interest(visitor,website='http://spam.example',email='bot@spam.example',consent=True).json()=={'ok':True}
    assert leads(admin)==[]
    assert interest(visitor,consent=True).status_code==200
    [lead]=leads(admin)
    assert lead['name']=='' and lead['email']=='' and not lead['contact_consent']

def test_test_records_are_counted_separately(setup):
    app,admin=setup;publish(admin,new(admin));visitor=client(app)
    assert interest(admin,email='ops@example.com',consent=True).status_code==200
    assert interest(visitor,email='a@example.com',consent=True).status_code==200
    assert interest(visitor,email='a@example.com',consent=True).status_code==200
    real=[l for l in leads(admin) if not l['is_test']]
    assert len(real)==2 and [l['is_test'] for l in leads(admin)].count(True)==1
    admin.patch('/api/studio/leads/'+real[0]['id'],json={'version':1,'is_test':True,'status':'qualified'})
    totals=admin.get('/api/studio/summary').json()['totals']
    assert totals['real']=={'responses':1,'qualified':0,'distinct_emails':1}
    assert totals['test']=={'responses':2,'qualified':1,'distinct_emails':2}

def test_public_endpoints_hide_private_fields_and_keep_text_inert(setup):
    app,admin=setup;markup='<img src=x onerror=alert(1)>'
    publish(admin,new(admin,message=markup,segment='Internal segment note',channel='Internal channel'))
    visitor=client(app)
    assert interest(visitor,name='Private Person',email='private@example.com',consent=True,feedback=markup).status_code==200
    page=visitor.get('/api/acquire/club-beta')
    assert page.headers['content-type'].startswith('application/json') and page.json()['message']==markup
    for secret in ['Internal segment','Internal channel','Club beta','private@example.com','Private Person','ops']:
        assert secret not in page.text
    assert leads(admin)[0]['feedback']==markup
    static=Path(__file__).resolve().parent/'static'
    for name in ['join.js','studio.js']:
        source=(static/name).read_text(encoding='utf-8')
        assert 'innerHTML' not in source and 'insertAdjacentHTML' not in source
    assert visitor.get('/join.html').status_code==200

def test_materials_are_deterministic_templates():
    brief={k:v for k,v in BRIEF.items() if k!='slug'}
    url='https://terra.example/join.html?campaign=club-beta'
    first=materials(brief,url)
    assert first==materials(brief,url) and first['method']=='template'
    for key in ['social','invitation','follow_up']:
        assert brief['cta'] in first[key] and url in first[key]
    assert materials({**brief,'offer':'New offer'},url)['invitation'].startswith('Subject: New offer')


def test_response_retains_the_published_version_the_visitor_saw(setup):
    app,admin=setup;campaign=publish(admin,new(admin));visitor=client(app)
    displayed=visitor.get('/api/acquire/club-beta').json()
    changed=publish(admin,edit(admin,campaign,offer='A different offer'))
    assert displayed['version']==1 and changed['published']['version']==2
    assert interest(visitor,campaign_version=displayed['version'],use_case='Responding to the first offer').status_code==200
    assert interest(visitor,use_case='Responding to the second offer').status_code==200
    versions={r['use_case']:r['campaign_version'] for r in leads(admin)}
    assert versions=={'Responding to the first offer':1,'Responding to the second offer':2}


def test_interest_cannot_claim_an_unpublished_or_missing_version(setup):
    app,admin=setup;campaign=publish(admin,new(admin));visitor=client(app)
    draft=edit(admin,campaign,message='Unpublished second version')
    assert draft['version']==2
    for version in [None,True,'1',0,-1,2,999]:
        assert interest(visitor,campaign_version=version).status_code==409
    assert leads(admin)==[]
    assert interest(visitor,campaign_version=1).status_code==200


def test_past_version_does_not_reopen_an_unpublished_campaign(setup):
    app,admin=setup;campaign=publish(admin,new(admin));visitor=client(app)
    assert admin.post(f"/api/studio/campaigns/{campaign['id']}/unpublish",json={'version':campaign['version']}).status_code==200
    assert interest(visitor,campaign_version=1).status_code==404
    assert leads(admin)==[]
