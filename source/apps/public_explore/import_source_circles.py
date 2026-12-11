"""Import reviewed source-circle batches without touching the point catalogue.

Run against a staging copy first. Publication requires an explicit reviewed flag
and a different existing reviewer account. Existing circles are never overwritten.
"""
import argparse
import json
from pathlib import Path
import secrets
import time

from observations import MIN_PUBLIC_RADIUS, SCHEMA, parse_site
from store import Store

MAX_REVIEWED_BATCH = 5000
PRIVATE_ACCOUNT_LIMIT = 300


def import_circles(store, documents, author_email, reviewer_email=None, *, publish=False, reviewed=False, dry_run=True):
    if not isinstance(documents, list) or not documents or len(documents) > MAX_REVIEWED_BATCH:
        raise ValueError(f'Supply between one and {MAX_REVIEWED_BATCH} reviewed source circles')
    if publish and (not reviewed or not reviewer_email):
        raise ValueError('Publication needs a completed review and a separate reviewer')
    parsed = [parse_site(document) for document in documents]
    names = [document['name'].casefold() for document in parsed]
    if len(set(names)) != len(names):
        raise ValueError('The batch contains duplicate circle names')
    for document in parsed:
        if not document['sources']:
            raise ValueError('Every imported circle needs an original source')
        if publish and (document['sensitive'] or document['radius_m'] < MIN_PUBLIC_RADIUS):
            raise ValueError('Public circles need a shareable location and a radius of at least 250 metres')
    with store.connect() as db:
        db.executescript(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        author = db.execute('SELECT id,role FROM users WHERE email=?', (author_email.lower(),)).fetchone()
        if not author or author['role'] == 'deleted':
            raise ValueError('The existing source author account was not found')
        reviewer = db.execute('SELECT id,role FROM users WHERE email=?', (reviewer_email.lower(),)).fetchone() if reviewer_email else None
        if publish and (not reviewer or reviewer['role'] != 'admin' or reviewer['id'] == author['id']):
            raise ValueError('An independent existing reviewer account is required')
        existing = {}
        for row in db.execute('SELECT id,document,status FROM evidence_sites WHERE owner=?', (author['id'],)):
            old = json.loads(row['document'])
            existing[old['name'].casefold()] = {'id': row['id'], 'name': old['name'], 'status': row['status']}
        additions = [document for document in parsed if document['name'].casefold() not in existing]
        # Only the operator CLI's independently reviewed public import can exceed
        # the ordinary private-account quota. Interactive creation stays capped.
        if not publish and len(existing) + len(additions) > PRIVATE_ACCOUNT_LIMIT:
            raise ValueError('This batch would exceed the source account limit')
        result = {'dry_run': dry_run, 'reviewed': bool(reviewed), 'publish': bool(publish),
                  'candidates': len(parsed), 'new': len(additions), 'skipped_existing': len(parsed) - len(additions),
                  'inserted': []}
        if dry_run:
            return result
        now = time.time()
        for document in additions:
            identifier = secrets.token_hex(12)
            status = 'public' if publish else 'private'
            db.execute('INSERT INTO evidence_sites(id,owner,document,status,created,reviewed_by) VALUES(?,?,?,?,?,?)',
                       (identifier, author['id'], json.dumps(document), status, now,
                        reviewer['id'] if publish else None))
            result['inserted'].append({'id': identifier, 'name': document['name'], 'status': status})
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('documents', type=Path)
    parser.add_argument('--data', required=True, type=Path)
    parser.add_argument('--author', required=True)
    parser.add_argument('--reviewer')
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--reviewed', action='store_true')
    parser.add_argument('--apply', action='store_true', help='Write the batch; otherwise only validate')
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args()
    result = import_circles(Store(args.data), json.loads(args.documents.read_text(encoding='utf-8-sig')),
                            args.author, args.reviewer, publish=args.publish, reviewed=args.reviewed,
                            dry_run=not args.apply)
    if args.receipt:
        args.receipt.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
