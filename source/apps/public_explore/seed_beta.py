"""Explicit local-operator setup of the reviewed free-beta campaign.

No contacts, responses, orders or traffic are fabricated. Existing campaign
edits are never overwritten. This is an operator command, never a web route.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import time

from marketing import SCHEMA, materials
from store import Store, url


def prepare(store, origin):
    origin = url(origin).rstrip('/')
    if not origin:
        raise ValueError('Set the actual public origin first')
    slug = 'terra-beta'
    public_url = f'{origin}/join.html?campaign={slug}'
    draft = {
        'name': 'Terra beta',
        'segment': 'Cavers and people exploring publicly accessible underground sites',
        'offer': 'Cave maps and field notes',
        'message': 'Browse public cave sites. Save places and keep private notes, files and entrance maps.',
        'cta': 'Try Terra',
        'channel': 'Direct invitations to intended users',
        'details': 'Try saving a place, adding a private location and revisiting a note or file. Tell us what worked and what got in the way. Share only places and files you have permission to share.',
    }
    now = time.time()
    snapshot = {
        'version': 1, 'brief': draft, 'materials': materials(draft, public_url),
        'published_at': now, 'reviewed_by': 'Codex setup (local operator)',
    }
    with store.connect() as db:
        db.executescript(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT id FROM campaigns WHERE slug=?', (slug,)).fetchone():
            ident = secrets.token_hex(12)
            db.execute('INSERT INTO campaigns(id,slug,version,draft,published,created,updated) VALUES(?,?,1,?,?,?,?)',
                       (ident, slug, json.dumps(draft), json.dumps(snapshot), now, now))
            for action, record in [('create', {'draft': draft}), ('publish', snapshot)]:
                db.execute('INSERT INTO campaign_history(campaign_id,version,action,actor,snapshot,created) VALUES(?,1,?,NULL,?,?)',
                           (ident, action, json.dumps(record), now))
    return public_url


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--origin', default=os.environ.get('TERRA_ORIGIN'))
    args = parser.parse_args()
    if not args.origin:
        raise SystemExit('Supply --origin or TERRA_ORIGIN')
    directory = os.environ.get('TERRA_DATA', str(Path(__file__).resolve().parents[2] / 'data/private/public-explore'))
    print(prepare(Store(directory), args.origin))
