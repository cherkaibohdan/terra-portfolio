"""Sales and onboarding: free notebook setup and support for the free beta.

A fictional USD 19 offer exists only when the server itself starts with
demo=True, for a local classroom rehearsal. Nothing here charges money, calls
a payment provider, sends mail or books an appointment. Every record made in
demo mode, and every operator's own rehearsal, is marked test and never counts
as a real response or revenue.
"""
import hashlib
import json
import secrets
import sqlite3
import time
from datetime import datetime, timezone

from fastapi import HTTPException, Request

from store import text

PROPOSAL_SECONDS = 86400
MAX_DEALS_PER_CUSTOMER = 50
MAX_TICKETS_PER_DEAL = 50
MAX_LEADS = 5000  # same ceiling as the marketing interest form
NO_MONEY = 'local simulator (no money moves)'

OFFERS = {
    'free_beta': {'label': 'Free notebook setup and support (free beta)', 'cents': 0, 'test_only': False},
    'class_test': {'label': 'Fictional USD 19 class offer (TEST ONLY, nothing is charged)', 'cents': 1900, 'test_only': True},
}
# Unpublished campaigns that hold sales leads. Drafts satisfy the Studio brief limits.
CAMPAIGNS = {
    False: ('sales-setup', {'name': 'Sales setup requests', 'segment': 'Signed-in Terra beta users', 'offer': 'Free notebook setup and support',
                            'message': 'Requests made from the app sales page.', 'cta': 'Request free setup', 'channel': 'In-app request', 'details': 'Free beta. Nothing is sold or sent.'}),
    True: ('sales-class-test', {'name': 'Sales class test', 'segment': 'Fictional class testers', 'offer': 'Free beta with separate TEST ONLY checkout',
                                'message': 'Local classroom exercise', 'cta': 'Try the test flow', 'channel': 'Local class demo', 'details': 'Nothing sent or sold'}),
}
OPERATOR_ACTIONS = {'propose', 'follow-up', 'resolve'}
CUSTOMER_ACTIONS = {'accept', 'payment', 'onboard', 'fulfill', 'support'}
# Actions that stay available on a TEST ONLY record when the server is not in demo mode.
RECORD_KEEPING = {'follow-up', 'support', 'resolve', 'cancel'}

# Base tables match the original prototype so its databases open unchanged;
# later columns are added below without rewriting existing rows.
SCHEMA = '''
CREATE TABLE IF NOT EXISTS sales_deals(
 id TEXT PRIMARY KEY, lead_id TEXT UNIQUE NOT NULL REFERENCES leads(id),
 customer_id TEXT NOT NULL REFERENCES users(id), state TEXT NOT NULL,
 scope TEXT NOT NULL DEFAULT '', cents INTEGER NOT NULL DEFAULT 1900,
 expires REAL NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1,
 created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sales_events(
 id INTEGER PRIMARY KEY, deal_id TEXT NOT NULL REFERENCES sales_deals(id),
 actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sales_attempts(
 deal_id TEXT NOT NULL REFERENCES sales_deals(id), request_key TEXT NOT NULL,
 outcome TEXT NOT NULL, PRIMARY KEY(deal_id,request_key));
CREATE TABLE IF NOT EXISTS sales_tickets(
 id TEXT PRIMARY KEY, deal_id TEXT NOT NULL REFERENCES sales_deals(id),
 message TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'open',
 created REAL NOT NULL);
-- A completion receipt, not ownership: note_ref has no foreign key, so the
-- customer can still delete their note. UNIQUE stops one note closing two deals.
CREATE TABLE IF NOT EXISTS sales_receipts(
 deal_id TEXT PRIMARY KEY REFERENCES sales_deals(id), note_ref TEXT UNIQUE NOT NULL, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sales_deal_customers ON sales_deals(customer_id);
CREATE INDEX IF NOT EXISTS sales_event_deals ON sales_events(deal_id);
'''
# (column, definition, backfill run once when the column is first added to an old table)
COLUMNS = {
    # Prototype deals were all fictional USD 19 class tests.
    'sales_deals': [('offer', "TEXT NOT NULL DEFAULT 'class_test'", None),
                    ('test', 'INTEGER NOT NULL DEFAULT 1', None),
                    ('proposal_revision', 'INTEGER NOT NULL DEFAULT 0', "UPDATE sales_deals SET proposal_revision=1 WHERE scope!=''"),
                    ('onboarding_started', 'REAL', "UPDATE sales_deals SET onboarding_started=COALESCE((SELECT MIN(created) FROM sales_events e WHERE e.deal_id=sales_deals.id AND e.action='onboarding'),updated) WHERE state IN ('onboarding','fulfilled')"),
                    ('source_lead_id', 'TEXT', None)],
    # Prototype follow-up drafts were shown to customers; hide them from now on.
    'sales_events': [('private', 'INTEGER NOT NULL DEFAULT 0', "UPDATE sales_events SET private=1 WHERE action='follow-up draft'")],
    # NULL identity marks a prototype attempt; it is kept but never replayed.
    'sales_attempts': [('proposal_revision', 'INTEGER', None), ('cents', 'INTEGER', None), ('created', 'REAL', None)],
    'sales_tickets': [('request_key', 'TEXT', None), ('resolved', 'REAL', None)],
}
TRIGGER = '''
CREATE TRIGGER IF NOT EXISTS sales_test_leads_stay_test BEFORE UPDATE OF is_test ON leads
WHEN OLD.is_test=1 AND NEW.is_test=0 AND EXISTS(SELECT 1 FROM sales_deals WHERE lead_id=OLD.id AND test=1)
BEGIN SELECT RAISE(ABORT, 'Sales test records always stay test'); END;
'''

def migrate(db):
    db.executescript(SCHEMA)
    db.execute('BEGIN IMMEDIATE')
    for table, columns in COLUMNS.items():
        present = {r['name'] for r in db.execute(f'PRAGMA table_info({table})')}
        for name, definition, backfill in columns:
            if name not in present:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
                if backfill: db.execute(backfill)
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS sales_ticket_keys ON sales_tickets(deal_id,request_key)')
    # The audit copy's sales_fulfillments referenced notes(id), which made those
    # notes undeletable. Copy every row to receipts, then drop it only if nothing was lost.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sales_fulfillments'").fetchone():
        db.execute('INSERT OR IGNORE INTO sales_receipts(deal_id,note_ref,created) SELECT f.deal_id,f.note_id,d.updated FROM sales_fulfillments f JOIN sales_deals d ON d.id=f.deal_id')
        legacy = db.execute('SELECT COUNT(*) FROM sales_fulfillments').fetchone()[0]
        copied = db.execute('SELECT COUNT(*) FROM sales_fulfillments f JOIN sales_receipts r ON r.deal_id=f.deal_id AND r.note_ref=f.note_id').fetchone()[0]
        if legacy == copied: db.execute('DROP TABLE sales_fulfillments')
    db.executescript(TRIGGER)

def iso(epoch): return datetime.fromtimestamp(epoch, timezone.utc).isoformat() if epoch else None

def price(offer, cents):
    if offer == 'free_beta': return 'Free (free beta, nothing to pay)'
    return f'TEST ONLY USD {cents // 100}.{cents % 100:02d} (fictional, nothing is charged)'

def register_sales(app, store, user, body, demo=False):
    demo = demo is True
    available = ('class_test', 'free_beta') if demo else ('free_beta',)
    default_offer = available[0]
    with store.connect() as db: migrate(db)

    def visible(db, ident, u):
        r = db.execute('SELECT * FROM sales_deals WHERE id=?', (ident,)).fetchone()
        # Other users get the same answer whether or not the record exists.
        if not r or (u['role'] != 'admin' and r['customer_id'] != u['id']): raise HTTPException(404, 'Deal not found')
        return r

    def event(db, ident, u, action, detail, private=False):
        db.execute('INSERT INTO sales_events(deal_id,actor,action,detail,private,created) VALUES(?,?,?,?,?,?)',
                   (ident, u['id'], action, detail, int(private), time.time()))

    def check_version(r, p):
        if type(p.get('version')) is not int or p['version'] != r['version']:
            raise HTTPException(409, 'This record changed. Reload before continuing.')

    def check_revision(p):
        revision = p.get('proposal_revision')
        if type(revision) is not int: raise HTTPException(409, 'Reload the current proposal before continuing.')
        return revision

    def change(db, r, state, **columns):
        sets = ''.join(f',{k}=?' for k in columns)
        db.execute(f'UPDATE sales_deals SET state=?,version=version+1,updated=?{sets} WHERE id=?', (state, time.time(), *columns.values(), r['id']))

    def next_step(r, expired):
        state, free = r['state'], r['offer'] == 'free_beta'
        if state == 'inquiry': return 'The operator prepares a proposal.'
        if state == 'proposed': return 'This proposal expired. The operator can reissue it.' if expired else 'Review and accept the current proposal.'
        if state == 'accepted':
            if expired: return 'The acceptance expired before setup started. The operator reissues the proposal and the customer accepts it again.'
            return 'Start onboarding.' if free else 'Complete the simulated test checkout. No money moves.'
        if state == 'paid_test': return 'Start onboarding.'
        if state == 'onboarding': return 'Add a new private note to a place, then confirm completion.'
        return 'Closed. Support requests stay available.'

    def view(db, r, u):
        admin = u['role'] == 'admin'
        lead = db.execute('SELECT * FROM leads WHERE id=?', (r['lead_id'],)).fetchone()
        test = bool(r['test'] or (lead and lead['is_test']))
        expired = r['state'] in ('proposed', 'accepted') and time.time() >= r['expires']
        d = {}
        # Operators see who is asking and what they asked first.
        if admin:
            customer = db.execute('SELECT id,name,email FROM users WHERE id=?', (r['customer_id'],)).fetchone()
            d['customer'] = dict(customer) if customer else None
        d['inquiry'] = lead['use_case'] if lead else ''
        d.update(id=r['id'], version=r['version'], state=r['state'], next=next_step(r, expired),
                 offer=r['offer'], offer_label=OFFERS.get(r['offer'], {}).get('label', r['offer']), test=test,
                 mode='TEST ONLY' if test else 'FREE BETA',
                 payment_provider=NO_MONEY if r['offer'] == 'class_test' else 'none', real_revenue_cents=0,
                 proposal_revision=r['proposal_revision'], scope=r['scope'], cents=r['cents'] if r['proposal_revision'] else None,
                 price=price(r['offer'], r['cents']) if r['proposal_revision'] else None,
                 expires=r['expires'] or None, expires_at=iso(r['expires']), proposal_expired=expired,
                 onboarding_started=r['onboarding_started'], created=r['created'], updated=r['updated'])
        if admin:
            d['lead_id'] = r['lead_id']
            source = r['source_lead_id'] and db.execute('SELECT l.id,l.campaign_version,l.is_test,l.created,c.slug FROM leads l JOIN campaigns c ON c.id=l.campaign_id WHERE l.id=?', (r['source_lead_id'],)).fetchone()
            d['source'] = {'lead_id': source['id'], 'campaign': source['slug'], 'campaign_version': source['campaign_version'],
                           'is_test': bool(source['is_test']), 'created': source['created']} if source else None
        events = db.execute('SELECT actor,action,detail,private,created FROM sales_events WHERE deal_id=? ORDER BY id', (r['id'],))
        d['history'] = [{'action': e['action'], 'by': 'customer' if e['actor'] == r['customer_id'] else 'operator',
                         'detail': e['detail'], 'private': bool(e['private']), 'created': e['created']}
                        for e in events if admin or not e['private']]
        d['tickets'] = [dict(t) for t in db.execute('SELECT id,message,reply,state,created,resolved FROM sales_tickets WHERE deal_id=? ORDER BY created,id', (r['id'],))]
        d['payment_attempts'] = [{**dict(a), 'tracked': a['proposal_revision'] is not None} for a in db.execute(
            'SELECT outcome,proposal_revision,cents,created FROM sales_attempts WHERE deal_id=? ORDER BY rowid', (r['id'],))]
        receipt = db.execute('SELECT note_ref,created FROM sales_receipts WHERE deal_id=?', (r['id'],)).fetchone()
        if receipt:
            d['fulfillment'] = {'verified': True, 'receipt': True, 'created': receipt['created']}
            if r['customer_id'] == u['id']: d['fulfillment']['note_id'] = receipt['note_ref']
        else:
            # A fulfilled label without a receipt (prototype history) is not evidence.
            d['fulfillment'] = {'verified': False, 'receipt': False, 'created': None} if r['state'] == 'fulfilled' else None
        return d

    @app.get('/api/sales/config')
    def config():
        return {'demo': demo, 'default_offer': default_offer,
                'offers': [{'id': k, **OFFERS[k]} for k in available],
                'simulation': ('TEST ONLY local class demo: fictional offer and simulated checkout. No real customers, charges or revenue.'
                               if demo else 'Free beta: free setup and support. No checkout or payment.'),
                'payment_provider': NO_MONEY if demo else 'none', 'real_revenue_cents': 0,
                'sends_messages': False}

    @app.get('/api/sales/deals')
    def listing(request: Request):
        u = user(request, True)
        with store.connect() as db:
            if u['role'] == 'admin': rows = db.execute('SELECT * FROM sales_deals ORDER BY created DESC LIMIT 200').fetchall()
            else: rows = db.execute('SELECT * FROM sales_deals WHERE customer_id=? ORDER BY created DESC', (u['id'],)).fetchall()
            return {'deals': [view(db, r, u) for r in rows], 'demo': demo, 'real_revenue_cents': 0}

    @app.get('/api/sales/deals/{ident}')
    def get_deal(ident: str, request: Request):
        u = user(request, True)
        with store.connect() as db: return view(db, visible(db, ident, u), u)

    @app.post('/api/sales/inquiries')
    async def inquiry(request: Request):
        u = user(request, True); p = await body(request)
        use_case = text(p.get('use_case'), 1000, True)
        key = text(p.get('request_key'), 100, True)
        offer = p.get('offer', default_offer)
        if not isinstance(offer, str) or offer not in OFFERS: raise ValueError('Unknown offer')
        if offer not in available: raise ValueError('That offer exists only in the local class demo. Terra is a free beta.')
        test = demo or u['role'] == 'admin'
        # Keys are scoped to the signed-in customer, so two people cannot collide.
        ident = hashlib.sha256((u['id'] + '|' + key).encode()).hexdigest()[:32]
        now = time.time()
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT * FROM sales_deals WHERE id=?', (ident,)).fetchone()
            if prior:
                lead = db.execute('SELECT use_case FROM leads WHERE id=?', (prior['lead_id'],)).fetchone()
                if prior['offer'] != offer or not lead or lead['use_case'] != use_case:
                    raise HTTPException(409, 'This request key was already used for a different inquiry. Start a new inquiry.')
                return view(db, prior, u)
            if db.execute('SELECT COUNT(*) FROM sales_deals WHERE customer_id=?', (u['id'],)).fetchone()[0] >= MAX_DEALS_PER_CUSTOMER:
                raise HTTPException(409, 'Maximum 50 requests per account')
            if db.execute('SELECT COUNT(*) FROM leads').fetchone()[0] >= MAX_LEADS: raise HTTPException(503, 'Not accepting requests right now')
            # No automatic link to earlier responses: emails are unverified and the
            # public form accepts any address. source_lead_id stays for old rows only.
            slug, draft = CAMPAIGNS[demo]
            campaign = db.execute('SELECT id FROM campaigns WHERE slug=?', (slug,)).fetchone()
            if campaign: campaign_id = campaign['id']
            else:
                campaign_id = secrets.token_hex(12)
                db.execute('INSERT INTO campaigns(id,slug,version,draft,created,updated) VALUES(?,?,1,?,?,?)', (campaign_id, slug, json.dumps(draft), now, now))
                db.execute('INSERT INTO campaign_history(campaign_id,version,action,actor,snapshot,created) VALUES(?,1,?,NULL,?,?)', (campaign_id, 'create', json.dumps({'draft': draft}), now))
            # users stays the authoritative customer record; the lead keeps the
            # response-count fields the Studio summary already uses.
            db.execute("INSERT INTO leads(id,campaign_id,campaign_version,name,email,contact_consent,use_case,feedback,is_test,created,updated) VALUES(?,?,1,?,?,0,?,'',?,?,?)",
                       (ident, campaign_id, '', '', use_case, int(test), now, now))
            db.execute('INSERT INTO lead_history(lead_id,action,actor,snapshot,created) VALUES(?,?,?,?,?)',
                       (ident, 'create-test' if test else 'create', u['id'], json.dumps({'status': 'inquiry', 'is_test': test, 'notes': ''}), now))
            db.execute("INSERT INTO sales_deals(id,lead_id,customer_id,state,scope,cents,expires,created,updated,offer,test,proposal_revision) VALUES(?,?,?,'inquiry','',?,0,?,?,?,?,0)",
                       (ident, ident, u['id'], OFFERS[offer]['cents'], now, now, offer, int(test)))
            event(db, ident, u, 'inquiry', 'Inquiry received in the app')
            return view(db, visible(db, ident, u), u)

    @app.post('/api/sales/deals/{ident}/{action}')
    async def transition(ident: str, action: str, request: Request):
        u = user(request, True); p = await body(request)
        if action not in OPERATOR_ACTIONS | CUSTOMER_ACTIONS | {'cancel'}: raise HTTPException(404, 'Unknown action')
        now = time.time()
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            r = visible(db, ident, u)
            if action in OPERATOR_ACTIONS and u['role'] != 'admin': raise HTTPException(403, 'Operator account required')
            if action in CUSTOMER_ACTIONS and r['customer_id'] != u['id']: raise HTTPException(403, 'The customer completes this step')
            if action == 'payment' and not demo: raise HTTPException(403, 'Terra is a free beta. There is no checkout or payment.')
            if r['offer'] != 'free_beta' and not demo and action not in RECORD_KEEPING:
                raise HTTPException(403, 'This TEST ONLY record can only continue in the local class demo.')
            free = r['offer'] == 'free_beta'
            expired = now >= r['expires']

            if action == 'propose':
                check_version(r, p)
                if r['state'] == 'accepted' and not expired: raise HTTPException(409, 'The customer accepted this proposal. It cannot change before it expires.')
                if r['state'] not in ('inquiry', 'proposed', 'accepted'): raise HTTPException(409, 'This deal can no longer receive a proposal.')
                scope = text(p.get('scope'), 1500, True)
                cents = p.get('cents', OFFERS[r['offer']]['cents'])
                if type(cents) is not int: raise ValueError('Price must be a whole number of cents')
                if free and cents != 0: raise ValueError('Free setup has no price')
                if not free and not 1 <= cents <= 100000: raise ValueError('Use a test price of 1 to 100000 cents')
                revision = r['proposal_revision'] + 1
                db.execute("UPDATE sales_deals SET scope=?,cents=?,expires=?,state='proposed',proposal_revision=?,version=version+1,updated=? WHERE id=?",
                           (scope, cents, now + PROPOSAL_SECONDS, revision, now, ident))
                event(db, ident, u, 'proposal', f'Revision {revision}: {price(r["offer"], cents)}. {scope}')

            elif action == 'follow-up':
                check_version(r, p)
                note = text(p.get('note'), 1500, True)
                event(db, ident, u, 'follow-up draft', note + ' [draft only, not sent]', private=True)
                change(db, r, r['state'])

            elif action == 'accept':
                revision = check_revision(p)
                if r['state'] == 'accepted' and revision == r['proposal_revision']: return view(db, r, u)
                if r['state'] != 'proposed': raise HTTPException(409, 'There is no open proposal to accept.')
                if revision != r['proposal_revision']: raise HTTPException(409, 'The proposal changed. Review the current version before accepting.')
                if expired: raise HTTPException(409, 'This proposal expired. The operator can reissue it.')
                change(db, r, 'accepted')
                event(db, ident, u, 'accepted', f'Customer accepted revision {revision}: {price(r["offer"], r["cents"])}')

            elif action == 'payment':
                key = text(p.get('request_key'), 100, True)
                outcome = p.get('outcome')
                if not isinstance(outcome, str) or outcome not in ('success', 'declined'): raise ValueError('Choose success or declined in the simulator')
                revision = check_revision(p)
                shown = p.get('cents')
                if shown is not None and type(shown) is not int: raise ValueError('Price must be a whole number of cents')
                # Replay is bound to the request and the current proposal revision,
                # never the row version, which the original attempt already changed.
                prior = db.execute('SELECT * FROM sales_attempts WHERE deal_id=? AND request_key=?', (ident, key)).fetchone()
                if prior:
                    if prior['proposal_revision'] is None:
                        raise HTTPException(409, 'This key belongs to an earlier prototype attempt that was not fully recorded. Start a new attempt.')
                    if prior['proposal_revision'] != r['proposal_revision']:
                        raise HTTPException(409, 'This key belongs to an earlier proposal. Reload and use a new attempt for the current proposal.')
                    if prior['outcome'] != outcome or prior['proposal_revision'] != revision or (shown is not None and shown != prior['cents']):
                        raise HTTPException(409, 'This key already belongs to a different attempt. Reload and use a new attempt.')
                    return {'outcome': prior['outcome'], 'replayed': True, 'deal': view(db, r, u)}
                if free: raise HTTPException(409, 'Free setup has no checkout.')
                if r['state'] == 'cancelled': raise HTTPException(409, 'This deal was cancelled, so checkout is closed. Open a support request if you need help.')
                if r['state'] != 'accepted': raise HTTPException(409, 'Accept the current proposal before test checkout.' if r['state'] in ('inquiry', 'proposed') else 'Test checkout is already complete.')
                if revision != r['proposal_revision']: raise HTTPException(409, 'The proposal changed. Reload and accept the current version.')
                if expired: raise HTTPException(409, 'This acceptance expired. The operator can reissue the proposal.')
                if shown is not None and shown != r['cents']: raise HTTPException(409, 'The price changed. Reload before checkout.')
                db.execute('INSERT INTO sales_attempts(deal_id,request_key,outcome,proposal_revision,cents,created) VALUES(?,?,?,?,?,?)',
                           (ident, key, outcome, revision, r['cents'], now))
                change(db, r, 'paid_test' if outcome == 'success' else 'accepted')
                event(db, ident, u, 'test payment ' + outcome, 'Local simulator. No money moved.')
                return {'outcome': outcome, 'replayed': False, 'deal': view(db, visible(db, ident, u), u)}

            elif action == 'onboard':
                if r['state'] == 'onboarding': return view(db, r, u)
                check_version(r, p)
                if free:
                    if r['state'] != 'accepted': raise HTTPException(409, 'Accept the free setup proposal first.')
                    if expired: raise HTTPException(409, 'This acceptance expired. The operator can reissue the proposal.')
                elif r['state'] != 'paid_test': raise HTTPException(409, 'Complete the simulated test checkout first.')
                change(db, r, 'onboarding', onboarding_started=now)
                event(db, ident, u, 'onboarding', 'Setup started on the existing free account. No paid entitlement exists.')

            elif action == 'fulfill':
                if r['state'] == 'fulfilled': return view(db, r, u)
                check_version(r, p)
                if r['state'] != 'onboarding': raise HTTPException(409, 'Start onboarding first.')
                note_id = p.get('note_id')
                query = ("SELECT n.id FROM notes n JOIN places pl ON pl.id=n.place_id WHERE n.owner=? AND n.shared=0 AND n.created>=?"
                         " AND LENGTH(TRIM(n.body,char(32,9,10,13)))>0 AND NOT EXISTS(SELECT 1 FROM sales_receipts s WHERE s.note_ref=n.id)")
                args = [u['id'], r['onboarding_started'] or r['updated']]
                if note_id is not None:
                    query += ' AND n.id=?'; args.append(text(note_id, 64, True))
                note = db.execute(query + ' ORDER BY n.created LIMIT 1', args).fetchone()
                if not note: raise HTTPException(409, 'Add a new private note to a place after onboarding started, then try again. Each note completes one request.')
                try: db.execute('INSERT INTO sales_receipts(deal_id,note_ref,created) VALUES(?,?,?)', (ident, note['id'], now))
                except sqlite3.IntegrityError: raise HTTPException(409, 'That note already completed another request. Add a new note.')
                change(db, r, 'fulfilled')
                event(db, ident, u, 'fulfilled', 'A new private place note was verified. Its text and place are not included in this record.')

            elif action == 'support':
                key = text(p.get('request_key'), 100, True)
                message = text(p.get('message'), 2000, True)
                ticket = 't' + hashlib.sha256((ident + '|' + key).encode()).hexdigest()[:23]
                existing = db.execute('SELECT message FROM sales_tickets WHERE id=?', (ticket,)).fetchone()
                if existing:
                    if existing['message'] != message: raise HTTPException(409, 'This request key was already used for a different message.')
                    return view(db, r, u)
                if db.execute('SELECT COUNT(*) FROM sales_tickets WHERE deal_id=?', (ident,)).fetchone()[0] >= MAX_TICKETS_PER_DEAL:
                    raise HTTPException(409, 'Maximum 50 support requests per deal')
                # Support is append-only, so it never makes the commercial record stale.
                db.execute("INSERT INTO sales_tickets(id,deal_id,message,reply,state,created,request_key) VALUES(?,?,?,'','open',?,?)", (ticket, ident, message, now, key))
                db.execute('UPDATE sales_deals SET updated=? WHERE id=?', (now, ident))
                event(db, ident, u, 'support opened', 'Customer asked for help in the app.')

            elif action == 'resolve':
                ticket = text(p.get('ticket_id'), 80, True); reply = text(p.get('reply'), 2000, True)
                if not db.execute("UPDATE sales_tickets SET reply=?,state='resolved',resolved=? WHERE id=? AND deal_id=? AND state='open'", (reply, now, ticket, ident)).rowcount:
                    done = db.execute('SELECT state,reply FROM sales_tickets WHERE id=? AND deal_id=?', (ticket, ident)).fetchone()
                    if done and done['state'] == 'resolved' and done['reply'] == reply: return view(db, r, u)
                    raise HTTPException(409, 'No matching open support request. Reload.')
                db.execute('UPDATE sales_deals SET updated=? WHERE id=?', (now, ident))
                event(db, ident, u, 'support resolved', 'Operator replied in the app. Nothing was emailed.')

            elif action == 'cancel':
                if r['state'] == 'cancelled': return view(db, r, u)
                check_version(r, p)
                if not (r['state'] in ('inquiry', 'proposed', 'accepted') or (r['state'] == 'onboarding' and free)):
                    raise HTTPException(409, 'Completed or test-paid deals cannot be cancelled here. Open a support request.')
                change(db, r, 'cancelled')
                event(db, ident, u, 'cancelled', 'Cancelled before anything was owed.')
            return view(db, visible(db, ident, u), u)
