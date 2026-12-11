"""Place type taxonomy: new beta types behave exactly like existing ones.

Type is descriptive only. It must not change access, privacy, review or
geometry handling. All records here are synthetic; no real places are used.
"""
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parent))
from api import create_app
from store import Store, place_document

ORIGIN='http://testserver'
ALL_TYPES=['Cave','Lava tube','Tunnel','Storm drain','Catacomb','Mine','Heritage site','Other']
NEW_TYPES=['Lava tube','Catacomb']
LEGACY_TYPES=['Cave','Tunnel','Storm drain','Mine','Heritage site','Other']
ACCESS=['Unknown','Tour','Trail','Viewpoint','Permit','Permission','Closed']

@pytest.fixture
def setup(tmp_path):
    # Mark the empty store as already seeded so tests see only their own records.
    Store(tmp_path,seed=False)
    app=create_app(tmp_path,ORIGIN)
    return app,TestClient(app,headers={'Origin':ORIGIN})

def register(client,email='typetest@example.com'):
    result=client.post('/api/register',json={'email':email,'name':email.split('@')[0],'password':'long-test-password'})
    assert result.status_code==200,result.text
    client.headers['X-CSRF-Token']=result.json()['csrf']
    return client.get('/api/session').json()['user']

def doc(**changes):
    return {'name':'Synthetic test place','region':'Test region','type':'Cave','access':'Unknown','lat':10.0,'lng':20.0,
            'source_url':'https://example.com/source','permission':'Test permission text',
            'geometry':{'type':'FeatureCollection','features':[]},**changes}

GEOJSON={'type':'FeatureCollection','features':[
    {'type':'Feature','geometry':{'type':'Point','coordinates':[20.0,10.0]},'properties':{'name':'A','id':'a','role':'entrance'}},
    {'type':'Feature','geometry':{'type':'Point','coordinates':[20.001,10.001]},'properties':{'name':'B','id':'b','role':'exit'}},
    {'type':'Feature','geometry':{'type':'LineString','coordinates':[[20.0,10.0],[20.001,10.001]]},'properties':{'name':'A-B','from':'a','to':'b'}},
    {'type':'Feature','geometry':{'type':'Polygon','coordinates':[[[20.0,10.0],[20.002,10.0],[20.002,10.002],[20.0,10.0]]]},'properties':{'name':'Footprint'}},
]}

def create(client,**changes):
    result=client.post('/api/places',json=doc(**changes))
    assert result.status_code==200,result.text
    return result.json()

def test_all_types_create_edit_and_export_round_trip(setup):
    app,c=setup;register(c)
    created={}
    for kind in ALL_TYPES:
        p=create(c,type=kind,name='Synthetic '+kind)
        assert p['type']==kind and p['access']=='Unknown' and p['status']=='private'
        assert p['sensitive'] is False
        created[kind]=p
    # Editing keeps the type exactly and does not alter access or publication.
    for kind,p in created.items():
        result=c.put('/api/places/'+p['id'],json=doc(type=kind,name='Edited '+kind,access='Closed',version=p['version']))
        assert result.status_code==200,result.text
        edited=result.json()
        assert edited['type']==kind and edited['access']=='Closed' and edited['status']=='private'
        assert c.get('/api/places/'+p['id']).json()['place']['type']==kind
    exported=c.get('/api/export')
    assert exported.status_code==200
    by_id={p['id']:p for p in exported.json()['places']}
    for kind,p in created.items():
        assert by_id[p['id']]['type']==kind and by_id[p['id']]['access']=='Closed'
    # Every exported place document is accepted back by the validator unchanged in type.
    for record in by_id.values():
        assert place_document(record)['type']==record['type']

def test_type_changes_between_new_and_legacy_values(setup):
    app,c=setup;register(c)
    p=create(c,type='Mine',access='Permit')
    for kind in ['Lava tube','Heritage site','Catacomb','Other']:
        record=c.get('/api/places/'+p['id']).json()['place']
        result=c.put('/api/places/'+p['id'],json=doc(type=kind,access='Permit',version=record['version']))
        assert result.status_code==200,result.text
        assert result.json()['type']==kind and result.json()['access']=='Permit'

@pytest.mark.parametrize('kind',ALL_TYPES)
def test_every_type_keeps_each_explicit_access_value(setup,kind):
    app,c=setup;register(c)
    for access in ACCESS:
        p=create(c,type=kind,access=access)
        assert (p['type'],p['access'],p['status'])==(kind,access,'private')

def test_existing_stored_legacy_records_need_no_migration(setup):
    app,c=setup;user=register(c)
    # Simulate records written before the new types existed.
    ids={}
    with app.state.store.connect() as db:
        for i,kind in enumerate(LEGACY_TYPES):
            ident='legacy-%d'%i;ids[kind]=ident
            stored={**place_document(doc(type=kind,access='Permission')),'name':'Legacy '+kind}
            db.execute('INSERT INTO places(id,owner,status,document,updated) VALUES(?,?,?,?,?)',(ident,user['id'],'private',json.dumps(stored),time.time()))
    for kind,ident in ids.items():
        record=c.get('/api/places/'+ident).json()['place']
        assert record['type']==kind and record['access']=='Permission'
        result=c.put('/api/places/'+ident,json={**{k:record[k] for k in doc()},'version':record['version']})
        assert result.status_code==200,result.text
        assert result.json()['type']==kind and result.json()['access']=='Permission'

@pytest.mark.parametrize('kind',NEW_TYPES+['Cave','Tunnel'])
def test_geometry_import_is_independent_of_type_and_access(setup,kind):
    app,c=setup;register(c)
    p=create(c,type=kind,access='Unknown')
    # The editor's GeoJSON import replaces only geometry; the saved place is a normal edit.
    result=c.put('/api/places/'+p['id'],json=doc(type=kind,access='Unknown',geometry=GEOJSON,version=p['version']))
    assert result.status_code==200,result.text
    saved=result.json()
    assert saved['type']==kind and saved['access']=='Unknown' and saved['status']=='private'
    assert [f['geometry']['type'] for f in saved['geometry']['features']]==['Point','Point','LineString','Polygon']
    assert saved['geometry']['features'][2]['properties']['from']=='a'
    # Creating with geometry directly behaves the same way.
    direct=create(c,type=kind,geometry=GEOJSON)
    assert direct['type']==kind and direct['access']=='Unknown' and len(direct['geometry']['features'])==4

@pytest.mark.parametrize('bad',['lava tube','Lava Tube','Lavatube','catacomb','Catacombs','Cave ','',None,7,'Lava tube (public)'])
def test_invalid_types_rejected(setup,bad):
    app,c=setup;register(c)
    assert c.post('/api/places',json=doc(type=bad)).status_code in {400,422}
    with pytest.raises(ValueError): place_document(doc(type=bad))

@pytest.mark.parametrize('kind',NEW_TYPES)
def test_invalid_access_still_rejected_for_new_types(setup,kind):
    app,c=setup;register(c)
    for bad in ['Public','open','',None]:
        assert c.post('/api/places',json=doc(type=kind,access=bad)).status_code in {400,422}
    p=create(c,type=kind)
    assert c.put('/api/places/'+p['id'],json=doc(type=kind,access='Public',version=p['version'])).status_code in {400,422}
    assert c.get('/api/places/'+p['id']).json()['place']['access']=='Unknown'

@pytest.mark.parametrize('kind',NEW_TYPES+['Cave','Tunnel'])
def test_new_and_underground_types_stay_private_and_follow_review_rules(setup,kind):
    app,c=setup;register(c)
    for changes in [{'sensitive':True},{'source_url':''},{'permission':''}]:
        p=create(c,type=kind,**changes)
        assert c.post('/api/places/'+p['id']+'/submit').status_code==422
        assert c.get('/api/places/'+p['id']).json()['place']['status']=='private'
    p=create(c,type=kind,access='Tour')
    assert p['status']=='private'
    visitor=TestClient(app)
    assert visitor.get('/api/places/'+p['id']).status_code==404
    assert p['id'] not in [r['id'] for r in visitor.get('/api/places').json()['places']]
    other=TestClient(app,headers={'Origin':ORIGIN});register(other,'other@example.com')
    assert other.get('/api/places/'+p['id']).status_code==404
    # Submission is allowed only with source and permission, and still needs review.
    assert c.post('/api/places/'+p['id']+'/submit').status_code==200
    assert c.get('/api/places/'+p['id']).json()['place']['status']=='pending'
    assert visitor.get('/api/places/'+p['id']).status_code==404
