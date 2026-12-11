"""Campaign briefs, reviewed landing pages and inquiry records for the free beta.

Materials are fixed text templates filled from the operator's brief, not AI output.
Nothing here sends email, buys ads, sets trackers or stores visitor IP addresses.
"""
import json
import io
import re
import secrets
import sqlite3
import time
import zipfile
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

from store import text
from creative import visual_ad
from acquisition import experiment, results as acquisition_results

SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
EMAIL = re.compile(r'[^\s@]+@[^\s@]+\.[^\s@]+')
# field: (label, limit, required, multiline)
BRIEF = {
    'name': ('Name', 120, True, False),
    'segment': ('Segment', 200, True, False),
    'offer': ('Offer', 120, True, False),
    'message': ('Message', 300, True, False),
    'cta': ('Call to action', 80, True, False),
    'channel': ('Channel', 80, True, False),
    'details': ('Extra text', 1000, False, True),
}
INTEREST_FIELDS = {'name', 'email', 'consent', 'use_case', 'feedback', 'website', 'campaign_version'}
TEMPLATE_VERSION = 1
DISCLOSURE = 'Terra is a free beta. There is no payment or order.'
MAX_CAMPAIGNS = 200
MAX_LEADS = 5000

SCHEMA = '''
CREATE TABLE IF NOT EXISTS campaigns(id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, version INTEGER NOT NULL, draft TEXT NOT NULL, published TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS campaign_history(id INTEGER PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id), version INTEGER NOT NULL, action TEXT NOT NULL, actor TEXT, snapshot TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS campaign_visits(campaign_id TEXT NOT NULL REFERENCES campaigns(id), day TEXT NOT NULL, requests INTEGER NOT NULL, PRIMARY KEY(campaign_id, day));
CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id), campaign_version INTEGER NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL, contact_consent INTEGER NOT NULL, use_case TEXT NOT NULL, feedback TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'inquiry', is_test INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS lead_history(id INTEGER PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), action TEXT NOT NULL, actor TEXT, snapshot TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS campaign_events ON campaign_history(campaign_id);
CREATE INDEX IF NOT EXISTS lead_campaigns ON leads(campaign_id);
CREATE INDEX IF NOT EXISTS lead_events ON lead_history(lead_id);
'''

def clean(value, label, limit, required=False, multiline=False):
    if value is None: value = ''
    if multiline and isinstance(value, str): value = value.replace('\r\n', '\n')
    try: value = text(value, limit, required)
    except ValueError: raise ValueError(f'{label}: {"required, " if required else ""}up to {limit} characters')
    # Single-line fields reject CR/LF so nothing can later be used as a mail header.
    if any((ord(c) < 32 and not (multiline and c == '\n')) or 127 <= ord(c) < 160 or c in '  ' for c in value):
        raise ValueError(f'{label}: remove control characters')
    return value

def brief(payload):
    return {key: clean(payload.get(key), *spec) for key, spec in BRIEF.items()}

def materials(b, url):
    """Deterministic templates. The same brief always yields the same text."""
    extra = '\n\n' + b['details'] if b['details'] else ''
    return {
        'method': 'template', 'template_version': TEMPLATE_VERSION,
        'landing': {'title': b['offer'], 'message': b['message'], 'cta': b['cta'], 'note': DISCLOSURE, 'url': url},
        'social': f"{b['offer']}: {b['message']} {b['cta']}: {url}",
        'invitation': f"Subject: {b['offer']}\n\nHi [name],\n\n{b['message']}{extra}\n\n{b['cta']}: {url}\n\n{DISCLOSURE}",
        'follow_up': f"Subject: Re: {b['offer']}\n\nHi [name],\n\nThanks for trying Terra. What did you use it for, and what got in the way?\n\n{b['cta']}: {url}\n\n{DISCLOSURE}",
        'visual_ad': visual_ad(b, url),
    }

def expected_version(payload):
    version = payload.get('version')
    if type(version) is not int: raise HTTPException(409, 'Missing version. Reload and try again.')
    return version

def register_marketing(app, store, user, body, rate, origin):
    origin = origin.rstrip('/')
    with store.connect() as db: db.executescript(SCHEMA)

    def admin(request):
        current = user(request, True)
        if current['role'] != 'admin': raise HTTPException(403, 'Admin account required')
        return current

    def client(request): return request.client.host if request.client else ''
    def public_url(slug): return f'{origin}/join.html?campaign={slug}'

    def load(db, campaign_id):
        row = db.execute('SELECT * FROM campaigns WHERE id=?', (campaign_id,)).fetchone()
        if not row: raise HTTPException(404, 'Campaign not found')
        return row

    def record(db, campaign_id, version, action, actor, snapshot):
        db.execute('INSERT INTO campaign_history(campaign_id,version,action,actor,snapshot,created) VALUES(?,?,?,?,?,?)',
                   (campaign_id, version, action, actor['id'], json.dumps(snapshot), time.time()))

    def serialize(row):
        published = json.loads(row['published']) if row['published'] else None
        return {'id': row['id'], 'slug': row['slug'], 'version': row['version'], 'draft': json.loads(row['draft']),
                'published': published, 'public_url': public_url(row['slug']),
                'draft_changed': bool(published) and published['version'] != row['version'],
                'created': row['created'], 'updated': row['updated']}

    def detail(db, row):
        result = serialize(row)
        result['draft_materials'] = materials(result['draft'], result['public_url'])
        events = db.execute('SELECT h.version,h.action,h.snapshot,h.created,u.name AS actor FROM campaign_history h LEFT JOIN users u ON u.id=h.actor WHERE campaign_id=? ORDER BY h.id DESC', (row['id'],))
        result['history'] = [{**dict(e), 'snapshot': json.loads(e['snapshot'])} for e in events]
        return result

    @app.get('/api/studio/campaigns')
    def list_campaigns(request: Request):
        admin(request)
        with store.connect() as db: rows = db.execute('SELECT * FROM campaigns ORDER BY updated DESC').fetchall()
        return {'campaigns': [serialize(r) for r in rows]}

    @app.post('/api/studio/campaigns')
    async def create_campaign(request: Request):
        current = admin(request); payload = await body(request)
        slug = payload.get('slug')
        if not isinstance(slug, str) or len(slug) > 60 or not SLUG.fullmatch(slug):
            raise ValueError('Slug: lowercase letters, numbers and single hyphens, up to 60 characters')
        draft = brief(payload); ident = secrets.token_hex(12); now = time.time()
        try:
            with store.connect() as db:
                if db.execute('SELECT COUNT(*) FROM campaigns').fetchone()[0] >= MAX_CAMPAIGNS: raise HTTPException(409, 'Maximum 200 campaigns')
                db.execute('INSERT INTO campaigns(id,slug,version,draft,created,updated) VALUES(?,?,1,?,?,?)', (ident, slug, json.dumps(draft), now, now))
                record(db, ident, 1, 'create', current, {'draft': draft})
                return detail(db, load(db, ident))
        except sqlite3.IntegrityError: raise HTTPException(409, 'This slug is already used')

    @app.get('/api/studio/campaigns/{campaign_id}')
    def get_campaign(campaign_id: str, request: Request):
        admin(request)
        with store.connect() as db: return detail(db, load(db, campaign_id))

    @app.put('/api/studio/campaigns/{campaign_id}')
    async def update_campaign(campaign_id: str, request: Request):
        current = admin(request); payload = await body(request)
        version = expected_version(payload); draft = brief(payload)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = load(db, campaign_id)
            if row['version'] != version: raise HTTPException(409, 'Campaign changed. Reload before editing.')
            if json.loads(row['draft']) == draft: return detail(db, row)
            # The published snapshot is untouched; the public page keeps showing it.
            db.execute('UPDATE campaigns SET draft=?,version=version+1,updated=? WHERE id=?', (json.dumps(draft), time.time(), campaign_id))
            record(db, campaign_id, version + 1, 'edit', current, {'draft': draft})
            return detail(db, load(db, campaign_id))

    @app.post('/api/studio/campaigns/{campaign_id}/publish')
    async def publish_campaign(campaign_id: str, request: Request):
        current = admin(request); payload = await body(request); version = expected_version(payload)
        if payload.get('confirmed') is not True: raise HTTPException(422, 'Confirm that you reviewed this version')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = load(db, campaign_id)
            if row['version'] != version: raise HTTPException(409, 'Campaign changed since you reviewed it. Reload and review again.')
            if row['published'] and json.loads(row['published'])['version'] == version:
                # Never regenerate an already reviewed snapshot after a renderer
                # update. A new public asset needs an explicit draft revision.
                return detail(db, row)
            draft = json.loads(row['draft']); now = time.time()
            snapshot = {'version': version, 'brief': draft, 'materials': materials(draft, public_url(row['slug'])), 'published_at': now, 'reviewed_by': current['name']}
            db.execute('UPDATE campaigns SET published=?,updated=? WHERE id=?', (json.dumps(snapshot), now, campaign_id))
            record(db, campaign_id, version, 'publish', current, snapshot)
            return detail(db, load(db, campaign_id))

    @app.post('/api/studio/campaigns/{campaign_id}/unpublish')
    async def unpublish_campaign(campaign_id: str, request: Request):
        current = admin(request); version = expected_version(await body(request))
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = load(db, campaign_id)
            if row['version'] != version: raise HTTPException(409, 'Campaign changed. Reload first.')
            if row['published']:
                db.execute('UPDATE campaigns SET published=NULL,updated=? WHERE id=?', (time.time(), campaign_id))
                record(db, campaign_id, version, 'unpublish', current, {})
            return detail(db, load(db, campaign_id))

    @app.get('/api/studio/campaigns/{campaign_id}/export')
    def export_campaign(campaign_id: str, request: Request):
        admin(request)
        with store.connect() as db: row = load(db, campaign_id)
        if not row['published']: raise HTTPException(409, 'Publish a reviewed version before exporting')
        published = json.loads(row['published'])
        data = {'campaign_id': row['id'], 'slug': row['slug'], 'public_url': public_url(row['slug']), **published,
                'about': 'Editable text templates filled from the reviewed brief. Not AI output.'}
        return JSONResponse(data, headers={'Content-Disposition': f'attachment; filename="campaign-{row["slug"]}-v{published["version"]}.json"'})

    @app.get('/api/studio/campaigns/{campaign_id}/visual')
    def preview_visual(campaign_id: str, request: Request, version: int, state: str = 'draft'):
        admin(request)
        with store.connect() as db: row = load(db, campaign_id)
        if state == 'draft':
            if version != row['version']: raise HTTPException(409, 'Draft changed. Reload before reviewing.')
            image = materials(json.loads(row['draft']), public_url(row['slug']))['visual_ad']
        elif state == 'published':
            snapshot = json.loads(row['published']) if row['published'] else None
            if not snapshot or snapshot['version'] != version: raise HTTPException(409, 'Published version changed. Reload first.')
            image = snapshot['materials'].get('visual_ad')
            if not image: raise HTTPException(404, 'This published version has no visual ad')
        elif state == 'history':
            image = None
            with store.connect() as db:
                records = db.execute('SELECT snapshot FROM campaign_history WHERE campaign_id=? AND version=? ORDER BY id DESC', (campaign_id, version)).fetchall()
            for record_row in records:
                image = json.loads(record_row['snapshot']).get('materials', {}).get('visual_ad')
                if image: break
            if not image: raise HTTPException(404, 'No saved visual for this version')
        else:
            raise HTTPException(422, 'Choose draft, published or history')
        return Response(image['svg'], media_type='image/svg+xml')

    @app.post('/api/studio/campaigns/{campaign_id}/review-export')
    async def review_export(campaign_id: str, request: Request, format: str = 'bundle'):
        """Freeze/export the reviewed draft without changing its public page."""
        current = admin(request); payload = await body(request); version = expected_version(payload)
        if payload.get('confirmed') is not True: raise HTTPException(422, 'Confirm that you reviewed the text and visual ad')
        if format not in {'bundle', 'svg'}: raise HTTPException(422, 'Choose bundle or svg')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = load(db, campaign_id)
            if row['version'] != version: raise HTTPException(409, 'Campaign changed since review. Reload and review again.')
            draft = json.loads(row['draft'])
            snapshot = {'campaign_id': campaign_id, 'slug': row['slug'], 'version': version,
                        'public_url': public_url(row['slug']), 'brief': draft,
                        'materials': materials(draft, public_url(row['slug'])),
                        'reviewed_at': time.time(), 'reviewed_by': current['name'],
                        'publication_action': 'none; export does not publish', 'format': format}
            plan = experiment(draft, row['slug'], public_url(row['slug']), version)
            observed = acquisition_results(db, campaign_id, row['slug'], version)
            snapshot['experiment'] = plan
            snapshot['results'] = observed
            record(db, campaign_id, version, 'review-export', current, snapshot)
        name = f'campaign-{row["slug"]}-v{version}'
        if format == 'svg':
            return Response(snapshot['materials']['visual_ad']['svg'], media_type='image/svg+xml',
                            headers={'Content-Disposition': f'attachment; filename="{name}-ad.svg"'})
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('campaign.json', json.dumps(snapshot, ensure_ascii=False, indent=2))
            bundle.writestr('ad.svg', snapshot['materials']['visual_ad']['svg'])
            bundle.writestr('copy.txt', '\n\n'.join([snapshot['materials']['social'], snapshot['materials']['invitation'], snapshot['materials']['follow_up']]))
            bundle.writestr('experiment.json', json.dumps(plan, ensure_ascii=False, indent=2))
            bundle.writestr('results.json', json.dumps(observed, ensure_ascii=False, indent=2))
            bundle.writestr('README.txt', f'Terra reviewed campaign v{version}.\nExporting does not publish or send anything.\nThe SVG and text come from the same reviewed brief.\nThe visual is an illustration, not a cave survey.\nPNG export is available in Studio.\n')
        return Response(buffer.getvalue(), media_type='application/zip',
                        headers={'Content-Disposition': f'attachment; filename="{name}-reviewed.zip"'})

    def lead_rows(db, where='', args=()):
        rows = db.execute('SELECT leads.*,campaigns.slug FROM leads JOIN campaigns ON campaigns.id=leads.campaign_id ' + where + ' ORDER BY leads.created DESC', args).fetchall()
        events = {}
        for e in db.execute('SELECT h.lead_id,h.action,h.snapshot,h.created,u.name AS actor FROM lead_history h LEFT JOIN users u ON u.id=h.actor ORDER BY h.id'):
            events.setdefault(e['lead_id'], []).append({'action': e['action'], 'actor': e['actor'], 'created': e['created'], 'snapshot': json.loads(e['snapshot'])})
        keys = ('id', 'campaign_id', 'slug', 'campaign_version', 'name', 'email', 'use_case', 'feedback', 'status', 'notes', 'version', 'created', 'updated')
        return [{**{k: r[k] for k in keys}, 'contact_consent': bool(r['contact_consent']), 'is_test': bool(r['is_test']), 'history': events.get(r['id'], [])} for r in rows]

    def lead_event(db, lead_id, action, actor, row):
        # Snapshots hold assessment state only, never contact details.
        db.execute('INSERT INTO lead_history(lead_id,action,actor,snapshot,created) VALUES(?,?,?,?,?)',
                   (lead_id, action, actor['id'] if actor else None, json.dumps({'status': row['status'], 'is_test': bool(row['is_test']), 'notes': row['notes']}), time.time()))

    @app.get('/api/studio/leads')
    def list_leads(request: Request, campaign: str = ''):
        admin(request)
        with store.connect() as db:
            return {'leads': lead_rows(db, 'WHERE leads.campaign_id=?', (campaign,)) if campaign else lead_rows(db)}

    @app.get('/api/studio/leads/export')
    def export_leads(request: Request):
        admin(request)
        with store.connect() as db: leads = lead_rows(db)
        return JSONResponse({'exported_at': time.time(), 'leads': leads}, headers={'Content-Disposition': 'attachment; filename="terra-responses.json"'})

    @app.patch('/api/studio/leads/{lead_id}')
    async def update_lead(lead_id: str, request: Request):
        current = admin(request); payload = await body(request); version = expected_version(payload)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM leads WHERE id=?', (lead_id,)).fetchone()
            if not row: raise HTTPException(404, 'Response not found')
            if row['version'] != version: raise HTTPException(409, 'Response changed. Reload before editing.')
            status = payload.get('status', row['status'])
            if status not in ('inquiry', 'qualified'): raise ValueError('Status must be inquiry or qualified')
            is_test = payload.get('is_test', bool(row['is_test']))
            if not isinstance(is_test, bool): raise ValueError('Test flag must be true or false')
            if not is_test and row['is_test']:
                sales_exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sales_deals'").fetchone()
                if sales_exists and db.execute('SELECT 1 FROM sales_deals WHERE lead_id=? AND test=1',(lead_id,)).fetchone():
                    raise HTTPException(409,'This simulated request cannot be marked as a real response.')
            notes = clean(payload.get('notes', row['notes']), 'Notes', 2000, multiline=True)
            erase = payload.get('erase_contact') is True and bool(row['name'] or row['email'])
            actions = []
            if status != row['status']: actions.append('qualify' if status == 'qualified' else 'unqualify')
            if is_test != bool(row['is_test']): actions.append('mark-test' if is_test else 'mark-real')
            if notes != row['notes']: actions.append('notes')
            if erase: actions.append('erase-contact')
            if actions:
                db.execute("UPDATE leads SET status=?,is_test=?,notes=?,name=CASE WHEN ? THEN '' ELSE name END,email=CASE WHEN ? THEN '' ELSE email END,contact_consent=CASE WHEN ? THEN 0 ELSE contact_consent END,version=version+1,updated=? WHERE id=?",
                           (status, int(is_test), notes, erase, erase, erase, time.time(), lead_id))
                lead_event(db, lead_id, ','.join(actions), current, db.execute('SELECT * FROM leads WHERE id=?', (lead_id,)).fetchone())
            return lead_rows(db, 'WHERE leads.id=?', (lead_id,))[0]

    @app.get('/api/studio/summary')
    def summary(request: Request):
        admin(request)
        empty = lambda: {'responses': 0, 'qualified': 0, 'distinct_emails': 0}
        with store.connect() as db:
            rows = db.execute('SELECT id,slug,draft,published FROM campaigns ORDER BY created').fetchall()
            visits = {r[0]: r[1] for r in db.execute('SELECT campaign_id,SUM(requests) FROM campaign_visits GROUP BY campaign_id')}
            counts = db.execute("SELECT campaign_id,is_test,COUNT(*),SUM(status='qualified'),COUNT(DISTINCT NULLIF(email,'')) FROM leads GROUP BY campaign_id,is_test").fetchall()
            totals = db.execute("SELECT is_test,COUNT(*),SUM(status='qualified'),COUNT(DISTINCT NULLIF(email,'')) FROM leads GROUP BY is_test").fetchall()
        result = {r['id']: {'id': r['id'], 'slug': r['slug'], 'name': json.loads(r['draft'])['name'],
                            'published_version': json.loads(r['published'])['version'] if r['published'] else None,
                            'page_requests': visits.get(r['id'], 0), 'real': empty(), 'test': empty()} for r in rows}
        for campaign_id, is_test, n, qualified, emails in counts:
            result[campaign_id]['test' if is_test else 'real'] = {'responses': n, 'qualified': qualified, 'distinct_emails': emails}
        total = {'page_requests': sum(visits.values()), 'real': empty(), 'test': empty()}
        for is_test, n, qualified, emails in totals:
            total['test' if is_test else 'real'] = {'responses': n, 'qualified': qualified, 'distinct_emails': emails}
        return {'campaigns': list(result.values()), 'totals': total}

    def published(db, slug):
        if len(slug) > 60 or not SLUG.fullmatch(slug): raise HTTPException(404, 'This page is not available')
        row = db.execute('SELECT id,published FROM campaigns WHERE slug=?', (slug,)).fetchone()
        if not row or not row['published']: raise HTTPException(404, 'This page is not available')
        return row['id'], json.loads(row['published'])

    @app.get('/api/acquire/{slug}')
    def acquire(slug: str):
        with store.connect() as db: _, snapshot = published(db, slug)
        landing = snapshot['materials']['landing']
        return {'slug': slug, 'version': snapshot['version'],
                'ad_url': f'/api/acquire/{slug}/ad.svg' if snapshot['materials'].get('visual_ad') else None,
                **{k: landing[k] for k in ('title', 'message', 'cta', 'note')}}

    @app.get('/api/acquire/{slug}/ad.svg')
    def published_visual(slug: str):
        with store.connect() as db: _, snapshot = published(db, slug)
        image = snapshot['materials'].get('visual_ad')
        if not image: raise HTTPException(404, 'No reviewed visual in this published version')
        return Response(image['svg'], media_type='image/svg+xml')

    @app.post('/api/acquire/{slug}/visit')
    def visit(slug: str, request: Request):
        rate.check(('acquire-visit', client(request)), 30)
        day = datetime.now(timezone.utc).date().isoformat()
        with store.connect() as db:
            campaign_id, _ = published(db, slug)
            # Aggregate daily page requests only: no IP, cookie or visitor identifier.
            db.execute('INSERT INTO campaign_visits VALUES(?,?,1) ON CONFLICT(campaign_id,day) DO UPDATE SET requests=requests+1', (campaign_id, day))
        return {'ok': True}

    @app.post('/api/acquire/{slug}/interest')
    async def interest(slug: str, request: Request):
        # A shared classroom network can put many people behind one address.
        rate.check(('acquire-interest', client(request)), 20, 600)
        payload = await body(request)
        with store.connect() as db: published(db, slug)
        if set(payload) - INTEREST_FIELDS: raise ValueError('Unexpected field')
        if payload.get('website'): return {'ok': True}  # Honeypot: pretend success, store nothing.
        shown_version = payload.get('campaign_version')
        if type(shown_version) is not int or shown_version < 1:
            raise HTTPException(409, 'Reload this page before sending your response.')
        consent = payload.get('consent') is True
        name = clean(payload.get('name'), 'Name', 80)
        email = clean(payload.get('email'), 'Email', 254).lower()
        if email and not EMAIL.fullmatch(email): raise ValueError('Enter a valid email address')
        if (name or email) and not consent: raise ValueError('Tick the consent box to leave your name or email, or clear those fields')
        use_case = clean(payload.get('use_case'), 'What would you use it for', 1000, True, True)
        feedback = clean(payload.get('feedback'), 'Feedback', 2000, multiline=True)
        rate.check(('acquire-interest-slug', slug), 200, 3600)
        current = user(request)
        # Submissions made while signed in as an operator are tests by default.
        is_test = bool(current and current['role'] == 'admin')
        ident = secrets.token_hex(12); now = time.time()
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            campaign_id, snapshot = published(db, slug)
            # A visitor may still be responding to the previous live page.
            # Retain the version they saw, but never attribute an unpublished draft.
            if shown_version != snapshot['version'] and not db.execute(
                "SELECT 1 FROM campaign_history WHERE campaign_id=? AND version=? AND action='publish' LIMIT 1",
                (campaign_id, shown_version),
            ).fetchone():
                raise HTTPException(409, 'This page changed. Reload before sending your response.')
            if db.execute('SELECT COUNT(*) FROM leads').fetchone()[0] >= MAX_LEADS: raise HTTPException(503, 'Not accepting responses right now')
            db.execute('INSERT INTO leads(id,campaign_id,campaign_version,name,email,contact_consent,use_case,feedback,is_test,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (ident, campaign_id, shown_version, name, email, int(consent and bool(name or email)), use_case, feedback, int(is_test), now, now))
            lead_event(db, ident, 'create-test' if is_test else 'create', current if is_test else None, db.execute('SELECT * FROM leads WHERE id=?', (ident,)).fetchone())
        return {'ok': True}
