"""Sales and onboarding workflow through the real app API.

Every person and request below is a fictional test fixture, not a customer.
"""
import hashlib
import json
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import create_app
from marketing import SCHEMA as MARKETING_SCHEMA
from sales import CAMPAIGNS, NO_MONEY
from store import Store, password_hash

ORIGIN = 'http://127.0.0.1:8814'
PASSWORD = 'fixture-password-123'
USE_CASE = 'Set up a private trip notebook for public show caves'

def make_app(path, demo=False):
    # The real hook: sales registers only on an explicit flag, demo only on loopback.
    return create_app(path, ORIGIN, sales_enabled=True, sales_demo=demo)

def browser(app, **options):
    options.setdefault('headers', {'Origin': ORIGIN})
    return TestClient(app, base_url=ORIGIN, raise_server_exceptions=False, **options)

def ok(response):
    assert response.status_code == 200, response.text
    return response.json()

def signed_in(c, response):
    c.headers['X-CSRF-Token'] = ok(response)['csrf']
    return c

def person(app, email, admin=False):
    c = browser(app)
    signed_in(c, c.post('/api/register', json={'name': email.split('@')[0].title(), 'email': email, 'password': PASSWORD}))
    if admin:
        with app.state.store.connect() as db: db.execute("UPDATE users SET role='admin' WHERE email=?", (email,))
    return c

def login(app, email):
    c = browser(app)
    return signed_in(c, c.post('/api/login', json={'email': email, 'password': PASSWORD}))

def people(app):
    return app, person(app, 'ops@example.test', admin=True), person(app, 'river@example.test'), person(app, 'kestrel@example.test')

@pytest.fixture
def normal(tmp_path): return people(make_app(tmp_path))

@pytest.fixture
def demo(tmp_path): return people(make_app(tmp_path, demo=True))

def ask(c, key, use_case=USE_CASE, **extra):
    return c.post('/api/sales/inquiries', json={'use_case': use_case, 'request_key': key, **extra})

def act(c, d, action, **fields):
    return c.post(f"/api/sales/deals/{d['id']}/{action}", json={'version': d['version'], 'proposal_revision': d['proposal_revision'], **fields})

def get(c, d): return ok(c.get('/api/sales/deals/' + d['id']))

def expire(app, d):
    with app.state.store.connect() as db: db.execute('UPDATE sales_deals SET expires=? WHERE id=?', (time.time() - 1, d['id']))

def add_note(c, text, shared=False):
    place = ok(c.get('/api/places'))['places'][0]['id']
    return ok(c.post(f'/api/places/{place}/notes', json={'body': text, 'shared': shared}))['id']

def onboarded(ops, cust, key):
    d = ok(act(ops, ok(ask(cust, key)), 'propose', scope='In-app walkthrough of places and private notes'))
    return ok(act(cust, ok(act(cust, d, 'accept')), 'onboard'))

def totals(ops): return ok(ops.get('/api/studio/summary'))['totals']

def test_free_setup_journey_from_inquiry_to_support(normal):
    app, ops, cust, other = normal
    d = ok(ask(cust, 'grotto-1', use_case='Keep a private log of public show cave visits for our grotto'))
    assert (d['offer'], d['test'], d['mode'], d['payment_provider'], d['real_revenue_cents'], d['cents']) == ('free_beta', False, 'FREE BETA', 'none', 0, None)
    assert 'customer' not in d and 'lead_id' not in d
    seen = get(ops, d)
    assert list(seen)[:2] == ['customer', 'inquiry']
    assert seen['customer']['email'] == 'river@example.test' and seen['inquiry'].startswith('Keep a private log')
    assert act(ops, seen, 'propose', scope='Free setup', cents=1900).status_code == 422
    d = ok(act(ops, seen, 'propose', scope='One in-app walkthrough of places, notes and files'))
    assert d['cents'] == 0 and d['proposal_revision'] == 1 and d['expires_at'] and d['price'].startswith('Free')
    assert act(cust, d, 'payment', outcome='success', request_key='p', proposal_revision=1).status_code == 403
    d = ok(act(cust, ok(act(cust, d, 'accept')), 'onboard'))
    assert d['state'] == 'onboarding'
    assert act(cust, d, 'fulfill').status_code == 409
    note = add_note(cust, 'Entrance gate shuts at 4pm; ask at the visitor centre')
    d = ok(act(cust, d, 'fulfill'))
    assert d['state'] == 'fulfilled' and d['fulfillment']['note_id'] == note
    d = ok(act(cust, d, 'support', request_key='s1', message='How do I attach a GPX track?'))
    seen = ok(act(ops, d, 'resolve', ticket_id=d['tickets'][0]['id'], reply='Open the place, choose Files, then the .gpx file.'))
    assert 'Entrance gate' not in json.dumps(seen) and 'note_id' not in seen['fulfillment']
    mine = get(cust, d)
    assert mine['tickets'][0]['state'] == 'resolved' and mine['tickets'][0]['reply'].startswith('Open the place')
    assert mine['real_revenue_cents'] == 0
    # The fixture's free request counts as a response in the free setup campaign, never as revenue.
    assert totals(ops)['real']['responses'] == 1 and totals(ops)['test']['responses'] == 0

def test_ordinary_app_refuses_test_offer_and_marks_operator_rehearsal(normal):
    app, ops, cust, other = normal
    config = ok(browser(app).get('/api/sales/config'))
    assert config['demo'] is False and config['default_offer'] == 'free_beta'
    assert [o['id'] for o in config['offers']] == ['free_beta'] and config['payment_provider'] == 'none'
    assert config['real_revenue_cents'] == 0 and config['sends_messages'] is False
    for offer in ('class_test', 'free beta', ['free_beta'], None):
        assert ask(cust, 'x', offer=offer).status_code == 422, offer
    rehearsal = ok(ask(ops, 'rehearsal'))
    assert rehearsal['test'] is True and rehearsal['mode'] == 'TEST ONLY' and rehearsal['offer'] == 'free_beta'
    assert totals(ops)['real']['responses'] == 0 and totals(ops)['test']['responses'] == 1

def test_class_offer_decline_then_new_attempt_succeeds_once(demo):
    app, ops, cust, other = demo
    config = ok(browser(app).get('/api/sales/config'))
    assert config['demo'] is True and config['default_offer'] == 'class_test' and config['payment_provider'] == NO_MONEY
    assert [o['id'] for o in config['offers']] == ['class_test', 'free_beta']
    d = ok(ask(cust, 'club-1', use_case='Rehearse buying guided setup for a fictional caving club'))
    assert d['offer'] == 'class_test' and d['test'] and d['mode'] == 'TEST ONLY'
    d = ok(act(ops, d, 'propose', scope='Fictional guided notebook setup, one session'))
    assert d['cents'] == 1900 and 'TEST ONLY USD 19.00' in d['price']
    assert act(cust, d, 'payment', outcome='success', request_key='early').status_code == 409
    d = ok(act(cust, d, 'accept'))
    first = ok(act(cust, d, 'payment', outcome='declined', request_key='A'))
    assert first['outcome'] == 'declined' and not first['replayed'] and first['deal']['state'] == 'accepted'
    again = ok(act(cust, d, 'payment', outcome='declined', request_key='A'))
    assert again['replayed'] and again['deal']['version'] == first['deal']['version']
    assert act(cust, d, 'payment', outcome='success', request_key='A').status_code == 409
    paid = ok(act(cust, first['deal'], 'payment', outcome='success', request_key='B'))
    assert paid['deal']['state'] == 'paid_test' and not paid['replayed']
    assert ok(act(cust, d, 'payment', outcome='success', request_key='B'))['replayed']
    assert act(cust, paid['deal'], 'payment', outcome='success', request_key='C').status_code == 409
    d = paid['deal']
    assert [a['outcome'] for a in d['payment_attempts']] == ['declined', 'success']
    assert [e['action'] for e in d['history']].count('test payment success') == 1
    assert d['real_revenue_cents'] == 0 and d['payment_provider'] == NO_MONEY
    assert act(cust, d, 'cancel').status_code == 409
    assert act(ops, d, 'propose', scope='Cheaper', cents=100).status_code == 409
    d = ok(act(cust, d, 'onboard'))
    add_note(cust, 'Practice note made during the class rehearsal')
    assert ok(act(cust, d, 'fulfill'))['state'] == 'fulfilled'
    assert totals(ops)['real']['responses'] == 0

def test_demo_free_rehearsal_is_still_test(demo):
    app, ops, cust, other = demo
    d = ok(ask(cust, 'free-1', offer='free_beta'))
    assert d['test'] and d['payment_provider'] == 'none'
    d = ok(act(cust, ok(act(ops, d, 'propose', scope='Free walkthrough rehearsal')), 'accept'))
    assert d['cents'] == 0
    r = act(cust, d, 'payment', outcome='success', request_key='p')
    assert r.status_code == 409 and 'no checkout' in r.json()['detail']
    assert ok(act(cust, d, 'onboard'))['state'] == 'onboarding'
    assert totals(ops)['real']['responses'] == 0 and totals(ops)['test']['responses'] == 1

def test_other_people_and_anonymous_visitors_cannot_read_or_act(normal):
    app, ops, cust, other = normal
    d = ok(ask(cust, 'private'))
    anonymous = browser(app)
    assert anonymous.get('/api/sales/deals').status_code == 401
    assert anonymous.get('/api/sales/deals/' + d['id']).status_code == 401
    assert ask(anonymous, 'anon').status_code == 401
    assert other.get('/api/sales/deals/' + d['id']).status_code == 404
    assert other.get('/api/sales/deals/not-a-deal').status_code == 404
    assert act(other, d, 'accept').status_code == 404
    assert act(other, d, 'support', request_key='x', message='hi').status_code == 404
    assert ok(other.get('/api/sales/deals'))['deals'] == []
    assert act(cust, d, 'propose', scope='Self-approved').status_code == 403
    assert act(cust, d, 'follow-up', note='x').status_code == 403
    d = ok(act(ops, d, 'propose', scope='Walkthrough'))
    assert act(ops, d, 'accept').status_code == 403
    assert act(cust, d, 'refund').status_code == 404
    no_csrf = browser(app, cookies=dict(cust.cookies))
    assert no_csrf.post(f"/api/sales/deals/{d['id']}/accept", json={'proposal_revision': 1}).status_code == 403
    elsewhere = browser(app, headers={'Origin': 'http://elsewhere.test', 'X-CSRF-Token': cust.headers['x-csrf-token']}, cookies=dict(cust.cookies))
    assert elsewhere.post(f"/api/sales/deals/{d['id']}/accept", json={'proposal_revision': 1}).status_code == 403
    assert get(cust, d)['state'] == 'proposed'
    assert not {'customer', 'lead_id', 'source'} & set(get(cust, d))

def test_inquiry_keys_replay_conflict_and_stay_per_customer(demo):
    app, ops, cust, other = demo
    first = ok(ask(cust, 'double-click'))
    assert ok(ask(cust, 'double-click'))['id'] == first['id']
    assert len(ok(cust.get('/api/sales/deals'))['deals']) == 1
    assert ask(cust, 'double-click', use_case='A different request').status_code == 409
    assert ask(cust, 'double-click', offer='free_beta').status_code == 409
    theirs = ok(ask(other, 'double-click'))
    assert theirs['id'] != first['id']
    with app.state.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM sales_deals').fetchone()[0] == 2
        assert db.execute('SELECT COUNT(*) FROM leads').fetchone()[0] == 2

def test_follow_up_draft_is_private_and_does_not_reset_the_proposal(normal):
    app, ops, cust, other = normal
    d = ok(act(ops, ok(ask(cust, 'f')), 'propose', scope='Walkthrough'))
    drafted = ok(act(ops, d, 'follow-up', note='Ask River whether Thursday suits'))
    assert drafted['version'] == d['version'] + 1 and drafted['proposal_revision'] == d['proposal_revision']
    assert drafted['history'][-1]['private'] and 'not sent' in drafted['history'][-1]['detail']
    assert act(ops, d, 'follow-up', note='Stale second draft').status_code == 409
    assert 'Thursday' not in json.dumps(get(cust, d))
    # The customer's page predates the draft, but the proposal itself is unchanged.
    assert ok(act(cust, d, 'accept'))['state'] == 'accepted'
    again = ok(act(cust, d, 'accept'))
    assert [e['action'] for e in again['history']].count('accepted') == 1

def test_reissued_same_price_proposal_needs_new_acceptance_and_new_payment_key(demo):
    app, ops, cust, other = demo
    d = ok(act(cust, ok(act(ops, ok(ask(cust, 'r')), 'propose', scope='Fictional setup')), 'accept'))
    declined = ok(act(cust, d, 'payment', outcome='declined', request_key='K'))['deal']
    expire(app, declined)
    assert 'reissue' in get(cust, declined)['next']
    assert act(cust, declined, 'payment', outcome='success', request_key='K2').status_code == 409
    reissued = ok(act(ops, declined, 'propose', scope='Fictional setup'))
    assert (reissued['proposal_revision'], reissued['state'], reissued['cents']) == (2, 'proposed', 1900)
    assert act(cust, declined, 'accept').status_code == 409
    reissued = ok(act(cust, reissued, 'accept'))
    assert act(cust, reissued, 'payment', outcome='declined', request_key='K').status_code == 409
    # Even the exact original request belongs to an earlier proposal now: no old
    # decline is shown next to the current proposal.
    r = act(cust, declined, 'payment', outcome='declined', request_key='K')
    assert r.status_code == 409 and 'earlier proposal' in r.json()['detail']
    assert len(get(cust, reissued)['payment_attempts']) == 1
    paid = ok(act(cust, reissued, 'payment', outcome='success', request_key='K3'))
    assert paid['deal']['state'] == 'paid_test'
    assert [a['proposal_revision'] for a in paid['deal']['payment_attempts']] == [1, 2]

def test_expired_records_explain_recovery_and_accepted_terms_are_frozen(normal):
    app, ops, cust, other = normal
    d = ok(act(ops, ok(ask(cust, 'e')), 'propose', scope='Walkthrough'))
    expire(app, d)
    stale = get(cust, d)
    assert stale['proposal_expired'] and 'expired' in stale['next']
    r = act(cust, stale, 'accept')
    assert r.status_code == 409 and 'expired' in r.json()['detail']
    d = ok(act(cust, ok(act(ops, stale, 'propose', scope='Walkthrough')), 'accept'))
    assert act(ops, d, 'propose', scope='Changed after acceptance').status_code == 409
    expire(app, d)
    assert act(cust, d, 'onboard').status_code == 409
    d = ok(act(ops, get(ops, d), 'propose', scope='Walkthrough, reissued'))
    assert d['state'] == 'proposed' and d['proposal_revision'] == 3
    accepted = ok(act(cust, d, 'accept'))
    ok(act(cust, accepted, 'onboard'))
    twice = ok(act(cust, accepted, 'onboard'))
    assert twice['state'] == 'onboarding' and [e['action'] for e in twice['history']].count('onboarding') == 1

def test_fulfillment_needs_a_new_nonblank_private_note_of_the_customer(normal):
    app, ops, cust, other = normal
    old = add_note(cust, 'Written before setup began')
    d = onboarded(ops, cust, 'n')
    shared = add_note(cust, 'Shared trip report', shared=True)
    theirs = add_note(other, 'Somebody else, also new')
    assert act(cust, d, 'fulfill').status_code == 409
    for note in (old, shared, theirs, 'missing-note'):
        assert act(cust, d, 'fulfill', note_id=note).status_code == 409, note
    customer_id = ok(cust.get('/api/session'))['user']['id']
    with app.state.store.connect() as db:
        place = db.execute('SELECT place_id FROM notes WHERE id=?', (old,)).fetchone()[0]
        db.execute("INSERT INTO notes(id,place_id,owner,body,shared,created) VALUES('blank-note',?,?,' \n\t',0,?)", (place, customer_id, time.time()))
    assert act(cust, d, 'fulfill', note_id='blank-note').status_code == 409
    assert act(cust, d, 'fulfill', note_id=7).status_code == 422
    fresh = add_note(cust, 'Car park fills by 10am at weekends')
    done = ok(act(cust, d, 'fulfill', note_id=fresh))
    assert done['fulfillment']['note_id'] == fresh
    assert ok(act(cust, d, 'fulfill'))['state'] == 'fulfilled'

def test_one_note_completes_only_one_request_even_when_racing(normal):
    app, ops, cust, other = normal
    first, second = onboarded(ops, cust, 'a'), onboarded(ops, cust, 'b')
    note = add_note(cust, 'Only one new note')
    twin = browser(app, headers=dict(cust.headers), cookies=dict(cust.cookies))
    with ThreadPoolExecutor(2) as pool:
        racing = [pool.submit(act, cust, first, 'fulfill'), pool.submit(act, twin, second, 'fulfill')]
        codes = sorted(f.result().status_code for f in racing)
    assert codes == [200, 409]
    with app.state.store.connect() as db:
        winner = db.execute('SELECT deal_id FROM sales_receipts WHERE note_ref=?', (note,)).fetchall()
        assert len(winner) == 1
    loser = second if winner[0][0] == first['id'] else first
    with pytest.raises(sqlite3.IntegrityError):
        with app.state.store.connect() as db:
            db.execute('INSERT INTO sales_receipts(deal_id,note_ref,created) VALUES(?,?,?)', (loser['id'], note, time.time()))

def test_customer_can_delete_the_note_after_fulfillment(normal):
    app, ops, cust, other = normal
    d = onboarded(ops, cust, 'd')
    note = add_note(cust, 'Note the customer may later delete')
    ok(act(cust, d, 'fulfill'))
    assert cust.delete('/api/notes/' + note).status_code == 200
    after = get(cust, d)
    assert after['state'] == 'fulfilled' and after['fulfillment']['verified']
    assert act(cust, onboarded(ops, cust, 'later'), 'fulfill').status_code == 409

def test_support_survives_cancellation_and_old_attempt_replay_keeps_it_cancelled(demo):
    app, ops, cust, other = demo
    d = ok(act(cust, ok(act(ops, ok(ask(cust, 'c')), 'propose', scope='Fictional setup')), 'accept'))
    declined = ok(act(cust, d, 'payment', outcome='declined', request_key='D'))['deal']
    cancelled = ok(act(cust, declined, 'cancel'))
    assert cancelled['state'] == 'cancelled'
    assert ok(act(cust, declined, 'cancel'))['state'] == 'cancelled'
    assert act(cust, cancelled, 'payment', outcome='success', request_key='fresh').status_code == 409
    assert act(cust, cancelled, 'payment', outcome='success', request_key='D').status_code == 409
    replay = ok(act(cust, cancelled, 'payment', outcome='declined', request_key='D'))
    assert replay['replayed'] and replay['outcome'] == 'declined' and replay['deal']['state'] == 'cancelled'
    assert act(cust, cancelled, 'accept').status_code == 409
    message = 'I cancelled by mistake. Can I restart?'
    asked = ok(act(cust, declined, 'support', request_key='help-1', message=message))
    assert len(ok(act(cust, declined, 'support', request_key='help-1', message=message))['tickets']) == 1
    assert act(cust, declined, 'support', request_key='help-1', message='Different text').status_code == 409
    ticket = asked['tickets'][0]['id']
    assert act(cust, asked, 'resolve', ticket_id=ticket, reply='self').status_code == 403
    assert act(ops, asked, 'resolve', ticket_id='t-unknown', reply='x').status_code == 409
    reply = 'Start a new request from the sales page.'
    ok(act(ops, asked, 'resolve', ticket_id=ticket, reply=reply))
    ok(act(ops, asked, 'resolve', ticket_id=ticket, reply=reply))
    assert act(ops, asked, 'resolve', ticket_id=ticket, reply='A different reply').status_code == 409
    mine = get(cust, d)
    assert mine['state'] == 'cancelled' and mine['tickets'][0]['reply'] == reply and mine['tickets'][0]['message'] == message

def test_class_test_leads_never_become_real_responses(demo):
    app, ops, cust, other = demo
    d = ok(ask(cust, 't'))
    assert totals(ops)['real']['responses'] == 0 and totals(ops)['test']['responses'] == 1
    lead = get(ops, d)['lead_id']
    with pytest.raises(sqlite3.IntegrityError):
        with app.state.store.connect() as db: db.execute('UPDATE leads SET is_test=0 WHERE id=?', (lead,))
    # The real Studio route must refuse with a recoverable 409 (root's marketing
    # guard); until that lands this fails with 500 from the trigger.
    r = ops.patch('/api/studio/leads/' + lead, json={'version': 1, 'is_test': False})
    assert r.status_code == 409, r.text
    assert totals(ops)['real']['responses'] == 0 and get(ops, d)['test'] is True
    # Ordinary Studio note edits on the same lead still work.
    assert ok(ops.patch('/api/studio/leads/' + lead, json={'version': 1, 'notes': 'Class rehearsal'}))['is_test'] is True

def test_unverified_email_never_links_another_response_to_an_inquiry(normal):
    app, ops, cust, other = normal
    brief = {'slug': 'club-beta', 'name': 'Club beta', 'segment': 'Caving club members', 'offer': 'Free Terra beta',
             'message': 'Find public cave sites and keep private notes.', 'cta': 'Create a free account', 'channel': 'Club newsletter', 'details': ''}
    campaign = ok(ops.post('/api/studio/campaigns', json=brief))
    ok(ops.post(f"/api/studio/campaigns/{campaign['id']}/publish", json={'version': campaign['version'], 'confirmed': True}))
    # The public form takes any address, so someone else can type River's email.
    stranger = browser(app)
    page = ok(stranger.get('/api/acquire/club-beta'))
    ok(stranger.post('/api/acquire/club-beta/interest', json={'use_case': 'Unrelated response', 'consent': True, 'name': 'Not River',
                                                              'email': 'river@example.test', 'campaign_version': page['version']}))
    d = ok(ask(cust, 'unlinked'))
    assert get(ops, d)['source'] is None and 'source' not in get(cust, d)
    assert get(ops, ok(ask(cust, 'second')))['source'] is None
    # Each record counts once, in its own campaign.
    assert totals(ops)['real']['responses'] == 3

def test_inputs_are_type_checked_and_bounded(demo):
    app, ops, cust, other = demo
    assert ask(cust, 'k', use_case='x' * 1001).status_code == 422
    assert ask(cust, '').status_code == 422
    assert cust.post('/api/sales/inquiries', json={'use_case': 'ok', 'request_key': 5}).status_code == 422
    assert cust.post('/api/sales/inquiries', content='not json', headers={'Content-Type': 'application/json'}).status_code == 400
    d = ok(ask(cust, 'k'))
    assert act(ops, d, 'propose', scope='S', version=True).status_code == 409
    for cents in (True, 19.0, '1900', 0, 100001):
        assert act(ops, d, 'propose', scope='S', cents=cents).status_code == 422, cents
    assert act(ops, d, 'propose', scope='').status_code == 422
    assert act(ops, d, 'propose', scope='s' * 1501).status_code == 422
    d = ok(act(ops, d, 'propose', scope='Fictional setup at a revised test price', cents=2500))
    assert d['cents'] == 2500 and d['test'] and 'USD 25.00' in d['price']
    d = ok(act(cust, d, 'accept'))
    assert act(cust, d, 'payment', outcome='refund', request_key='z').status_code == 422
    assert act(cust, d, 'payment', outcome='success', request_key='z', proposal_revision=True).status_code == 409
    assert act(cust, d, 'payment', outcome='success', request_key='z', cents=1900).status_code == 409
    assert ok(act(cust, d, 'payment', outcome='success', request_key='z', cents=2500))['deal']['state'] == 'paid_test'

def test_sales_needs_an_explicit_flag_and_demo_needs_loopback(tmp_path):
    plain = browser(create_app(tmp_path / 'plain', ORIGIN))
    assert plain.get('/api/sales/config').status_code == 404
    with pytest.raises(ValueError):
        create_app(tmp_path / 'public', 'https://terra.example', sales_enabled=True, sales_demo=True)
    assert ok(browser(make_app(tmp_path / 'free')).get('/api/sales/config'))['demo'] is False

LEGACY_SCHEMA = '''
CREATE TABLE sales_deals(id TEXT PRIMARY KEY, lead_id TEXT UNIQUE NOT NULL REFERENCES leads(id), customer_id TEXT NOT NULL REFERENCES users(id), state TEXT NOT NULL,
 scope TEXT NOT NULL DEFAULT '', cents INTEGER NOT NULL DEFAULT 1900, expires REAL NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE sales_events(id INTEGER PRIMARY KEY, deal_id TEXT NOT NULL REFERENCES sales_deals(id), actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE sales_attempts(deal_id TEXT NOT NULL REFERENCES sales_deals(id), request_key TEXT NOT NULL, outcome TEXT NOT NULL, fingerprint TEXT NOT NULL DEFAULT '', PRIMARY KEY(deal_id,request_key));
CREATE TABLE sales_tickets(id TEXT PRIMARY KEY, deal_id TEXT NOT NULL REFERENCES sales_deals(id), message TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'open', created REAL NOT NULL);
CREATE TABLE sales_fulfillments(deal_id TEXT PRIMARY KEY REFERENCES sales_deals(id), note_id TEXT UNIQUE NOT NULL REFERENCES notes(id));
'''

def legacy_id(user_id, key): return hashlib.sha256((user_id + '|' + key).encode()).hexdigest()[:32]

def test_prototype_database_opens_without_losing_history(tmp_path):
    store, now = Store(tmp_path), time.time()
    open_id, done_id = legacy_id('legacy-customer', 'legacy-key'), legacy_id('legacy-customer', 'done-key')
    unproven_id = legacy_id('legacy-customer', 'label-only')
    with store.connect() as db:
        db.executescript(MARKETING_SCHEMA); db.executescript(LEGACY_SCHEMA)
        place = db.execute("SELECT id FROM places WHERE status='public' LIMIT 1").fetchone()[0]
        for ident, email, role in (('legacy-customer', 'legacy@example.test', 'user'), ('legacy-ops', 'legacy-ops@example.test', 'admin')):
            db.execute('INSERT INTO users(id,email,name,password,role,created) VALUES(?,?,?,?,?,?)', (ident, email, 'Legacy ' + role, password_hash(PASSWORD), role, now))
        db.execute("INSERT INTO notes(id,place_id,owner,body,shared,created) VALUES('legacy-note',?,'legacy-customer','Prototype note',0,?)", (place, now))
        db.execute("INSERT INTO campaigns(id,slug,version,draft,created,updated) VALUES('sales-class-test','sales-class-test',1,?,?,?)", (json.dumps(CAMPAIGNS[True][1]), now, now))
        for ident, state, use_case in ((open_id, 'accepted', 'Legacy rehearsal request'), (done_id, 'fulfilled', 'Finished rehearsal'),
                                       (unproven_id, 'fulfilled', 'Marked finished without any receipt')):
            db.execute("INSERT INTO leads(id,campaign_id,campaign_version,name,email,contact_consent,use_case,feedback,is_test,created,updated) VALUES(?,'sales-class-test',1,'Legacy user','legacy@example.test',0,?,'',1,?,?)", (ident, use_case, now, now))
            db.execute("INSERT INTO sales_deals(id,lead_id,customer_id,state,scope,cents,expires,version,created,updated) VALUES(?,?,'legacy-customer',?,'Prototype scope',1900,?,4,?,?)", (ident, ident, state, now + 3600, now, now))
            db.execute("INSERT INTO sales_events(deal_id,actor,action,detail,created) VALUES(?,'legacy-ops','follow-up draft','Old draft wording [not sent]',?)", (ident, now))
        db.execute("INSERT INTO sales_attempts(deal_id,request_key,outcome) VALUES(?,'K','declined')", (open_id,))
        db.execute("INSERT INTO sales_fulfillments VALUES(?,'legacy-note')", (done_id,))
        db.execute("INSERT INTO sales_tickets(id,deal_id,message,created) VALUES('legacy-ticket',?,'Old question',?)", (done_id, now))
    app = make_app(tmp_path, demo=True)
    with store.connect() as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='sales_fulfillments'").fetchone()
        assert [tuple(r) for r in db.execute('SELECT deal_id,note_ref FROM sales_receipts')] == [(done_id, 'legacy-note')]
        assert db.execute('SELECT COUNT(*) FROM sales_events').fetchone()[0] == 3
        assert {tuple(r) for r in db.execute('SELECT offer,test,proposal_revision,version FROM sales_deals')} == {('class_test', 1, 1, 4)}
    cust, ops = login(app, 'legacy@example.test'), login(app, 'legacy-ops@example.test')
    assert 'Old draft' not in json.dumps(ok(cust.get('/api/sales/deals')))
    assert 'Old draft' in json.dumps(ok(ops.get('/api/sales/deals/' + open_id)))
    d = ok(cust.get('/api/sales/deals/' + open_id))
    assert d['payment_attempts'] == [{'outcome': 'declined', 'proposal_revision': None, 'cents': None, 'created': None, 'tracked': False}]
    r = act(cust, d, 'payment', outcome='declined', request_key='K')
    assert r.status_code == 409 and 'prototype' in r.json()['detail']
    assert ok(act(cust, d, 'payment', outcome='success', request_key='K-new'))['deal']['state'] == 'paid_test'
    assert ok(ask(cust, 'legacy-key', use_case='Legacy rehearsal request'))['id'] == open_id
    assert cust.delete('/api/notes/legacy-note').status_code == 200
    done = ok(cust.get('/api/sales/deals/' + done_id))
    assert done['state'] == 'fulfilled' and done['tickets'][0]['message'] == 'Old question'
    assert done['fulfillment'] == {'verified': True, 'receipt': True, 'created': now, 'note_id': 'legacy-note'}
    # A fulfilled label with no receipt keeps its state and history but is not verified.
    unproven = ok(cust.get('/api/sales/deals/' + unproven_id))
    assert unproven['state'] == 'fulfilled' and unproven['fulfillment'] == {'verified': False, 'receipt': False, 'created': None}
    assert [e['action'] for e in get(ops, unproven)['history']] == ['follow-up draft']
    # Opening again is a no-op.
    make_app(tmp_path, demo=True)
    with store.connect() as db: assert db.execute('SELECT COUNT(*) FROM sales_attempts').fetchone()[0] == 2
