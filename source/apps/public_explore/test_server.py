import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parent))
from api import create_app, MAX_FILE
from store import Store, geometry, place_document, password_matches

ORIGIN='http://testserver'

@pytest.fixture
def setup(tmp_path):
    app=create_app(tmp_path,ORIGIN)
    return app,TestClient(app,headers={'Origin':ORIGIN})

def register(client,email='alice@example.com'):
    result=client.post('/api/register',json={'email':email,'name':email.split('@')[0],'password':'long-test-password'})
    assert result.status_code==200,result.text
    client.headers['X-CSRF-Token']=result.json()['csrf']
    return client.get('/api/session').json()['user']

def doc(**changes):
    return {'name':'Test tunnel','region':'Test region','type':'Storm drain','access':'Unknown','lat':38.1,'lng':-85.2,'source_url':'https://example.com/public-source','permit_url':'https://example.com/permit','permission':'Owner approved publication','geometry':{'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'Point','coordinates':[-85.2,38.1]},'properties':{'name':'Entry A'}},{'type':'Feature','geometry':{'type':'Point','coordinates':[-85.19,38.11]},'properties':{'name':'Entry B'}},{'type':'Feature','geometry':{'type':'LineString','coordinates':[[-85.2,38.1],[-85.19,38.11]]},'properties':{'name':'Passage'}}]},**changes}

def create(client,**changes):
    result=client.post('/api/places',json=doc(**changes))
    assert result.status_code==200,result.text
    return result.json()

def promote(app,ident):
    with app.state.store.connect() as db: db.execute("UPDATE users SET role='admin' WHERE id=?",(ident,))

def publish(app,client,ident):
    assert client.post('/api/places/'+ident+'/submit').status_code==200
    promote(app,client.get('/api/session').json()['user']['id'])
    version=client.get('/api/places/'+ident).json()['place']['version']
    result=client.post('/api/places/'+ident+'/review',json={'publish':True,'confirmed':True,'version':version})
    assert result.status_code==200,result.text

def test_register_login_logout_password_storage(setup):
    app,c=setup;u=register(c)
    with app.state.store.connect() as db: row=db.execute('SELECT * FROM users WHERE id=?',(u['id'],)).fetchone()
    assert row['password']!='long-test-password' and password_matches('long-test-password',row['password'])
    assert c.post('/api/logout').status_code==200
    assert c.get('/api/session').json()['user'] is None
    assert c.post('/api/login',json={'email':'alice@example.com','password':'wrong-password'}).status_code==401
    assert c.post('/api/login',json={'email':'alice@example.com','password':'long-test-password'}).status_code==200

def test_no_first_user_admin_and_secure_cookie(tmp_path):
    app=create_app(tmp_path,'https://terra.example');c=TestClient(app,base_url='https://terra.example',headers={'Origin':'https://terra.example'})
    register(c)
    assert c.get('/api/session').json()['user']['role']=='user'
    cookie=c.cookies.get('terra_session')
    assert cookie
    response=c.post('/api/login',json={'email':'alice@example.com','password':'long-test-password'})
    assert 'Secure' in response.headers['set-cookie'] and 'HttpOnly' in response.headers['set-cookie']

def test_csrf_origin_and_unauthenticated_mutations(setup):
    app,c=setup
    assert c.post('/api/places',json=doc()).status_code==401
    register(c)
    assert c.post('/api/places',json=doc(),headers={'Origin':'https://evil.example'}).status_code==403
    assert c.post('/api/places',json=doc(),headers={'X-CSRF-Token':'bad'}).status_code==403
    assert c.post('/api/register',json={'email':'x@y.z','name':'X','password':'long-test-password'},headers={'Origin':''}).status_code==403

def test_private_place_geometry_notes_and_files_do_not_leak(setup):
    app,a=setup;register(a);p=create(a)
    a.post('/api/places/'+p['id']+'/notes',json={'body':'Private coordinates','shared':True})
    f=a.post('/api/places/'+p['id']+'/files',content=b'secret',headers={'X-File-Name':'map.txt','X-File-Shared':'true'}).json()
    b=TestClient(app,headers={'Origin':ORIGIN});register(b,'bob@example.com')
    for client in [b,TestClient(app)]:
        assert p['id'] not in [r['id'] for r in client.get('/api/places').json()['places']]
        assert client.get('/api/places/'+p['id']).status_code==404
        assert client.get('/api/files/'+f['id']).status_code==404
    assert b.put('/api/places/'+p['id'],json=doc(version=p['version'])).status_code==404
    assert b.delete('/api/places/'+p['id']).status_code==404

def test_review_rejects_sensitive_or_unsourced_places(setup):
    app,c=setup;register(c)
    for changes in [{'sensitive':True},{'source_url':''},{'permission':''}]:
        p=create(c,**changes)
        assert c.post('/api/places/'+p['id']+'/submit').status_code==422
    p=create(c)
    c.post('/api/places/'+p['id']+'/submit')
    assert c.post('/api/places/'+p['id']+'/review',json={'publish':True,'confirmed':True}).status_code==403
    promote(app,c.get('/api/session').json()['user']['id'])
    assert c.post('/api/places/'+p['id']+'/review',json={'publish':True}).status_code==422

def test_publication_and_edit_hide_changes_until_review(setup):
    app,c=setup;register(c);p=create(c);publish(app,c,p['id'])
    visitor=TestClient(app)
    assert visitor.get('/api/places/'+p['id']).status_code==200
    record=c.get('/api/places/'+p['id']).json()['place']
    assert c.put('/api/places/'+p['id'],json=doc(name='Changed',version=record['version'])).status_code==200
    assert visitor.get('/api/places/'+p['id']).status_code==404
    assert c.put('/api/places/'+p['id'],json=doc(version=record['version'])).status_code==409

def test_private_notes_files_on_public_place(setup):
    app,a=setup;register(a);place='mammoth-cave'
    private=a.post('/api/places/'+place+'/notes',json={'body':'<script>literal text</script>','date':'2026-10-08'}).json()
    shared=a.post('/api/places/'+place+'/notes',json={'body':'Public note','shared':True}).json()
    private_file=a.post('/api/places/'+place+'/files',content=b'private',headers={'X-File-Name':'notes.txt'}).json()
    shared_file=a.post('/api/places/'+place+'/files',content=b'public',headers={'X-File-Name':'map.txt','X-File-Shared':'true'}).json()
    b=TestClient(app,headers={'Origin':ORIGIN});register(b,'bob@example.com')
    assert [n['id'] for n in b.get('/api/places/'+place).json()['notes']]==[shared['id']]
    assert b.get('/api/files/'+private_file['id']).status_code==404
    response=b.get('/api/files/'+shared_file['id'])
    assert response.content==b'public' and response.headers['content-type']=='application/octet-stream'
    assert response.headers['content-disposition'].startswith('attachment;')
    assert b.delete('/api/notes/'+private['id']).status_code==404
    assert b.delete('/api/files/'+shared_file['id']).status_code==404
    assert next(n for n in a.get('/api/journal').json()['notes'] if n['id']==private['id'])['body']=='<script>literal text</script>'

def test_note_dates_and_file_validation(setup):
    app,c=setup;register(c)
    for date in ['2026-99-99','2039-01-01']:
        assert c.post('/api/places/mammoth-cave/notes',json={'body':'x','date':date}).status_code==422
    for name in ['../escape.txt','bad.html','bad.svg']:
        assert c.post('/api/places/mammoth-cave/files',content=b'x',headers={'X-File-Name':name}).status_code==422
    assert c.post('/api/places/mammoth-cave/files',content=b'',headers={'X-File-Name':'blank.txt'}).status_code==422
    assert c.post('/api/places/mammoth-cave/files',content=b'x',headers={'X-File-Name':'big.txt','Content-Length':str(MAX_FILE+1)}).status_code==413
    assert not list(app.state.store.files.iterdir())

def test_save_export_and_password_rotation(setup):
    app,c=setup;register(c);p=create(c)
    assert c.put('/api/saves/'+p['id'],json={'saved':True}).status_code==200
    assert c.get('/api/saves').json()['saved']==[p['id']]
    assert c.get('/api/export').json()['places'][0]['id']==p['id']
    previous=c.cookies.get('terra_session')
    response=c.post('/api/password',json={'current':'long-test-password','password':'changed-password-123'})
    assert response.status_code==200 and c.cookies.get('terra_session')!=previous
    assert app.state.store.session(previous) is None
    assert c.post('/api/login',json={'email':'alice@example.com','password':'long-test-password'}).status_code==401

def test_expired_session_and_rate_limit(setup):
    app,c=setup;register(c)
    with app.state.store.connect() as db: db.execute('UPDATE sessions SET expires=?',(time.time()-1,))
    assert c.get('/api/session').json()['user'] is None
    assert c.get('/api/export').status_code==401
    results=[c.post('/api/login',json={'email':'no@example.com','password':'long-test-password'}).status_code for _ in range(11)]
    assert 429 in results

def test_restart_persistence_and_file_delete(setup,tmp_path):
    app,c=setup;register(c);p=create(c)
    f=c.post('/api/places/'+p['id']+'/files',content=b'abc',headers={'X-File-Name':'map.txt'}).json()
    other=create_app(tmp_path,ORIGIN)
    assert other.state.store.session(c.cookies.get('terra_session'))
    assert other.state.store.get_place(p['id'],other.state.store.session(c.cookies.get('terra_session')))
    assert c.delete('/api/places/'+p['id']).status_code==200
    assert not (app.state.store.files/f['id']).exists()

def test_static_isolation_and_headers(setup):
    app,c=setup
    assert c.get('/').status_code==200
    for path in ['/api.py','/.git/config','/data/private/','/vendor/','/../server.py','/%2e%2e/server.py']:
        assert c.get(path).status_code==404
    response=c.get('/api/session')
    assert response.headers['cache-control']=='no-store'
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']

@pytest.mark.parametrize('bad',[{'type':'Point','coordinates':[181,1]},{'type':'Point','coordinates':[1,float('nan')]},{'type':'LineString','coordinates':[[1,2]]},{'type':'Polygon','coordinates':[[[0,0],[0,1],[1,1],[1,0]]]},{'type':'GeometryCollection','geometries':[]}])
def test_bad_geometry(bad):
    with pytest.raises(ValueError): geometry({'type':'FeatureCollection','features':[{'type':'Feature','geometry':bad}]})

def test_two_entrances_and_passage_and_footprint():
    data=place_document(doc());assert len(data['geometry']['features'])==3
    data['geometry']['features'].append({'type':'Feature','geometry':{'type':'Polygon','coordinates':[[[0,0],[0,1],[1,1],[0,0]]]},'properties':{'kind':'passage'}})
    assert len(geometry(data['geometry'])['features'])==4

def test_source_links_and_seed_precision(setup):
    app,c=setup
    for p in c.get('/api/places').json()['places']:
        assert p['precision']=='regional' and p['source_url'].startswith('https://')
    reviewer=TestClient(app,headers={'Origin':ORIGIN});promote(app,register(reviewer,'reviewer@example.com')['id'])
    assert all(p['permission'] for p in reviewer.get('/api/places').json()['places'])
    with pytest.raises(ValueError): place_document(doc(source_url='javascript:alert(1)'))
    with pytest.raises(ValueError): place_document(doc(permit_url='https://user:secret@example.com'))


def test_seed_pins_use_official_visitor_references_without_geometry(setup):
    app,c=setup
    here=Path(__file__).resolve().parent
    audit_path=here.parents[1]/'notes'/'ian'/'public-source-pilot'/'coordinate-audit.json'
    if not audit_path.is_file(): audit_path=here/'coordinate-audit.json'  # isolated build keeps it app-local
    audit={r['place_id']:r for r in json.loads(audit_path.read_text())['records']}
    places={p['id']:p for p in c.get('/api/places').json()['places']}
    assert set(places)==set(audit)
    for ident,p in places.items():
        assert p['precision']=='regional' and p['geometry']['features']==[]
        official=audit[ident]['official_reference']
        if official:
            assert (p['lat'],p['lng'])==(official['lat'],official['lng'])
            assert p['rules'].endswith('reference, not a cave entrance.' if p['type']=='Cave' else 'reference, not a tunnel entrance.')
    for ident in ['mammoth-cave','wind-cave']: assert 'official visitor center reference' in places[ident]['rules']
    for ident in ['carlsbad-caverns','jewel-cave','natural-tunnel']: assert 'official visitor-access reference' in places[ident]['rules']
    staple=places['staple-bend']
    assert (staple['lat'],staple['lng'],staple['access'])==(40.4,-78.8,'Trail')
    assert staple['rules'].startswith('Tunnel interior closed after rockfall; the public approach trail remains open with a bypass.')
    assert staple['source_url']=='https://www.nps.gov/alpo/learn/historyculture/staplebend.htm'


def test_permission_and_review_note_are_only_shown_to_owner_and_reviewers(setup):
    app,owner=setup;register(owner)
    permission='Landowner Jane Roe approved by phone on 2026-10-01; call 555-0100 first'
    note='Checked permission letter; gate code kept off the listing'
    p=create(owner,permission=permission)
    reviewer=TestClient(app,headers={'Origin':ORIGIN});promote(app,register(reviewer,'reviewer@example.com')['id'])
    assert owner.post('/api/places/'+p['id']+'/submit').status_code==200
    version=reviewer.get('/api/places/'+p['id']).json()['place']['version']
    assert reviewer.post('/api/places/'+p['id']+'/review',json={'publish':True,'confirmed':True,'version':version,'note':note}).status_code==200
    stranger=TestClient(app,headers={'Origin':ORIGIN});register(stranger,'stranger@example.com')
    for client in [TestClient(app),stranger]:
        listed=next(r for r in client.get('/api/places').json()['places'] if r['id']==p['id'])
        detail=client.get('/api/places/'+p['id']).json()['place']
        for record in [listed,detail]:
            assert 'permission' not in record and 'review_note' not in record
            assert permission not in json.dumps(record) and note not in json.dumps(record)
            assert record['source_url']=='https://example.com/public-source' and record['permit_url']=='https://example.com/permit'
            assert record['access']=='Unknown' and record['status']=='public' and record['version']==version+1
            assert record['geometry']==place_document(doc())['geometry']
        assert all('permission' not in r and 'review_note' not in r for r in client.get('/api/places').json()['places'])
    for client in [owner,reviewer]:
        listed=next(r for r in client.get('/api/places').json()['places'] if r['id']==p['id'])
        detail=client.get('/api/places/'+p['id']).json()['place']
        assert listed['permission']==detail['permission']==permission
        assert listed['review_note']==detail['review_note']==note
    exported=owner.get('/api/export').json()['places'][0]
    assert exported['permission']==permission and exported['review_note']==note
    with app.state.store.connect() as db:
        row=db.execute('SELECT document,review_note FROM places WHERE id=?',(p['id'],)).fetchone()
    assert json.loads(row['document'])['permission']==permission and row['review_note']==note


def test_password_recovery_single_use_and_revokes_sessions(tmp_path):
    sent=[]
    app=create_app(tmp_path,ORIGIN,mailer=lambda email,token:sent.append((email,token)))
    c=TestClient(app,headers={'Origin':ORIGIN});register(c)
    original=c.cookies.get('terra_session')
    assert c.post('/api/forgot-password',json={'email':'alice@example.com'}).json()=={'ok':True}
    assert len(sent)==1 and c.get('/api/session').json()['password_reset_available']
    token=sent[0][1]
    with app.state.store.connect() as db:
        row=db.execute('SELECT hash FROM reset_tokens').fetchone()
        assert row['hash']!=token
    response=c.post('/api/reset-password',json={'token':token,'password':'new-password-for-recovery'})
    assert response.status_code==200 and app.state.store.session(original) is None
    assert c.post('/api/reset-password',json={'token':token,'password':'another-new-password'}).status_code==400
    assert c.post('/api/forgot-password',json={'email':'not-registered@example.com'}).json()=={'ok':True}
    assert len(sent)==1

def test_recovery_mail_failure_does_not_leak_account(tmp_path):
    def fail(email,token): raise RuntimeError('Mailbox unavailable')
    app=create_app(tmp_path,ORIGIN,mailer=fail);c=TestClient(app,headers={'Origin':ORIGIN});register(c)
    assert c.post('/api/forgot-password',json={'email':'alice@example.com'}).json()=={'ok':True}
    with app.state.store.connect() as db: assert db.execute('SELECT COUNT(*) FROM reset_tokens').fetchone()[0]==0

def test_shared_content_moderation(setup):
    app,a=setup;register(a)
    note=a.post('/api/places/mammoth-cave/notes',json={'body':'Shared note','shared':True}).json()
    attachment=a.post('/api/places/mammoth-cave/files',content=b'x',headers={'X-File-Name':'shared.txt','X-File-Shared':'true'}).json()
    private=a.post('/api/places/mammoth-cave/notes',json={'body':'Private note'}).json()
    reviewer=TestClient(app,headers={'Origin':ORIGIN});ident=register(reviewer,'reviewer@example.com')['id'];promote(app,ident)
    assert reviewer.delete('/api/notes/'+note['id']).status_code==200
    assert reviewer.delete('/api/files/'+attachment['id']).status_code==200
    assert reviewer.delete('/api/notes/'+private['id']).status_code==404

def test_filename_decoding_and_windows_path_rejection(setup):
    app,c=setup;register(c)
    assert c.post('/api/places/mammoth-cave/files',content=b'x',headers={'X-File-Name':'..%5Cescape.txt'}).status_code==422
    result=c.post('/api/places/mammoth-cave/files',content=b'x',headers={'X-File-Name':'caf%C3%A9.txt'})
    assert result.status_code==200 and result.json()['name']=='café.txt'


def test_expired_reset_token(tmp_path):
    sent=[];app=create_app(tmp_path,ORIGIN,mailer=lambda email,token:sent.append(token));c=TestClient(app,headers={'Origin':ORIGIN});register(c)
    c.post('/api/forgot-password',json={'email':'alice@example.com'})
    with app.state.store.connect() as db: db.execute('UPDATE reset_tokens SET expires=?',(time.time()-1,))
    assert c.post('/api/reset-password',json={'token':sent[0],'password':'new-test-password'}).status_code==400


def test_recovery_smtp_verifies_server_before_credentials(monkeypatch):
    import smtplib
    import ssl
    from api import smtp_mailer
    calls=[]
    class SMTP:
        def __init__(self, host, port, timeout):
            assert host=='smtp.example.invalid' and port==587 and timeout==15
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def starttls(self, *, context):
            assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname
            calls.append('tls')
        def login(self, username, password):
            assert calls==['tls'] and username=='test-user' and password=='test-secret'
            calls.append('login')
        def send_message(self, message):
            assert calls==['tls','login']
            assert message['To']=='alice@example.invalid'
            assert 'https://terra.example.invalid/#/reset/test-token' in message.get_content()
            calls.append('sent')
    monkeypatch.setenv('TERRA_SMTP_HOST','smtp.example.invalid')
    monkeypatch.setenv('TERRA_MAIL_FROM','terra@example.invalid')
    monkeypatch.setenv('TERRA_SMTP_USER','test-user')
    monkeypatch.setenv('TERRA_SMTP_PASSWORD','test-secret')
    monkeypatch.setenv('TERRA_SMTP_PORT','587')
    monkeypatch.setattr(smtplib,'SMTP',SMTP)
    smtp_mailer('https://terra.example.invalid')('alice@example.invalid','test-token')
    assert calls==['tls','login','sent']


def test_database_and_attachment_backup_restore(setup,tmp_path):
    import shutil
    import sqlite3
    app,c=setup
    register(c)
    p=create(c)
    note=c.post('/api/places/'+p['id']+'/notes',json={'body':'Restored note'}).json()
    attachment=c.post('/api/places/'+p['id']+'/files',content=b'restored bytes',headers={'X-File-Name':'map.txt'}).json()
    restored=tmp_path/'restored'
    restored.mkdir()
    with app.state.store.connect() as source, sqlite3.connect(restored/'terra.sqlite3') as destination:
        source.backup(destination)
    shutil.copytree(app.state.store.files,restored/'files')
    recovered=create_app(restored,ORIGIN)
    reader=TestClient(recovered,headers={'Origin':ORIGIN})
    reader.cookies.set('terra_session',c.cookies.get('terra_session'))
    assert reader.get('/api/session').json()['user']['email']=='alice@example.com'
    details=reader.get('/api/places/'+p['id']).json()
    assert len(details['place']['geometry']['features'])==3
    assert details['notes'][0]['id']==note['id']
    assert reader.get('/api/files/'+attachment['id']).content==b'restored bytes'
    assert TestClient(recovered).get('/api/places/'+p['id']).status_code==404


def test_review_requires_the_version_actually_opened_by_reviewer(setup):
    app,author=setup;register(author);p=create(author)
    reviewer=TestClient(app,headers={'Origin':ORIGIN})
    promote(app,register(reviewer,'reviewer@example.com')['id'])
    author.post('/api/places/'+p['id']+'/submit')
    opened=reviewer.get('/api/places/'+p['id']).json()['place']
    edited=author.put('/api/places/'+p['id'],json=doc(version=opened['version'],description='Changed after the reviewer opened it')).json()
    assert edited['version']>opened['version']
    assert author.post('/api/places/'+p['id']+'/submit').status_code==200
    stale=reviewer.post('/api/places/'+p['id']+'/review',json={'publish':True,'confirmed':True,'version':opened['version']})
    assert stale.status_code==409
    assert TestClient(app).get('/api/places/'+p['id']).status_code==404
    current=reviewer.get('/api/places/'+p['id']).json()['place']
    assert reviewer.post('/api/places/'+p['id']+'/review',json={'publish':True,'confirmed':True,'version':current['version']}).status_code==200
    assert TestClient(app).get('/api/places/'+p['id']).json()['place']['description']==current['description']


@pytest.mark.parametrize('version',[None,True,'2'])
def test_review_rejects_missing_or_invalid_displayed_version(setup,version):
    app,c=setup;promote(app,register(c)['id']);p=create(c)
    c.post('/api/places/'+p['id']+'/submit')
    payload={'publish':True,'confirmed':True}
    if version is not None: payload['version']=version
    assert c.post('/api/places/'+p['id']+'/review',json=payload).status_code==409


def test_place_removal_preserves_other_users_personal_records(setup,tmp_path):
    app,author=setup;register(author);p=create(author);publish(app,author,p['id'])
    visitor=TestClient(app,headers={'Origin':ORIGIN});register(visitor,'visitor@example.com')
    note=visitor.post('/api/places/'+p['id']+'/notes',json={'body':'My own visit','shared':False}).json()
    attachment=visitor.post('/api/places/'+p['id']+'/files',content=b'personal bytes',headers={'X-File-Name':'my-map.txt','X-File-Shared':'true'}).json()
    visitor.put('/api/saves/'+p['id'],json={'saved':True})
    assert author.delete('/api/places/'+p['id']).json()['archived']
    for reader in [visitor,author,TestClient(app)]:
        assert reader.get('/api/places/'+p['id']).status_code==404
        assert not any(r['id']==p['id'] for r in reader.get('/api/places').json()['places'])
    journal=visitor.get('/api/journal').json()
    assert journal['notes'][0]['id']==note['id']
    assert journal['notes'][0]['place_name']=='Unavailable place'
    assert journal['notes'][0]['place_available'] is False
    assert journal['files'][0]['id']==attachment['id']
    assert journal['files'][0]['place_name']=='Unavailable place'
    assert visitor.get('/api/files/'+attachment['id']).content==b'personal bytes'
    assert author.get('/api/files/'+attachment['id']).status_code==404
    assert TestClient(app).get('/api/files/'+attachment['id']).status_code==404
    assert visitor.get('/api/saves').json()['saved']==[]
    assert visitor.put('/api/notes/'+note['id'],json={'body':'Corrected personal visit','version':note['version']}).status_code==200
    assert len(visitor.get('/api/export').json()['notes'])==1
    restarted=create_app(tmp_path,ORIGIN)
    reader=TestClient(restarted,headers={'Origin':ORIGIN});reader.cookies.set('terra_session',visitor.cookies.get('terra_session'))
    assert reader.get('/api/files/'+attachment['id']).content==b'personal bytes'
    assert reader.get('/api/journal').json()['notes'][0]['body']=='Corrected personal visit'


def test_private_withdrawal_keeps_personal_notes_files_and_hides_new_place_data(setup):
    app,author=setup;register(author);p=create(author);publish(app,author,p['id'])
    visitor=TestClient(app,headers={'Origin':ORIGIN});register(visitor,'visitor@example.com')
    note=visitor.post('/api/places/'+p['id']+'/notes',json={'body':'My visit','shared':True}).json()
    attachment=visitor.post('/api/places/'+p['id']+'/files',content=b'own map',headers={'X-File-Name':'mine.txt'}).json()
    current=author.get('/api/places/'+p['id']).json()['place']
    assert author.put('/api/places/'+p['id'],json=doc(version=current['version'],name='New private cave name',lat=1,lng=2)).status_code==200
    journal=visitor.get('/api/journal').json()
    assert journal['notes'][0]['place_name']=='Unavailable place'
    assert 'New private cave name' not in json.dumps(journal)
    assert visitor.get('/api/files/'+attachment['id']).content==b'own map'
    assert visitor.put('/api/notes/'+note['id'],json={'body':'Do not share','shared':True,'version':1}).status_code==422
    assert author.delete('/api/places/'+p['id']).json()['archived']
    assert visitor.get('/api/files/'+attachment['id']).content==b'own map'


def test_removed_seed_is_archived_and_not_restored_after_restart(setup,tmp_path):
    app,c=setup;promote(app,register(c)['id'])
    assert c.delete('/api/places/mammoth-cave').json()['archived']
    assert c.get('/api/places/mammoth-cave').status_code==404
    restarted=create_app(tmp_path,ORIGIN)
    assert restarted.state.store.get_place('mammoth-cave',{'id':'','role':'admin'}) is None
    with restarted.state.store.connect() as db:
        assert db.execute("SELECT status FROM places WHERE id='mammoth-cave'").fetchone()['status']=='archived'
    assert len(TestClient(restarted).get('/api/places').json()['places'])==5


def test_legacy_note_migration_preserves_notes_and_seed_removals(setup,tmp_path):
    app,c=setup;register(c)
    n=c.post('/api/places/mammoth-cave/notes',json={'body':'Existing note'}).json()
    with app.state.store.connect() as db:
        db.execute('ALTER TABLE notes DROP COLUMN version')
        db.execute('DELETE FROM app_meta')
        db.execute("DELETE FROM places WHERE id='carlsbad-caverns'")
    migrated=create_app(tmp_path,ORIGIN)
    reader=TestClient(migrated);reader.cookies.set('terra_session',c.cookies.get('terra_session'))
    note=reader.get('/api/journal').json()['notes'][0]
    assert note['id']==n['id'] and note['version']==1
    assert reader.get('/api/places/carlsbad-caverns').status_code==404


def test_empty_existing_store_does_not_get_deleted_seeds_back(setup,tmp_path):
    app,c=setup
    with app.state.store.connect() as db:
        db.execute('DELETE FROM places')
        db.execute('DELETE FROM app_meta')
    migrated=create_app(tmp_path,ORIGIN)
    assert TestClient(migrated).get('/api/places').json()['places']==[]


def test_note_editing_is_owned_validated_and_protected_from_stale_overwrites(setup):
    app,c=setup;register(c)
    n=c.post('/api/places/mammoth-cave/notes',json={'body':'Original','shared':True}).json()
    stranger=TestClient(app,headers={'Origin':ORIGIN});promote(app,register(stranger,'reviewer@example.com')['id'])
    payload={'body':'Updated <b>literal</b>','date':'2026-10-08','shared':False,'version':1}
    assert stranger.put('/api/notes/'+n['id'],json=payload).status_code==404
    updated=c.put('/api/notes/'+n['id'],json=payload)
    assert updated.status_code==200 and updated.json()['version']==2
    assert c.put('/api/notes/'+n['id'],json=payload).status_code==409
    for changes in [{'body':''},{'date':'2039-01-01'},{'version':True}]:
        assert c.put('/api/notes/'+n['id'],json={**payload,'version':2,**changes}).status_code in {409,422}
    own=c.get('/api/journal').json()['notes'][0]
    assert own['body']==payload['body'] and own['version']==2 and own['shared']==0
    assert stranger.get('/api/places/mammoth-cave').json()['notes']==[]


def test_password_change_invalidates_previous_recovery_link(tmp_path):
    sent=[];app=create_app(tmp_path,ORIGIN,mailer=lambda email,token:sent.append(token))
    c=TestClient(app,headers={'Origin':ORIGIN});register(c)
    assert c.post('/api/forgot-password',json={'email':'alice@example.com'}).status_code==200
    assert c.post('/api/password',json={'current':'long-test-password','password':'changed-password-123'}).status_code==200
    visitor=TestClient(app,headers={'Origin':ORIGIN})
    assert visitor.post('/api/reset-password',json={'token':sent[0],'password':'unexpected-password-123'}).status_code==400
    assert visitor.post('/api/login',json={'email':'alice@example.com','password':'changed-password-123'}).status_code==200

def test_malformed_input_is_rejected_without_server_errors(setup):
    app,c=setup;register(c)
    c2=TestClient(app,headers={'Origin':ORIGIN},raise_server_exceptions=False)
    c2.cookies=c.cookies;c2.headers['X-CSRF-Token']=c.headers['X-CSRF-Token']
    raw=lambda path,data,method='post':getattr(c2,method)(path,content=data,headers={'Content-Type':'application/json'})
    # A lone surrogate would be stored and then break every later listing.
    assert raw('/api/places','{"name":"\\ud800","type":"Cave","access":"Unknown","lat":1,"lng":1}').status_code==422
    assert c2.get('/api/places').status_code==200
    assert c2.post('/api/places',json=doc(type=[])).status_code==422
    assert c2.post('/api/places',json=doc(precision={})).status_code==422
    assert raw('/api/places','{"name":"x","type":"Cave","access":"Unknown","lat":'+'9'*400+',"lng":1}').status_code==422
    place=create(c)
    assert c2.put('/api/places/'+place['id'],json=doc(version=[1])).status_code==409
    note=c2.post('/api/places/'+place['id']+'/notes',json={'body':'n'}).json()
    assert c2.put('/api/notes/'+note['id'],json={'body':'m','version':2**70}).status_code==409
    assert raw('/api/login','['*100000+']'*100000).status_code==400

def test_failed_logins_from_elsewhere_do_not_lock_out_the_owner(setup):
    app,c=setup;register(c);c.post('/api/logout')
    for i in range(10):
        stranger=TestClient(app,headers={'Origin':ORIGIN},client=('10.0.0.%d'%i,1))
        assert stranger.post('/api/login',json={'email':'alice@example.com','password':'wrong-password-x'}).status_code==401
    assert c.post('/api/login',json={'email':'alice@example.com','password':'long-test-password'}).status_code==200
