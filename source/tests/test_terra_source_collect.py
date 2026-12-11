"""Collector acceptance tests use a virtual clock and explicit public-source responses."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest


MODULE = Path(__file__).resolve().parents[1] / 'scripts' / 'terra_source_collect.py'
SPEC = importlib.util.spec_from_file_location('terra_source_collect', MODULE)
collector = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = collector
SPEC.loader.exec_module(collector)
HOST = 'https://archives.example.org'
INDEX = HOST + '/guides/index.html'
ROBOTS = HOST + '/robots.txt'


@pytest.fixture
def clock(monkeypatch):
    virtual = SimpleNamespace(now=100_000.0)

    def tick(seconds):
        virtual.now += seconds

    monkeypatch.setattr(collector, 'time', SimpleNamespace(time=lambda: virtual.now,
                                                        monotonic=lambda: virtual.now, sleep=tick))
    return virtual


def config(*seeds, deny=()):
    return {'seeds': list(seeds) or [INDEX],
            'allowed_hosts': {
                'archives.example.org': {
                    'kind': 'government', 'permission_note': 'Fixture author permits crawling and local caching.',
                    'license_note': 'Example materials. Review before publishing.',
                    'allowed_paths': ['/guides'], 'deny_paths': list(deny), 'delay_seconds': 1,
                },
            }}


def response(body='', media='text/plain', status=200, **headers):
    return collector.Response(status, {'content-type': media, **headers}, body.encode())


def feed(routes, calls):
    def load(url, size, deadline):
        calls.append(url)
        return routes[url]
    return load


def manifest(path):
    return [json.loads(line) for line in (path / 'evidence.jsonl').read_text(encoding='utf-8').splitlines()]


def test_robot_specific_allow_uses_longest_match_and_paths_are_bounded():
    robots = collector.parse_robots('''
        User-agent: *
        Disallow: /
        User-agent: TerraEvidence
        Disallow: /guides/archive/*
        Allow: /guides/archive/published$
        Disallow: /guides/secr%65t
        Disallow: /guides/blocked*part$
        Crawl-delay: 7.5
    ''')
    assert robots.allows('/guides/archive/published')
    assert not robots.allows('/guides/archive/published/previous')
    assert not robots.allows('/guides/secret')
    assert not robots.allows('/guides/blocked-middle-part')
    assert robots.allows('/guides/blocked-middle-parts')
    assert robots.delay == 7.5
    allowed, seeds = collector.config_from_json(config())
    assert seeds == [INDEX]
    assert collector.approved_url(INDEX + '#map-page', allowed) == INDEX
    for url in (
        HOST + '/guides-old/list',
        HOST + '/guides/../staff.html',
        HOST + '/guides/%2E%2E/staff.html',
        HOST + '/guides/%2fstaff.html',
        INDEX + '?page=2',
        'https://archives.example.org.evil.example/guides/a',
        'https://anyone@archives.example.org/guides/a',
    ):
        with pytest.raises(collector.Refused):
            collector.approved_url(url, allowed)


def test_public_seed_intake_resumes_without_following_unlisted_paths(tmp_path, clock):
    second = 'https://public-forum.example.net/thread'
    calls = []
    routes = {
        ROBOTS: response(status=404),
        INDEX: response('<main>Cave map <a href="/guides/index.html/child">related</a></main>', 'text/html'),
        'https://public-forum.example.net/robots.txt': response(status=404),
        second: response('Tunnel walk from the public trailhead.'),
    }
    seeds = [{'url': INDEX, 'kind': 'government'}, {'url': INDEX + '#map', 'kind': 'government'},
             {'url': second, 'kind': 'forum'}]
    requester = feed(routes, calls)
    first = collector.collect(seeds, tmp_path, 2, 40, 3, requester=requester, public_seeds=True)
    assert first['frontier'] == {'queued': 2}
    after = collector.collect(seeds, tmp_path, 10, 40, 3, requester=requester, public_seeds=True)
    assert after['frontier'] == {'done': 2}
    assert set(calls) == set(routes)
    rows = manifest(tmp_path)
    assert {row['kind'] for row in rows} == {'forum', 'government'}
    assert all(row['publication_state'] == 'unreviewed' for row in rows)


def test_related_link_campaign_resumes_only_relevant_same_host_documents(tmp_path, clock):
    cave = HOST + '/guides/cave-trip.html'
    pdf = HOST + '/guides/cave-map.pdf'
    urls = [cave, HOST + '/account/cave.html', HOST + '/guides/cavern.mp4',
            'https://external.example.org/tunnel.html', HOST + '/about']
    html = '<main>Cave sources. ' + ''.join(f'<a href="{value}">Link</a>' for value in urls)
    html += f'<a href="{HOST}/guides/extra-cave.html" rel="nofollow external">Skip</a></main>'
    calls = []
    request = feed({ROBOTS: response('User-agent: *\nDisallow: /guides/cave-map.pdf'),
                    INDEX: response(html, 'text/html'),
                    cave: response(f'<main>Cave reports. <a href="{pdf}">Report</a></main>', 'text/html')}, calls)
    seeds = [{'url': INDEX}]
    start = collector.collect(seeds, tmp_path, 2, 30, 3, requester=request, public_seeds=True,
                              discover_links=True)
    assert start['frontier'] == {'done': 1, 'queued': 1}
    finish = collector.collect(seeds, tmp_path, 9, 30, 3, requester=request, public_seeds=True,
                               discover_links=True)
    assert finish['frontier'] == {'done': 2, 'skipped': 1}
    assert calls == [ROBOTS, INDEX, cave]
    assert set(item['url'] for item in manifest(tmp_path)) == {INDEX, cave}
    with pytest.raises(collector.Refused, match='separate state folder'):
        collector.collect(seeds, tmp_path, 3, 10, 1, requester=request, public_seeds=True)


def test_resumes_frontier_discards_unapproved_links_and_produces_private_evidence(tmp_path, clock):
    accepted = HOST + '/guides/metadata.txt'
    noindex = HOST + '/guides/noindex.html'
    blocked = HOST + '/guides/blocked.html'
    denied = HOST + '/guides/denied.html'
    unapproved = 'https://elsewhere.example/overview'
    index_html = f'''
      <title>Karst archive</title><main><p>Public tunnel mapping notes.</p>
      <script>Secret cave text in script</script>
      <a href="{accepted}">Report</a><a href="{noindex}">Private by policy</a>
      <a href="{blocked}">Blocked</a><a href="{denied}">Denied</a><a href="{unapproved}">External</a></main>
    '''
    calls = []
    client = feed({
        ROBOTS: response('User-agent: *\nDisallow: /guides/blocked.html\nCrawl-delay: 2'),
        INDEX: response(index_html, 'text/html'),
        accepted: response('Visitor guide links to a historical cavern survey.'),
        noindex: response('<meta name="robots" content="noindex"><p>Cave pin.</p>', 'text/html'),
    }, calls)
    policy = config(deny=('/guides/denied.html',))
    start = collector.collect(policy, tmp_path, 2, 30, 1, requester=client)
    assert start['frontier'] == {'done': 1, 'queued': 3}
    assert calls == [ROBOTS, INDEX]
    after = collector.collect(policy, tmp_path, 10, 30, 1, requester=client)
    assert after['frontier'] == {'done': 2, 'skipped': 2}
    assert calls == [ROBOTS, INDEX, accepted, noindex]
    sources = manifest(tmp_path)
    assert [entry['url'] for entry in sources] == [INDEX, accepted]
    assert sources[0]['excerpt'] == 'Public tunnel mapping notes.'
    assert sources[1]['discovered_from'] == INDEX
    for source in sources:
        assert source['kind'] == 'government'
        assert source['publication_state'] == 'unreviewed'
        assert not {'lat', 'lon', 'coordinates', 'radius_m'} & source.keys()
        assert (tmp_path / source['cache_path']).is_file()
    assert all('Secret cave' not in json.dumps(row) for row in sources)


def test_robots_fail_closed_and_redirect_requires_new_hosts_permission(tmp_path, clock):
    denied, redirect = HOST + '/guides/denied', HOST + '/guides/redirect'
    calls = []
    blocked = feed({ROBOTS: response(status=403)}, calls)
    result = collector.collect(config(denied), tmp_path / 'denied', 10, 10, 1, requester=blocked)
    assert result['evidence_records'] == 0 and calls == [ROBOTS]
    allowed = feed({
        ROBOTS: response(status=404),
        redirect: response(status=302, location='https://unreviewed.example/collection'),
    }, calls)
    result = collector.collect(config(redirect), tmp_path / 'redirected', 10, 10, 1, requester=allowed)
    assert result['evidence_records'] == 0
    assert calls == [ROBOTS, ROBOTS, redirect]


def test_respects_rate_limit_and_retries_in_a_later_run(tmp_path, clock):
    calls = []
    client = feed({ROBOTS: response(status=404),
                   INDEX: response(status=429, **{'retry-after': '60'})}, calls)
    result = collector.collect(config(), tmp_path, 5, 10, 0, requester=client)
    assert result['frontier'] == {'queued': 1}
    assert calls == [ROBOTS, INDEX]
    assert collector.collect(config(), tmp_path, 5, 1, 0, requester=client)['requests_this_run'] == 0
    clock.now += 70
    client = feed({INDEX: response('Cavern reports and map references followed.')}, calls)
    result = collector.collect(config(), tmp_path, 5, 10, 0, requester=client)
    assert result['evidence_records'] == 1
    assert calls == [ROBOTS, INDEX, INDEX]


def test_prune_revoked_path_keeps_shared_blob_needed_by_remaining_evidence(tmp_path, clock):
    second = HOST + '/guides/other.html'
    called = []
    recorded = response('Cave source reference.')
    get = feed({ROBOTS: response(status=404), INDEX: recorded, second: recorded}, called)
    collector.collect(config(INDEX, second), tmp_path, 10, 20, 0, requester=get)
    assert len(list((tmp_path / 'cache').glob('*.blob'))) == 1
    updated = config(second, deny=('/guides/index.html',))
    result = collector.collect(updated, tmp_path, 10, 20, 0, requester=get, prune=True)
    assert result['out_of_scope_records_pruned'] == 1
    assert [row['url'] for row in manifest(tmp_path)] == [second]
    assert len(list((tmp_path / 'cache').glob('*.blob'))) == 1
    with sqlite3.connect(tmp_path / 'collector.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM evidence').fetchone() == (1,)


def test_mislabeled_pdf_and_noarchive_are_never_retained(tmp_path, clock):
    pdf = HOST + '/guides/label.pdf'
    nostore = HOST + '/guides/nostore.html'
    called = []
    get = feed({ROBOTS: response(status=404), INDEX: response('Cave data', **{'x-robots-tag': 'noarchive'}),
                nostore: response('Cave data', **{'cache-control': 'private, no-store'}),
                pdf: response('Not a PDF', 'application/pdf')}, called)
    result = collector.collect(config(INDEX, pdf, nostore), tmp_path, 20, 25, 0, requester=get)
    assert result['frontier'] == {'skipped': 3} and manifest(tmp_path) == []
    assert not list((tmp_path / 'cache').iterdir())


def test_public_socket_rejects_non_routable_dns_answers(monkeypatch):
    answers = [(collector.socket.AF_INET, collector.socket.SOCK_STREAM, 0, '', ('127.0.0.1', 443))]
    monkeypatch.setattr(collector.socket, 'getaddrinfo', lambda *args, **kwargs: answers)
    with pytest.raises(collector.Refused, match='outside the public internet'):
        collector.dial_public('archives.example.org', 443, 2)


def test_pdf_text_has_a_page_locator_and_no_map_position(tmp_path):
    pypdf = pytest.importorskip('pypdf', reason='Optional pypdf dependency for PDF text extraction')
    import io

    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    pdf_url = HOST + '/guides/cave-inventory.pdf'
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=600, height=800)
    page = writer.add_blank_page(width=600, height=800)
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): DictionaryObject({
            NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        })}),
    })
    contents = DecodedStreamObject()
    contents.set_data(b'BT /F1 12 Tf 72 700 Td (Synthetic cavern inventory with uncertain map reference.) Tj ET')
    page.replace_contents(contents)
    bytes_out = io.BytesIO()
    writer.write(bytes_out)
    responses = {ROBOTS: response(status=404), pdf_url: collector.Response(
        200, {'content-type': 'application/pdf'}, bytes_out.getvalue(),
    )}
    result = collector.collect(config(pdf_url), tmp_path, 2, 25, 0, requester=feed(responses, []))
    assert result['evidence_records'] == 1
    row = manifest(tmp_path)[0]
    assert row['locator'] == 'Page 2'
    assert row['excerpt'] == 'Synthetic cavern inventory with uncertain map reference.'
    assert not {'lat', 'lon', 'coordinates', 'radius_m'} & row.keys()


def test_pdf_parser_failure_preserves_original_for_manual_review(tmp_path):
    pytest.importorskip('pypdf', reason='Optional pypdf dependency for PDF text extraction')
    pdf_url = HOST + '/guides/unreadable.pdf'
    body = b'%PDF-1.7\nThis PDF cannot be parsed.'
    responses = {ROBOTS: response(status=404), pdf_url: collector.Response(
        200, {'content-type': 'application/pdf'}, body,
    )}
    collector.collect(config(pdf_url), tmp_path, 2, 25, 0, requester=feed(responses, []))
    row = manifest(tmp_path)[0]
    assert row['hints'] == []
    assert 'Open the original PDF to review' in row['extraction_note']
    assert (tmp_path / row['cache_path']).read_bytes() == body


def test_hint_selection_keeps_a_late_landmark_distance_after_generic_mentions():
    body = '\n'.join([f'Cave program detail {index}' for index in range(12)] +
                     ['Distance from visitor center: 524 foot walk.'])
    top = collector.extract_hints(body, 'Page text')
    assert len(top) == 8
    assert top[0]['excerpt'] == 'Distance from visitor center: 524 foot walk.'
