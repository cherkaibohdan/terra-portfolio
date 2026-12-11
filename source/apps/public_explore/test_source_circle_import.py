"""Batch imports retain the same publication boundaries as interactive circles."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from import_source_circles import import_circles
from observations import SCHEMA
from store import Store


def circle(name='Example public visitor approach'):
    return {'name': name, 'kind': 'Cave', 'access': 'Unknown', 'lat': 38.1, 'lon': -82.2,
            'radius_m': 1000, 'uncertainty_method': 'Published approach distance plus a stated planning allowance.',
            'summary': '', 'sensitive': False,
            'sources': [{'title': 'Official visitor map', 'url': 'https://example.gov/map',
                         'kind': 'government', 'source_id': 'test-source', 'locator': 'Page 1', 'excerpt': ''}]}


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    with store.connect() as db:
        db.executescript(SCHEMA)
        for identifier, role in [('author', 'user'), ('reviewer', 'admin'), ('reader', 'user')]:
            db.execute('INSERT INTO users(id,email,name,password,role,created) VALUES(?,?,?,?,?,?)',
                       (identifier, identifier + '@example.test', identifier, 'non-login test account', role, 1))
    return store


def test_preview_then_reviewed_import_is_idempotent_and_does_not_overwrite(store):
    args = (store, [circle()], 'author@example.test', 'reviewer@example.test')
    assert import_circles(*args, publish=True, reviewed=True)['new'] == 1
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM evidence_sites').fetchone()[0] == 0
    first = import_circles(*args, publish=True, reviewed=True, dry_run=False)
    assert first['new'] == 1 and first['inserted'][0]['status'] == 'public'
    changed = circle()
    changed['radius_m'] = 2000
    second = import_circles(store, [changed], 'author@example.test', 'reviewer@example.test',
                            publish=True, reviewed=True, dry_run=False)
    assert second['new'] == 0 and second['skipped_existing'] == 1
    with store.connect() as db:
        record = db.execute('SELECT * FROM evidence_sites').fetchone()
        assert json.loads(record['document'])['radius_m'] == 1000
        assert record['owner'] == 'author' and record['reviewed_by'] == 'reviewer'


def test_publication_needs_source_and_different_reviewer_and_rejects_whole_invalid_batch(store):
    for reviewer, reviewed in [('author@example.test', True), ('reader@example.test', True), ('reviewer@example.test', False)]:
        with pytest.raises(ValueError):
            import_circles(store, [circle()], 'author@example.test', reviewer,
                           publish=True, reviewed=reviewed, dry_run=False)
    bad = circle('Bad circle')
    bad['sensitive'] = True
    with pytest.raises(ValueError):
        import_circles(store, [circle(), bad], 'author@example.test', 'reviewer@example.test',
                       publish=True, reviewed=True, dry_run=False)
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM evidence_sites').fetchone()[0] == 0


def test_normal_import_is_private_and_keeps_original_citation(store):
    result = import_circles(store, [circle()], 'author@example.test', dry_run=False)
    assert result['inserted'][0]['status'] == 'private'
    with store.connect() as db:
        record = db.execute('SELECT document FROM evidence_sites').fetchone()
        assert json.loads(record[0])['sources'][0]['source_id'] == 'test-source'


def test_large_public_inventory_needs_independent_review_and_stays_idempotent(store):
    documents = [circle(f'Inventory record {number}') for number in range(601)]
    with pytest.raises(ValueError, match='account limit'):
        import_circles(store, documents, 'author@example.test', dry_run=False)
    with pytest.raises(ValueError, match='independent'):
        import_circles(store, documents, 'author@example.test', 'reader@example.test',
                       publish=True, reviewed=True, dry_run=False)
    first = import_circles(store, documents, 'author@example.test', 'reviewer@example.test',
                           publish=True, reviewed=True, dry_run=False)
    assert first['new'] == 601
    assert len(first['inserted']) == 601
    second = import_circles(store, documents, 'author@example.test', 'reviewer@example.test',
                            publish=True, reviewed=True, dry_run=False)
    assert second['new'] == 0 and second['skipped_existing'] == 601
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM evidence_sites WHERE status='public' AND reviewed_by='reviewer'").fetchone()[0] == 601
    with pytest.raises(ValueError, match='account limit'):
        import_circles(store, [circle('Private addition')], 'author@example.test', dry_run=False)


def test_bulk_import_rejects_deleted_author_and_oversized_batch(store):
    with store.connect() as db:
        db.execute("UPDATE users SET role='deleted' WHERE id='author'")
    with pytest.raises(ValueError, match='author account'):
        import_circles(store, [circle()], 'author@example.test')
    with pytest.raises(ValueError, match='5000'):
        import_circles(store, [circle()] * 5001, 'author@example.test')
