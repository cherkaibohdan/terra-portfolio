"""Stage an unpublished class/acquisition brief; never publish, send, or overwrite edits."""
import argparse
import json
import os
from pathlib import Path
import secrets
import time

from marketing import SCHEMA, materials
from store import Store, url

SLUG = 'terra-cavers-oct20'
BRIEF = {
    'name': 'October 20 caver beta',
    'segment': 'Adult cavers planning permitted trips who want private trip notes and files',
    'offer': 'Cave maps and field notes',
    'message': 'Save public cave sites. Keep trip notes, files and entrance sketches private.',
    'cta': 'Try the free beta',
    'channel': 'Direct invitations; prepared only, not sent',
    'details': 'Try saving a public place and adding a private note or file. If you want to try Terra on an upcoming trip, tell us the task you would use it for. A form response is not a purchase or verified trip completion.',
}
REVISED_OFFER = 'Private trip notebook — free beta'


def prepare(store, origin):
    origin = url(origin).rstrip('/')
    if not origin: raise ValueError('Supply the public origin')
    now = time.time()
    with store.connect() as db:
        db.executescript(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT id FROM campaigns WHERE slug=?', (SLUG,)).fetchone()
        if existing: return existing['id']
        ident = secrets.token_hex(12)
        db.execute('INSERT INTO campaigns(id,slug,version,draft,published,created,updated) VALUES(?,?,1,?,NULL,?,?)',
                   (ident, SLUG, json.dumps(BRIEF), now, now))
        db.execute('INSERT INTO campaign_history(campaign_id,version,action,actor,snapshot,created) VALUES(?,1,?,NULL,?,?)',
                   (ident, 'prepare-unpublished', json.dumps({'draft': BRIEF, 'materials': materials(BRIEF, origin + '/join.html?campaign=' + SLUG),
                    'purpose': 'October 20 demo and unsent acquisition experiment'}), now))
    return ident


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--origin', default=os.environ.get('TERRA_ORIGIN'))
    args = parser.parse_args()
    if not args.origin: raise SystemExit('Supply --origin or TERRA_ORIGIN')
    store = Store(os.environ.get('TERRA_DATA', str(Path(__file__).resolve().parents[2] / 'data/private/public-explore')))
    ident = prepare(store, args.origin)
    print(json.dumps({'campaign_id': ident, 'slug': SLUG, 'action': 'prepared only; existing edits preserved; nothing published or sent'}))
