import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parent))
import leads
from api import create_app

ORIGIN='http://testserver'
DEMO=Path(__file__).resolve().parents[1]/'lead_review'/'demo'/'demo_property_dem.npz'
BOX={'west':-98.315,'south':30.195,'east':-98.285,'north':30.22,'name':'Demo ranch'}

pytestmark=pytest.mark.skipif(leads.UNAVAILABLE is not None,reason='lead finder dependencies missing')

def register(c,email):
    result=c.post('/api/register',json={'email':email,'name':email.split('@')[0],'password':'long-test-password'})
    assert result.status_code==200,result.text
    c.headers['X-CSRF-Token']=result.json()['csrf']
    return c.get('/api/session').json()['user']

@pytest.fixture(scope='module')
def demo_grid():
    return leads.load_dem(DEMO)

@pytest.fixture
def setup(tmp_path,monkeypatch,demo_grid):
    calls=[]
    def fake_dem(bbox,cell_m=3.0,tile_pixels=600,**kw):
        calls.append((bbox,cell_m));return demo_grid,[]
    monkeypatch.setattr(leads,'fetch_dem_tiled',fake_dem)
    monkeypatch.setattr(leads,'fetch_context',lambda bbox,**kw:{'roads':[],'water':[],'errors':[]})
    app=create_app(tmp_path,ORIGIN)
    app.state.leads_start=lambda job:job()
    app.state.dem_calls=calls
    a=TestClient(app,headers={'Origin':ORIGIN});register(a,'alice@example.com')
    return app,a

@pytest.fixture
def done(setup):
    app,a=setup
    r=a.post('/api/leads/searches',json=BOX)
    assert r.status_code==202 and r.json()['status']=='running',r.text
    detail=a.get('/api/leads/searches/'+r.json()['id']).json()
    assert detail['search']['status']=='done',detail['search']
    return app,a,detail

def test_auth_required(tmp_path):
    app=create_app(tmp_path,ORIGIN);c=TestClient(app,headers={'Origin':ORIGIN})
    for path in ('/api/leads/status','/api/leads/searches','/api/leads/searches/x','/api/leads/searches/x/hillshade.png','/api/leads/searches/x/export.gpx'):
        assert c.get(path).status_code==401,path
    assert c.post('/api/leads/searches',json=BOX).status_code==401
    assert c.put('/api/leads/x',json={'status':'keep'}).status_code==401
    assert c.post('/api/leads/x/place').status_code==401
    assert c.delete('/api/leads/searches/x').status_code==401

def test_status_available(setup):
    app,a=setup
    assert a.get('/api/leads/status').json()=={'available':True}

def test_unavailable_reports_503(setup,monkeypatch):
    app,a=setup
    monkeypatch.setattr(leads,'UNAVAILABLE','Lead finder is not installed on this server (numpy).')
    assert a.get('/api/leads/status').json()['available'] is False
    assert a.get('/api/leads/searches').status_code==503
    assert a.post('/api/leads/searches',json=BOX).status_code==503

@pytest.mark.parametrize('box,fragment',[
    ({**BOX,'west':'x'},'west must be a number'),
    ({**BOX,'north':float('nan')},None),
    ({**BOX,'west':True},'west must be a number'),
    ({**BOX,'east':BOX['west']-0.01},'west < east'),
    ({'west':-86.2,'south':37.16,'east':-86.1,'north':37.17},'4 km'),
    ({'west':-86.14,'south':37.14,'east':-86.104,'north':37.172},'9 km'),
    ({**BOX,'name':'n'*121},'120'),
])
def test_validation(setup,box,fragment):
    app,a=setup
    r=a.post('/api/leads/searches',content=json.dumps(box),headers={'Content-Type':'application/json'})
    assert r.status_code==422,r.text
    if fragment: assert fragment in r.json()['detail']
    assert app.state.dem_calls==[]

def test_lifecycle_and_results(done):
    app,a,detail=done
    s=detail['search']
    assert s['name']=='Demo ranch' and s['bbox']==[BOX['west'],BOX['south'],BOX['east'],BOX['north']]
    assert s['cell_m']>0 and len(s['grid_bounds'])==4 and s['error'] is None
    assert s['count']==len(detail['leads'])>0 and len(detail['leads'])<=300
    lead=detail['leads'][0]
    assert set(lead)>={'id','lon','lat','depth_m','area_m2','width_m','compactness','likely_water','road_m','water_mapped','algo_score','model_score','why','outline','status','note','place_id'}
    assert lead['status']=='new' and lead['place_id'] is None and isinstance(lead['why']['for'],list)
    assert all(isinstance(t,str) for t in lead['why']['for']+lead['why']['against'])
    assert len(lead['outline'])>=3
    scores=[l['model_score'] for l in detail['leads']]
    assert scores==sorted(scores,reverse=True)
    assert all(BOX['west']<=l['lon']<=BOX['east'] and BOX['south']<=l['lat']<=BOX['north'] for l in detail['leads'])
    listed=a.get('/api/leads/searches').json()['searches']
    assert [x['id'] for x in listed]==[s['id']] and listed[0]['status']=='done'
    bbox,cell=app.state.dem_calls[0]
    assert cell==3.0 and bbox.west<BOX['west'] and bbox.north>BOX['north']

def test_one_running_search_and_stale_expiry(setup):
    app,a=setup
    app.state.leads_start=lambda job:None  # never runs
    first=a.post('/api/leads/searches',json=BOX)
    assert first.status_code==202
    assert a.post('/api/leads/searches',json=BOX).status_code==409
    with app.state.store.connect() as db: db.execute('UPDATE lead_searches SET created=created-700')
    listed=a.get('/api/leads/searches').json()['searches']
    assert listed[0]['status']=='failed' and listed[0]['error']
    assert a.post('/api/leads/searches',json=BOX).status_code==202

def test_failed_search_reports_error(setup,monkeypatch):
    app,a=setup
    def boom(*args,**kw): raise leads.DemUnavailable('3DEP request failed: timeout')
    monkeypatch.setattr(leads,'fetch_dem_tiled',boom)
    ident=a.post('/api/leads/searches',json=BOX).json()['id']
    s=a.get('/api/leads/searches/'+ident).json()['search']
    assert s['status']=='failed' and 'USGS' in s['error']

def test_context_failure_is_a_notice(setup,monkeypatch):
    app,a=setup
    def boom(*args,**kw): raise OSError('down')
    monkeypatch.setattr(leads,'fetch_context',boom)
    ident=a.post('/api/leads/searches',json=BOX).json()['id']
    s=a.get('/api/leads/searches/'+ident).json()['search']
    assert s['status']=='done' and any('Road and water' in n for n in s['notices'])

def test_isolation_between_users(done):
    app,a,detail=done
    sid=detail['search']['id'];lid=detail['leads'][0]['id']
    b=TestClient(app,headers={'Origin':ORIGIN});register(b,'bob@example.com')
    assert b.get('/api/leads/searches').json()['searches']==[]
    for path in ('/api/leads/searches/'+sid,'/api/leads/searches/'+sid+'/hillshade.png','/api/leads/searches/'+sid+'/export.gpx'):
        assert b.get(path).status_code==404,path
    assert b.put('/api/leads/'+lid,json={'status':'keep'}).status_code==404
    assert b.post('/api/leads/'+lid+'/place').status_code==404
    assert b.delete('/api/leads/searches/'+sid).status_code==404
    assert a.get('/api/leads/searches/'+sid).status_code==200

def test_lead_status_update(done):
    app,a,detail=done
    lid=detail['leads'][0]['id']
    r=a.put('/api/leads/'+lid,json={'status':'keep','note':'Check after leaf-off'})
    assert r.status_code==200 and r.json()['status']=='keep' and r.json()['note']=='Check after leaf-off'
    assert a.put('/api/leads/'+lid,json={'status':'maybe'}).status_code==422
    assert a.put('/api/leads/'+lid,json={'status':'keep','note':'x'*1001}).status_code==422
    assert a.put('/api/leads/nope',json={'status':'keep'}).status_code==404

def test_place_is_private_and_sensitive(done):
    app,a,detail=done
    lead=detail['leads'][0]
    r=a.post('/api/leads/'+lead['id']+'/place')
    assert r.status_code==200,r.text
    place=r.json()['place']
    assert place['status']=='private' and place['sensitive'] is True and place['type']=='Cave' and place['access']=='Unknown'
    assert place['precision']=='exact' and place['lat']==lead['lat'] and place['lng']==lead['lon']
    assert 'not a confirmed cave' in place['description']
    assert a.post('/api/leads/'+lead['id']+'/place').json()['place']['id']==place['id']
    after=a.get('/api/leads/searches/'+detail['search']['id']).json()['leads']
    assert next(l for l in after if l['id']==lead['id'])['place_id']==place['id']
    anon=TestClient(app,headers={'Origin':ORIGIN})
    assert place['id'] not in [p['id'] for p in anon.get('/api/places').json()['places']]
    assert anon.get('/api/places/'+place['id']).status_code==404
    assert a.post('/api/places/'+place['id']+'/submit').status_code==422

def test_gpx_export(done):
    app,a,detail=done
    sid=detail['search']['id'];lid=detail['leads'][0]['id']
    r=a.get('/api/leads/searches/'+sid+'/export.gpx')
    assert r.status_code==200 and 'attachment' in r.headers['content-disposition']
    assert r.text.count('<wpt ')==len(detail['leads'])
    a.put('/api/leads/'+lid,json={'status':'keep'})
    kept=a.get('/api/leads/searches/'+sid+'/export.gpx?status=keep').text
    assert kept.count('<wpt ')==1 and f"{detail['leads'][0]['lat']:.7f}" in kept
    assert a.get('/api/leads/searches/'+sid+'/export.gpx?status=bogus').status_code==422

def test_hillshade_png(done):
    app,a,detail=done
    sid=detail['search']['id']
    r=a.get('/api/leads/searches/'+sid+'/hillshade.png')
    assert r.status_code==200 and r.headers['content-type']=='image/png' and r.content[:8]==b'\x89PNG\r\n\x1a\n'
    assert (app.state.store.directory/'leads'/(sid+'.png')).is_file()
    assert a.get('/api/leads/searches/'+sid+'/hillshade.png').content==r.content

def test_delete_search(done):
    app,a,detail=done
    sid=detail['search']['id']
    a.get('/api/leads/searches/'+sid+'/hillshade.png')
    folder=app.state.store.directory/'leads'
    assert (folder/(sid+'.npz')).is_file()
    assert a.delete('/api/leads/searches/'+sid).json()=={'ok':True}
    assert a.get('/api/leads/searches/'+sid).status_code==404
    assert not (folder/(sid+'.npz')).exists() and not (folder/(sid+'.png')).exists()
    with app.state.store.connect() as db: assert db.execute('SELECT COUNT(*) FROM lidar_leads').fetchone()[0]==0


@pytest.mark.parametrize('during', ['fetch', 'save'])
def test_delete_running_search_does_not_leave_a_private_grid(setup, monkeypatch, demo_grid, during):
    app, owner = setup
    jobs = []
    app.state.leads_start = jobs.append
    search_id = owner.post('/api/leads/searches', json=BOX).json()['id']

    def delete_while_fetching(*args, **kwargs):
        assert owner.delete('/api/leads/searches/' + search_id).status_code == 200
        return demo_grid, []

    def delete_while_saving(grid, path):
        original_save(grid, path)
        assert owner.delete('/api/leads/searches/' + search_id).status_code == 200

    if during == 'fetch':
        monkeypatch.setattr(leads, 'fetch_dem_tiled', delete_while_fetching)
    else:
        original_save = leads.save_dem
        monkeypatch.setattr(leads, 'save_dem', delete_while_saving)
    monkeypatch.setattr(leads, 'detect_depressions', lambda *args: [])
    jobs[0]()
    assert owner.get('/api/leads/searches/' + search_id).status_code == 404
    assert not list((app.state.store.directory / 'leads').glob(search_id + '*'))


def test_server_wide_running_limit(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    app.state.leads_start = lambda job: None  # leave searches running
    box = {'west': -86.12, 'south': 37.16, 'east': -86.11, 'north': 37.17}
    for n in range(3):
        c = TestClient(app, headers={'Origin': ORIGIN})
        r = c.post('/api/register', json={'email': f'u{n}@example.com', 'name': 'u', 'password': 'long-test-password'})
        c.headers['X-CSRF-Token'] = r.json()['csrf']
        assert c.post('/api/leads/searches', json=box).status_code == (202 if n < 2 else 503)
