"""Accounts and permission-checked records for the public exploration app."""
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from store import Store, password_hash, password_matches, place_document, text, token_hash

STATIC = Path(__file__).parent / 'static'
MAX_FILE = 20 * 1024 * 1024
USER_QUOTA = 100 * 1024 * 1024
FILE_TYPES = {'.pdf', '.png', '.jpg', '.jpeg', '.webp', '.txt', '.csv', '.gpx', '.geojson', '.json', '.kml'}

class RateLimit:
    def __init__(self):
        self.events = defaultdict(deque)
        self.lock = threading.Lock()
    def check(self, key, limit, window=60):
        now=time.monotonic()
        with self.lock:
            if len(self.events)>10000:
                self.events={k:v for k,v in self.events.items() if v and now-v[-1]<window}
                self.events=defaultdict(deque,self.events)
            queue=self.events[key]
            while queue and now-queue[0]>window: queue.popleft()
            if len(queue)>=limit: raise HTTPException(429, 'Too many requests. Try again later.')
            queue.append(now)

async def body(request):
    chunks=[]
    size=0
    async for chunk in request.stream():
        size+=len(chunk)
        if size>512*1024: raise HTTPException(413,'Record is too large')
        chunks.append(chunk)
    try:
        value=json.loads(b''.join(chunks))
        if not isinstance(value,dict): raise ValueError()
        return value
    except (ValueError, UnicodeError, RecursionError): raise HTTPException(400,'Invalid JSON')

def valid_version(value):
    return type(value) is int and 0 < value < 2**62

def smtp_mailer(origin):
    host=os.environ.get('TERRA_SMTP_HOST')
    sender=os.environ.get('TERRA_MAIL_FROM')
    if not host or not sender: return None
    def send(email,token):
        import smtplib
        import ssl
        from email.message import EmailMessage
        message=EmailMessage()
        message['From']=sender;message['To']=email;message['Subject']='Reset your Terra password'
        message.set_content(f'Reset your password: {origin}/#/reset/{token}\n\nThis link expires in 30 minutes. If you did not request it, ignore this email.')
        port=int(os.environ.get('TERRA_SMTP_PORT','587'))
        with smtplib.SMTP(host,port,timeout=15) as connection:
            connection.starttls(context=ssl.create_default_context())
            if os.environ.get('TERRA_SMTP_USER'): connection.login(os.environ['TERRA_SMTP_USER'],os.environ['TERRA_SMTP_PASSWORD'])
            connection.send_message(message)
    return send
def create_app(directory=None, origin=None, mailer=None, sales_enabled=False, sales_demo=False,
               raw_evidence_enabled=False, observations_enabled=False):
    store=Store(directory or os.environ.get('TERRA_DATA',str(Path(__file__).resolve().parents[2]/'data/private/public-explore')))
    allowed_origin=(origin or os.environ.get('TERRA_ORIGIN','http://127.0.0.1:8781')).rstrip('/')
    if sales_demo:
        from urllib.parse import urlsplit
        if urlsplit(allowed_origin).hostname not in {'127.0.0.1','localhost','::1'}:
            raise ValueError('The disposable sales demo must use a loopback origin')
    secure=allowed_origin.startswith('https://')
    app=FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store=store
    rate=RateLimit()
    app.state.send_reset=mailer or smtp_mailer(allowed_origin)

    @app.middleware('http')
    async def security(request, call_next):
        try:
            if sales_demo and request.headers.get('host','').lower()!=urlsplit(allowed_origin).netloc.lower():
                raise HTTPException(403,'The class exercise is available only at its local address')
            if request.method not in {'GET','HEAD','OPTIONS'}:
                if request.headers.get('origin')!=allowed_origin: raise HTTPException(403,'Origin rejected')
                rate.check(('write',request.client.host if request.client else ''),120)
                public_write=request.url.path in {'/api/register','/api/login','/api/forgot-password','/api/reset-password','/api/recover-account','/api/setup-owner'} or bool(re.fullmatch(r'/api/acquire/[^/]+/(visit|interest)',request.url.path)) or (sales_demo and request.url.path=='/api/sales-demo/session')
                if not public_write:
                    user=store.session(request.cookies.get('terra_session'))
                    if not user: raise HTTPException(401,'Sign in first')
                    if not secrets.compare_digest(request.headers.get('x-csrf-token',''),user['csrf']): raise HTTPException(403,'Session check failed; reload the page')
                length=request.headers.get('content-length')
                if length and (not length.isdigit() or int(length)>MAX_FILE): raise HTTPException(413,'Maximum file size is 20 MB')
            response=await call_next(request)
        except HTTPException as exc:
            response=JSONResponse({'detail':exc.detail},status_code=exc.status_code)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='strict-origin-when-cross-origin'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://tile.openstreetmap.org https://*.tile.openstreetmap.org https://*.nationalmap.gov https://tiles.arcgis.com https://energy.virginia.gov https://*.wikimedia.org; connect-src 'self' https://*.wikipedia.org; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        response.headers['Cache-Control']='no-store' if request.url.path.startswith('/api/') else 'no-cache'
        if secure: response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.exception_handler(ValueError)
    async def invalid(request, exc): return JSONResponse({'detail':str(exc)},status_code=422)

    def user(request, required=False):
        current=store.session(request.cookies.get('terra_session'))
        if required and not current: raise HTTPException(401,'Sign in first')
        return current

    def place(place_id, request, edit=False):
        current=user(request,edit)
        record=store.get_place(place_id,current)
        if not record: raise HTTPException(404,'Place not found')
        if edit and record['owner_id']!=current['id'] and current['role']!='admin': raise HTTPException(403,'Only the owner can edit this place')
        return record,current

    def session_response(user_id):
        token,csrf=store.new_session(user_id)
        response=JSONResponse({'csrf':csrf})
        response.set_cookie('terra_session',token,max_age=7*86400,httponly=True,secure=secure,samesite='strict',path='/')
        return response

    @app.get('/api/health')
    def health():
        with store.connect() as db: db.execute('SELECT 1')
        return {'ok':True}

    @app.get('/api/session')
    def session(request:Request):
        current=user(request)
        result = {'user':{k:current[k] for k in ('id','email','name','role')} if current else None,
                  'csrf':current['csrf'] if current else None,'password_reset_available':app.state.send_reset is not None,
                  'recovery_code_available':True,
                  'recovery_code_configured':bool(current and app.state.recovery_code_configured(current['id']))}
        if observations_enabled:
            result['observations_available'] = True
        return result

    @app.post('/api/register')
    async def register(request:Request):
        payload=await body(request)
        email=text(payload.get('email'),254,True).lower()
        rate.check(('auth-ip',request.client.host),10,300)
        rate.check(('register-email',email),3,300)
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email): raise ValueError('Enter a valid email address')
        name=text(payload.get('name'),80,True)
        hashed=password_hash(payload.get('password'))
        ident=secrets.token_hex(16)
        try:
            with store.connect() as db: db.execute('INSERT INTO users(id,email,name,password,created) VALUES(?,?,?,?,?)',(ident,email,name,hashed,time.time()))
        except sqlite3.IntegrityError: raise HTTPException(409,'This email is already registered')
        return session_response(ident)

    @app.post('/api/login')
    async def login(request:Request):
        payload=await body(request)
        email=text(payload.get('email'),254,True).lower()
        rate.check(('auth-ip',request.client.host),10,300)
        # Per email and address, so strangers cannot lock an account out.
        rate.check(('login-email',email,request.client.host),10,300)
        with store.connect() as db: row=db.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
        # Do comparable password work for a missing account.
        hashed=row['password'] if row else password_hash('not-a-real-password', '0'*32)
        if not password_matches(payload.get('password'),hashed) or not row or row['role']=='deleted': raise HTTPException(401,'Email or password is incorrect')
        return session_response(row['id'])

    @app.post('/api/forgot-password')
    async def forgot_password(request:Request):
        payload=await body(request)
        email=text(payload.get('email'),254,True).lower()
        rate.check(('reset-ip',request.client.host),5,300)
        rate.check(('reset-email',email),3,900)
        if app.state.send_reset is None: raise HTTPException(503,'Password recovery is not configured')
        with store.connect() as db:
            row=db.execute("SELECT id,email FROM users WHERE email=? AND role!='deleted'",(email,)).fetchone()
            if row:
                token=secrets.token_urlsafe(32)
                db.execute('DELETE FROM reset_tokens WHERE user_id=? OR expires<?',(row['id'],time.time()))
                db.execute('INSERT INTO reset_tokens VALUES(?,?,?)',(token_hash(token),row['id'],time.time()+1800))
        if row:
            import anyio
            try: await anyio.to_thread.run_sync(app.state.send_reset,email,token)
            except Exception:
                # Same response regardless of email existence or mail-provider failure.
                with store.connect() as db: db.execute('DELETE FROM reset_tokens WHERE hash=?',(token_hash(token),))
        return {'ok':True}

    @app.post('/api/reset-password')
    async def reset_password(request:Request):
        payload=await body(request)
        rate.check(('reset-use',request.client.host),10,300)
        token=text(payload.get('token'),200,True)
        hashed=password_hash(payload.get('password'))
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT r.* FROM reset_tokens r JOIN users u ON u.id=r.user_id WHERE r.hash=? AND r.expires>? AND u.role!='deleted'",(token_hash(token),time.time())).fetchone()
            if not row: raise HTTPException(400,'Reset link is invalid or expired')
            db.execute('UPDATE users SET password=? WHERE id=?',(hashed,row['user_id']))
            db.execute('DELETE FROM reset_tokens WHERE user_id=?',(row['user_id'],))
            db.execute('DELETE FROM sessions WHERE user_id=?',(row['user_id'],))
            db.execute('DELETE FROM account_recovery WHERE user_id=?',(row['user_id'],))
        return session_response(row['user_id'])
    @app.post('/api/logout')
    def logout(request:Request):
        with store.connect() as db: db.execute('DELETE FROM sessions WHERE hash=?',(token_hash(request.cookies.get('terra_session','')),))
        response=JSONResponse({'ok':True});response.delete_cookie('terra_session',path='/');return response

    @app.post('/api/password')
    async def change_password(request:Request):
        current=user(request,True);payload=await body(request)
        if not password_matches(payload.get('current'),current['password']): raise HTTPException(401,'Current password is incorrect')
        hashed=password_hash(payload.get('password'))
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            latest=db.execute('SELECT password FROM users WHERE id=?',(current['id'],)).fetchone()
            if not latest or not secrets.compare_digest(latest['password'],current['password']):
                raise HTTPException(401,'Account changed. Sign in again before changing the password.')
            db.execute('UPDATE users SET password=? WHERE id=?',(hashed,current['id']))
            db.execute('DELETE FROM sessions WHERE user_id=?',(current['id'],))
            db.execute('DELETE FROM reset_tokens WHERE user_id=?',(current['id'],))
        return session_response(current['id'])

    @app.get('/api/places')
    def list_places(request:Request): return {'places':store.list_places(user(request))}

    @app.post('/api/places')
    async def create_place(request:Request):
        current=user(request,True);doc=place_document(await body(request));ident=secrets.token_hex(12)
        with store.connect() as db:
            count=db.execute('SELECT COUNT(*) FROM places WHERE owner=?',(current['id'],)).fetchone()[0]
            if count>=500: raise HTTPException(409,'Maximum 500 places per account')
            db.execute('INSERT INTO places(id,owner,status,document,updated) VALUES(?,?,?,?,?)',(ident,current['id'],'private',json.dumps(doc),time.time()))
            store.audit(db,current,'create',ident)
        return store.get_place(ident,current)

    @app.get('/api/places/{place_id}')
    def details(place_id:str, request:Request):
        record,current=place(place_id,request)
        with store.connect() as db:
            notes=db.execute('SELECT notes.*,users.name AS author FROM notes JOIN users ON users.id=notes.owner WHERE place_id=? AND (shared=1 OR owner=?) ORDER BY created DESC',(place_id,current['id'] if current else '')).fetchall()
            files=db.execute('SELECT * FROM files WHERE place_id=? AND (shared=1 OR owner=?) ORDER BY created DESC',(place_id,current['id'] if current else '')).fetchall()
        return {'place':record,'notes':[dict(n) for n in notes],'files':[dict(f) for f in files]}

    @app.put('/api/places/{place_id}')
    async def update_place(place_id:str, request:Request):
        record,current=place(place_id,request,True);payload=await body(request);doc=place_document(payload)
        if not valid_version(payload.get('version')): raise HTTPException(409,'Place changed. Reload before editing.')
        with store.connect() as db:
            # Editing published content hides it until reviewed again.
            cursor=db.execute("UPDATE places SET document=?,status='private',version=version+1,updated=?,review_note='' WHERE id=? AND version=?",(json.dumps(doc),time.time(),place_id,payload.get('version')))
            if cursor.rowcount!=1: raise HTTPException(409,'Place changed. Reload before editing.')
            store.audit(db,current,'edit',place_id)
        return store.get_place(place_id,current)

    @app.post('/api/places/{place_id}/submit')
    def submit(place_id:str, request:Request):
        record,current=place(place_id,request,True)
        if record['sensitive']: raise HTTPException(422,'Sensitive places must stay private')
        if not record['source_url'] or not record['permission']: raise HTTPException(422,'Add a source and publication permission before submitting')
        with store.connect() as db:
            cursor=db.execute("UPDATE places SET status='pending',review_note='',version=version+1,updated=? WHERE id=? AND version=? AND status!='archived'",(time.time(),place_id,record['version']))
            if cursor.rowcount!=1: raise HTTPException(409,'Place changed. Reload before submitting.')
            store.audit(db,current,'submit',place_id)
        return {'ok':True}

    @app.post('/api/places/{place_id}/review')
    async def review(place_id:str, request:Request):
        record,current=place(place_id,request,True);payload=await body(request)
        if current['role']!='admin': raise HTTPException(403,'Reviewer account required')
        if record['status']!='pending': raise HTTPException(409,'Place is not awaiting review')
        publish=payload.get('publish') is True
        if publish and (record['sensitive'] or not record['source_url'] or not record['permission'] or payload.get('confirmed') is not True): raise HTTPException(422,'Confirm public permission and location sensitivity before publishing')
        if not valid_version(payload.get('version')) or payload['version']!=record['version']:
            raise HTTPException(409,'Place changed since you opened it. Reload and review the current version.')
        with store.connect() as db:
            cursor=db.execute('UPDATE places SET status=?,review_note=?,version=version+1,updated=? WHERE id=? AND version=? AND status=?',('public' if publish else 'private',text(payload.get('note',''),1000),time.time(),place_id,record['version'],'pending'))
            if cursor.rowcount!=1: raise HTTPException(409,'Place changed during review. Reload before publishing.')
            store.audit(db,current,'publish' if publish else 'return',place_id)
        return {'ok':True}

    @app.delete('/api/places/{place_id}')
    def delete_place(place_id:str, request:Request):
        record,current=place(place_id,request,True)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            latest=db.execute('SELECT version FROM places WHERE id=?',(place_id,)).fetchone()
            if not latest or latest['version']!=record['version']:
                raise HTTPException(409,'Place changed. Reload before deleting.')
            others=db.execute('SELECT 1 FROM notes WHERE place_id=? AND owner!=? UNION ALL SELECT 1 FROM files WHERE place_id=? AND owner!=? LIMIT 1',(place_id,record['owner_id'] or '',place_id,record['owner_id'] or '')).fetchone()
            if record['owner_id'] is None or record['status']=='public' or others:
                # Remove the place from every catalogue without destroying other
                # people's own journal entries or attachments.
                db.execute("UPDATE places SET status='archived',version=version+1,updated=? WHERE id=?",(time.time(),place_id))
                store.audit(db,current,'archive',place_id)
                return {'ok':True,'archived':True}
            files=db.execute('SELECT id FROM files WHERE place_id=?',(place_id,)).fetchall()
            db.execute('DELETE FROM places WHERE id=?',(place_id,));store.audit(db,current,'delete',place_id)
        for f in files: (store.files/f['id']).unlink(missing_ok=True)
        return {'ok':True}

    @app.get('/api/saves')
    def saves(request:Request):
        current=user(request,True)
        with store.connect() as db: rows=db.execute('SELECT place_id FROM saves WHERE user_id=?',(current['id'],)).fetchall()
        return {'saved':[r[0] for r in rows if store.get_place(r[0],current)]}

    @app.put('/api/saves/{place_id}')
    async def save(place_id:str, request:Request):
        record,current=place(place_id,request);current=user(request,True);payload=await body(request)
        with store.connect() as db:
            if payload.get('saved') is True: db.execute('INSERT OR IGNORE INTO saves VALUES(?,?)',(current['id'],place_id))
            else: db.execute('DELETE FROM saves WHERE user_id=? AND place_id=?',(current['id'],place_id))
        return {'ok':True}

    @app.get('/api/journal')
    def journal(request:Request):
        current=user(request,True)
        with store.connect() as db:
            rows=db.execute('SELECT * FROM notes WHERE owner=? ORDER BY date DESC,created DESC',(current['id'],)).fetchall()
            files=db.execute('SELECT * FROM files WHERE owner=? ORDER BY created DESC',(current['id'],)).fetchall()
        visibility={}
        def label(row):
            if row['place_id'] not in visibility:
                visibility[row['place_id']]=store.get_place(row['place_id'],current)
            parent=visibility[row['place_id']]
            return {**dict(row),'place_name':parent['name'] if parent else 'Unavailable place','place_available':bool(parent)}
        notes=[label(r) for r in rows]
        detached_files=[label(r) for r in files if not store.get_place(r['place_id'],current)]
        return {'notes':notes,'files':detached_files}

    def note_document(payload):
        note=text(payload.get('body'),5000,True);date=text(payload.get('date',''),10)
        if date:
            from datetime import date as Date
            try: parsed=Date.fromisoformat(date)
            except ValueError: raise ValueError('Invalid visit date')
            if parsed>Date.today(): raise ValueError('Visit date cannot be in the future')
        return note,date,int(payload.get('shared') is True)

    @app.post('/api/places/{place_id}/notes')
    async def create_note(place_id:str, request:Request):
        record,current=place(place_id,request);current=user(request,True);payload=await body(request)
        note,date,shared=note_document(payload)
        ident=secrets.token_hex(12)
        with store.connect() as db:
            count=db.execute('SELECT COUNT(*) FROM notes WHERE owner=?',(current['id'],)).fetchone()[0]
            if count>=10000: raise HTTPException(409,'Maximum 10,000 notes per account')
            db.execute('INSERT INTO notes(id,place_id,owner,body,date,shared,created) VALUES(?,?,?,?,?,?,?)',(ident,place_id,current['id'],note,date,shared,time.time()))
        return {'id':ident,'version':1}

    @app.put('/api/notes/{note_id}')
    async def update_note(note_id:str, request:Request):
        current=user(request,True);payload=await body(request)
        note,date,shared=note_document(payload)
        if not valid_version(payload.get('version')): raise HTTPException(409,'Note changed. Reload before editing.')
        with store.connect() as db:
            row=db.execute('SELECT * FROM notes WHERE id=? AND owner=?',(note_id,current['id'])).fetchone()
            if not row: raise HTTPException(404,'Note not found')
            if shared and not store.get_place(row['place_id'],current): raise HTTPException(422,'This place is unavailable. Save the note privately.')
            cursor=db.execute('UPDATE notes SET body=?,date=?,shared=?,version=version+1 WHERE id=? AND owner=? AND version=?',(note,date,shared,note_id,current['id'],payload['version']))
            if cursor.rowcount!=1: raise HTTPException(409,'Note changed. Reload before editing.')
        return {'id':note_id,'version':payload['version']+1}

    @app.delete('/api/notes/{note_id}')
    def delete_note(note_id:str, request:Request):
        current=user(request,True)
        with store.connect() as db:
            row=db.execute('SELECT * FROM notes WHERE id=?',(note_id,)).fetchone()
            if not row or (row['owner']!=current['id'] and not (current['role']=='admin' and row['shared'])): raise HTTPException(404,'Note not found')
            db.execute('DELETE FROM notes WHERE id=?',(note_id,))
        return {'ok':True}

    @app.post('/api/places/{place_id}/files')
    async def upload(place_id:str, request:Request):
        record,current=place(place_id,request);current=user(request,True)
        name=text(unquote(request.headers.get('x-file-name','')),200,True)
        # Filename is metadata only. Disk paths always use a random identifier.
        if Path(name).suffix.lower() not in FILE_TYPES or '/' in name or chr(92) in name or any(ord(c)<32 for c in name): raise ValueError('Unsupported file name or type')
        shared=request.headers.get('x-file-shared')=='true'
        ident=secrets.token_hex(16);path=store.files/ident;size=0
        try:
            with path.open('xb') as output:
                async for chunk in request.stream():
                    size+=len(chunk)
                    if size>MAX_FILE: raise HTTPException(413,'Maximum file size is 20 MB')
                    output.write(chunk)
            if size==0: raise ValueError('Empty file')
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                used=store.attachment_bytes(db,current['id'])
                if used+size>USER_QUOTA: raise HTTPException(413,'Account file limit is 100 MB')
                db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?)',(ident,place_id,current['id'],name,size,int(shared),time.time()))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {'id':ident,'name':name,'size':size}

    @app.get('/api/files/{file_id}')
    def download(file_id:str, request:Request):
        current=user(request)
        with store.connect() as db: row=db.execute('SELECT * FROM files WHERE id=?',(file_id,)).fetchone()
        owner=bool(row and current and row['owner']==current['id'])
        if not row or (not owner and (not row['shared'] or not store.get_place(row['place_id'],current))): raise HTTPException(404,'File not found')
        path=store.files/row['id']
        if not path.is_file(): raise HTTPException(404,'File not found')
        return FileResponse(path,media_type='application/octet-stream',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(row['name'])})

    @app.delete('/api/files/{file_id}')
    def delete_file(file_id:str, request:Request):
        current=user(request,True)
        with store.connect() as db:
            row=db.execute('SELECT * FROM files WHERE id=?',(file_id,)).fetchone()
            if not row or (row['owner']!=current['id'] and not (current['role']=='admin' and row['shared'])): raise HTTPException(404,'File not found')
            db.execute('DELETE FROM files WHERE id=?',(file_id,))
        (store.files/file_id).unlink(missing_ok=True)
        return {'ok':True}

    @app.get('/api/export')
    def export(request:Request):
        current=user(request,True)
        with store.connect() as db:
            notes=[dict(r) for r in db.execute('SELECT * FROM notes WHERE owner=?',(current['id'],))]
            files=[dict(r) for r in db.execute('SELECT * FROM files WHERE owner=?',(current['id'],))]
            saves=[r[0] for r in db.execute('SELECT place_id FROM saves WHERE user_id=?',(current['id'],))]
            # Experimental records remain exportable after their feature is
            # disabled. Include only this account's data and original metadata.
            tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            search_areas, observations, observation_files, raw_batches = [], [], [], []
            if 'evidence_sites' in tables:
                for row in db.execute('SELECT * FROM evidence_sites WHERE owner=? ORDER BY created,id',(current['id'],)):
                    search_areas.append({**json.loads(row['document']),'id':row['id'],
                                         'status':row['status'],'created':row['created']})
                for row in db.execute('SELECT * FROM evidence_observations WHERE owner=? ORDER BY created,id',(current['id'],)):
                    observations.append({**json.loads(row['document']),'id':row['id'],'site_id':row['site_id'],
                                         'status':row['status'],'created':row['created']})
                observation_files=[dict(row) for row in db.execute(
                    'SELECT id,observation_id,name,size,shared FROM evidence_files WHERE owner=? ORDER BY id',
                    (current['id'],))]
            if 'raw_evidence_batches' in tables:
                for row in db.execute('SELECT * FROM raw_evidence_batches WHERE owner=? ORDER BY created,id',(current['id'],)):
                    sites=[]
                    for site in db.execute('SELECT * FROM raw_evidence_sites WHERE batch_id=? ORDER BY rank',(row['id'],)):
                        sites.append({**json.loads(site['evidence']),'review':site['review'],'outcome':site['outcome'],
                                      'note':site['note'],'priority':site['priority'],'version':site['version']})
                    raw_batches.append({'id':row['id'],'source':json.loads(row['source']),
                                        'created':row['created'],'sites':sites})
        return JSONResponse({'version':2,'places':[p for p in store.list_places(current) if p['owner_id']==current['id']],
                             'notes':notes,'files':files,'saved':saves,'search_areas':search_areas,
                             'observations':observations,'observation_files':observation_files,
                             'raw_evidence_batches':raw_batches},
                            headers={'Content-Disposition':'attachment; filename="terra-export.json"'})

    from bootstrap import register_bootstrap
    register_bootstrap(app,store,body,rate,allowed_origin,session_response)
    from marketing import register_marketing
    register_marketing(app,store,user,body,rate,allowed_origin)
    from leads import register_leads
    register_leads(app,store,user,body,rate,raw_evidence_enabled=raw_evidence_enabled)
    from catalog import register_catalog
    register_catalog(app,store,user,body,rate)
    if observations_enabled:
        from observations import register_observations
        register_observations(app,store,user,body,rate,MAX_FILE,USER_QUOTA,FILE_TYPES)

        @app.get('/observations.{extension}')
        def observations_asset(extension: str):
            if extension not in {'html', 'css', 'js'}:
                raise HTTPException(404, 'Not found')
            if extension == 'html':
                return RedirectResponse('/#/', status_code=307)
            return FileResponse(Path(__file__).parent / 'observation_static' / f'observations.{extension}')

    if raw_evidence_enabled:
        from raw_evidence import register_raw_evidence
        register_raw_evidence(app,store,user,body,rate)

        @app.get('/raw-evidence.{extension}')
        def raw_evidence_asset(extension: str):
            if extension not in {'html', 'css', 'js', 'json'}:
                raise HTTPException(404, 'Not found')
            return FileResponse(Path(__file__).parent / 'raw_evidence_static' / f'raw-evidence.{extension}')
    # Review-only extension. Default app behavior and navigation stay unchanged.
    if sales_enabled or sales_demo:
        from sales import register_sales
        register_sales(app,store,user,body,demo=sales_demo)
        @app.get('/sales.{extension}')
        def sales_asset(extension:str):
            if extension not in {'html','css','js'}:raise HTTPException(404,'Not found')
            return FileResponse(Path(__file__).parent/'sales_static'/('sales.'+extension))
    if sales_demo:
        @app.post('/api/sales-demo/session')
        async def exercise_session(request:Request):
            if not request.client or request.client.host not in {'127.0.0.1','::1'}:
                raise HTTPException(403,'Exercise roles are available only on this computer')
            rate.check(('exercise-session',request.client.host),60,300)
            payload=await body(request)
            ident=payload.get('role')
            if not isinstance(ident,str) or ident not in {'demo-operator','demo-customer','demo-other'}:
                raise ValueError('Choose an exercise role')
            with store.connect() as db:
                row=db.execute('SELECT id,email FROM users WHERE id=?',(ident,)).fetchone()
            if not row or row['email']!=ident+'@example.test':
                raise HTTPException(404,'Exercise accounts have not been prepared')
            return session_response(row['id'])
    from account import register_account_actions
    register_account_actions(app,store,user,body,rate,session_response)
    app.mount('/',StaticFiles(directory=STATIC,html=True),name='static')
    return app



