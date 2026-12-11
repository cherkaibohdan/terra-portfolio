"""Collect public cave and tunnel sources into a private, resumable Terra cache."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import http.client
from importlib.util import find_spec
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
BOT = 'TerraEvidence'
KINDS = {'government', 'academic', 'organization', 'forum', 'other'}
DOCUMENT_TYPES = {'text/html', 'application/xhtml+xml', 'application/pdf', 'text/plain'}
HINT = re.compile(r'\b(?:caves?|caverns?|sinkholes?|grottos?|mines?|tunnels?|karst|adits?)\b', re.I)
LOCATION_ANCHOR = re.compile(r'\b(?:distance from|trailhead|(?:north|south|east|west) trail|visitor cent(?:er|re)|campground|parking|junction|bridge|milepost)\b', re.I)
LOCATION_MEASURE = re.compile(r'\b(?:\d[\d,./ -]{0,27}|(?:(?:a|one) )?(?:quarter|third|half)(?: (?:of )?a)?) ?[-‑]? ?(?:miles?|mi|feet|foot|ft|yards?|yd|kilomet(?:er|re)s?|km|met(?:er|re)s?|m)\b', re.I)
TOPIC_LINK = re.compile(r'\b(?:caves?|caving|caverns?|sinkholes?|grottos?|mines?|mining|tunnels?|karst|adits?)\b', re.I)
ACCOUNT_LINK = re.compile(r'\b(?:login|logout|sign-in|signup|register|account|checkout|password|delete|edit)\b', re.I)
STOP_TAGS = {'noindex', 'noarchive', 'noai', 'none'}
RESOURCE_LIMIT = 10 * 1024 * 1024
ROBOTS_LIMIT = 512 * 1024
TOTAL_LIMIT = 512 * 1024 * 1024
MAX_QUEUE = 10000
MAX_DEPTH = 3
MAX_DISCOVERED_PER_HOST = 350
MAX_ATTEMPTS = 3
ROBOTS_TTL = 12 * 3600
SCHEMA = '''
CREATE TABLE IF NOT EXISTS frontier(
  url TEXT PRIMARY KEY, host TEXT NOT NULL, depth INTEGER NOT NULL, parent TEXT,
  status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
  due REAL NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ready ON frontier(status, due);
CREATE TABLE IF NOT EXISTS host_state(
  host TEXT PRIMARY KEY, next_at REAL NOT NULL DEFAULT 0,
  robots_until REAL NOT NULL DEFAULT 0, robots TEXT, robots_status TEXT
);
CREATE TABLE IF NOT EXISTS blobs(digest TEXT PRIMARY KEY, size INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(
  url TEXT PRIMARY KEY, digest TEXT NOT NULL REFERENCES blobs(digest), record TEXT NOT NULL
);
'''


class Refused(ValueError):
    pass


class BudgetReached(Exception):
    pass


def canonical_url(value):
    if not isinstance(value, str) or len(value) > 1024 or any(ord(c) < 32 or c == '\\' for c in value):
        raise Refused('Invalid URL')
    try:
        parts = urlsplit(value)
        host = (parts.hostname or '').lower()
        if (parts.scheme != 'https' or parts.username or parts.password
                or parts.port is not None or not re.fullmatch(r'[a-z0-9.-]+', host)
                or '.' not in host or host.endswith('.') or parts.netloc.lower() != host):
            raise Refused('Only exact HTTPS hostnames are accepted')
        decoded = unquote(parts.path or '/', errors='strict')
    except (ValueError, UnicodeError) as error:
        raise Refused('Invalid HTTPS URL') from error
    if (parts.query or any(c in decoded for c in ('\\', '?', '#', '%'))
            or any(ord(c) < 32 for c in decoded)
            or any(segment in {'.', '..'} for segment in decoded.split('/'))
            or re.search(r'%2f|%5c', parts.path, re.I)):
        raise Refused('Query URLs and ambiguous encoded paths are outside collector scope')
    path = quote(decoded, safe="/!$&'()+,;=@-._~")
    return urlunsplit(('https', host, path, '', ''))


def path_match(path, prefix):
    return prefix == '/' or path == prefix.rstrip('/') or path.startswith(prefix.rstrip('/') + '/')


@dataclass(frozen=True)
class HostRule:
    kind: str
    paths: tuple[str, ...]
    deny: tuple[str, ...]
    permission: str
    license_note: str
    delay: float
    exact_paths: bool = False


def config_from_json(obj):
    if not isinstance(obj, dict):
        raise Refused('Config must be a JSON object')
    raw_hosts, seeds = obj.get('allowed_hosts'), obj.get('seeds')
    if not isinstance(raw_hosts, dict) or not 1 <= len(raw_hosts) <= 50:
        raise Refused('Configure 1–50 reviewed hosts')
    if not isinstance(seeds, list) or not 1 <= len(seeds) <= 1000:
        raise Refused('Configure 1–1000 seed URLs')
    rules = {}
    for host, raw in raw_hosts.items():
        if urlsplit(canonical_url(f'https://{host}/')).hostname != host or not isinstance(raw, dict):
            raise Refused('Use an exact lowercase host key and a rule object')
        kind, note, license_note = raw.get('kind'), raw.get('permission_note'), raw.get('license_note')
        if not isinstance(kind, str) or kind not in KINDS:
            raise Refused('Unknown host source kind')
        for entry in (note, license_note):
            if not isinstance(entry, str) or not entry.strip() or len(entry) > 1000:
                raise Refused('Record the automation/cache permission and source rights per host')
        paths, deny = raw.get('allowed_paths'), raw.get('deny_paths', [])
        for group in (paths, deny):
            if not isinstance(group, list) or len(group) > 100 or not all(
                    isinstance(p, str) and p.startswith('/') and urlsplit(canonical_url(f'https://{host}{p}')).path == p
                    for p in group):
                raise Refused('Path rules must be explicit canonical absolute prefixes')
        delay = raw.get('delay_seconds', 3)
        if not paths or type(delay) not in (int, float) or not 1 <= delay <= 300:
            raise Refused('Set eligible paths and a per-host delay of 1–300 seconds')
        rules[host] = HostRule(kind, tuple(paths), tuple(deny), note.strip(), license_note.strip(), delay)
    verified = [approved_url(url, rules) for url in seeds]
    return rules, verified


def public_seeds_from_json(obj):
    """Give each explicitly supplied public URL exact scope and preserve its provenance."""
    if not isinstance(obj, list) or not 1 <= len(obj) <= 1000:
        raise Refused('Supply a JSON list of 1–1000 public sources')
    paths_by_host = {}
    kinds_by_host = {}
    seeds = {}
    for item in obj:
        if not isinstance(item, dict) or set(item) - {'url', 'kind'}:
            raise Refused('Each public source needs a url and may have a kind')
        url = canonical_url(item.get('url'))
        host, path = urlsplit(url).hostname, urlsplit(url).path
        kind = item.get('kind', 'other')
        if not isinstance(kind, str) or kind not in KINDS:
            raise Refused('Unknown public source kind')
        if kinds_by_host.setdefault(host, kind) != kind:
            raise Refused('Use one provenance kind per hostname in a seed list')
        paths_by_host.setdefault(host, set()).add(path)
        seeds[url] = None
    rules = {
        host: HostRule(kinds_by_host[host], tuple(sorted(paths)), (),
                       'Public URL supplied for discovery; source use has not been reviewed.',
                       'Unreviewed; public citation may link to the original.', 3, exact_paths=True)
        for host, paths in paths_by_host.items()
    }
    return rules, seeds


def approved_url(value, rules):
    url = canonical_url(value)
    parts = urlsplit(url)
    rule = rules.get(parts.hostname)
    if not rule:
        raise Refused('URL outside configured host/path scope')
    scoped = parts.path in rule.paths if rule.exact_paths else any(path_match(parts.path, path) for path in rule.paths)
    if not scoped:
        raise Refused('URL outside configured host/path scope')
    if any(path_match(parts.path, path) for path in rule.deny):
        raise Refused('URL denied by operator')
    return url


@dataclass
class Robots:
    patterns: list[tuple[bool, str]]
    delay: float = 0

    def allows(self, path):
        matches = []
        for allow, pattern in self.patterns:
            is_anchored = pattern.endswith('$')
            source = pattern[:-1] if is_anchored else pattern
            prefix = source.split('*')[0]
            if not path.startswith(prefix):
                continue
            # Match chunks monotonically rather than compiling a potentially
            # exponential regular expression from an untrusted robots file.
            pieces = source.split('*')
            tail = pieces[-1] if is_anchored and len(pieces) > 1 else ''
            if is_anchored and len(pieces) == 1 and path != source:
                continue
            if tail and not path.endswith(tail):
                continue
            end = len(path) - len(tail)
            cursor = len(prefix)
            if cursor > end:
                continue
            middle = pieces[1:-1] if is_anchored and len(pieces) > 1 else pieces[1:]
            for piece in filter(None, middle):
                offset = path.find(piece, cursor, end)
                if offset < 0:
                    break
                cursor = offset + len(piece)
            else:
                matches.append((len(source.replace('*', '')), allow))
        return not matches or max(matches)[1]


def parse_robots(content):
    groups = []
    agents, patterns, delays = [], [], []
    has_directive = False
    for line in content.splitlines():
        key, _, value = line.split('#', 1)[0].partition(':')
        key, value = key.strip().lower(), value.strip()
        if key == 'user-agent':
            if has_directive:
                groups.append((agents, patterns, delays))
                agents, patterns, delays = [], [], []
                has_directive = False
            agents.append(value.lower())
        elif agents and key in {'allow', 'disallow', 'crawl-delay'}:
            has_directive = True
            if key == 'crawl-delay' and re.fullmatch(r'\d+(?:\.\d+)?', value):
                delays.append(float(value))
            elif key in {'allow', 'disallow'} and value.startswith('/'):
                value = re.sub(r'%([0-9a-fA-F]{2})', lambda m: normalize_escape(m.group(1)), value)
                patterns.append((key == 'allow', quote(value, safe="/*$!&'()+,;=@%?-._~")))
    if agents:
        groups.append((agents, patterns, delays))
    wanted = BOT.lower()
    exact = [group for group in groups if wanted in group[0]]
    chosen = exact or [group for group in groups if '*' in group[0]]
    return Robots([rule for group in chosen for rule in group[1]],
                  max((value for group in chosen for value in group[2]), default=0))


def normalize_escape(digits):
    char = chr(int(digits, 16))
    return char if char.isascii() and (char.isalnum() or char in '-._~') else '%' + digits.upper()


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


def dial_public(host, port, timeout, source_address=None):
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(answer[4][0] for answer in answers))
    public = [ipaddress.ip_address(address) for address in addresses]
    if not public or any(not address.is_global or address.is_multicast or address.is_reserved
                         for address in public):
        raise Refused('Host resolves outside the public internet')
    return socket.create_connection((addresses[0], port), timeout, source_address)


def fetch(url, limit, deadline):
    parts = urlsplit(url)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BudgetReached
    connection = http.client.HTTPSConnection(parts.hostname, timeout=min(15, remaining))
    # Pin the validated public address for the actual socket, retaining TLS
    # verification against the configured hostname.
    connection._create_connection = lambda endpoint, timeout, source_address: dial_public(
        *endpoint, timeout, source_address
    )
    try:
        connection.request('GET', parts.path, headers={
            'User-Agent': BOT + '/1.0',
            'Accept': 'text/html, application/pdf, text/plain',
            'Accept-Encoding': 'identity',
        })
        reply = connection.getresponse()
        headers = {}
        for key, value in reply.getheaders():
            name = key.lower()
            headers[name] = f'{headers[name]}, {value}' if name in headers else value
        if reply.status != 200:
            return Response(reply.status, headers, b'')
        if headers.get('content-encoding', 'identity').lower() != 'identity':
            raise Refused('Unexpected content encoding')
        length = headers.get('content-length', '')
        if length.isdecimal() and int(length) > limit:
            raise Refused('Download exceeds byte limit')
        chunks, total = [], 0
        while True:
            if time.monotonic() >= deadline:
                raise BudgetReached
            piece = reply.read1(min(65536, limit + 1 - total))
            if not piece:
                return Response(reply.status, headers, b''.join(chunks))
            total += len(piece)
            if total > limit:
                raise Refused('Download exceeds byte limit')
            chunks.append(piece)
    finally:
        connection.close()


class DocumentHTML(HTMLParser):
    hidden = {'script', 'style', 'template', 'noscript', 'svg', 'iframe', 'header', 'nav', 'footer'}
    blocks = {'p', 'li', 'article', 'main', 'section', 'div', 'td', 'br', 'h1', 'h2', 'h3', 'blockquote'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.fragments, self.links = [], [], []
        self.exclude = None
        self.in_title = False
        self.directives = set()

    def handle_starttag(self, tag, attrs):
        if self.exclude:
            return
        if tag in self.hidden:
            self.exclude = tag
            return
        attributes = dict(attrs)
        if tag == 'title':
            self.in_title = True
        if tag in self.blocks:
            self.fragments.append('\n')
        if (tag == 'a' and attributes.get('href') and len(self.links) < 400
                and 'nofollow' not in (attributes.get('rel') or '').lower().split()):
            self.links.append(attributes['href'])
        if tag == 'meta' and (attributes.get('name') or '').lower() in {'robots', BOT.lower()}:
            self.directives |= directives(attributes.get('content') or '')

    def handle_endtag(self, tag):
        if self.exclude:
            if tag == self.exclude:
                self.exclude = None
            return
        if tag == 'title':
            self.in_title = False
        if tag in self.blocks:
            self.fragments.append('\n')

    def handle_data(self, data):
        if not self.exclude:
            (self.title if self.in_title else self.fragments).append(data)


def directives(value):
    return set(re.findall(r'[a-z_-]+', value.lower()))


def extract_hints(text, locator, limit=8):
    if limit <= 0:
        return []
    likely_locations, mentions, seen = [], [], set()
    for line in text.splitlines():
        line = ' '.join(line.split())
        anchor = LOCATION_ANCHOR.search(line)
        measure = LOCATION_MEASURE.search(line) if anchor else None
        match = HINT.search(line)
        if not measure and (not match or len(mentions) >= limit):
            continue
        start = min(anchor.start(), measure.start()) if measure else match.start()
        begin = max(0, start - 85)
        excerpt = line[begin:begin + 220].strip()
        if excerpt in seen:
            continue
        seen.add(excerpt)
        if measure:
            likely_locations.append({'kind': 'mention', 'excerpt': excerpt, 'locator': locator})
            if len(likely_locations) == limit:
                break
        else:
            mentions.append({'kind': 'mention', 'excerpt': excerpt, 'locator': locator})
    return (likely_locations + mentions)[:limit]


def pdf_worker(path):
    try:
        import resource
    except ImportError:
        resource = None
    if resource is not None:
        resource.setrlimit(resource.RLIMIT_AS, (350 * 1024 ** 2,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
    from pypdf import PdfReader

    reader = PdfReader(path, strict=False)
    if reader.is_encrypted:
        raise ValueError('Encrypted PDF')
    clues = []
    for index in range(min(len(reader.pages), 40)):
        clues.extend(extract_hints(reader.pages[index].extract_text() or '', f'Page {index + 1}',
                                   limit=8 - len(clues)))
        if len(clues) == 8:
            break
    print(json.dumps(clues, ensure_ascii=True))


def inspect_document(url, mime_type, body, private_folder, deadline):
    title = unquote(urlsplit(url).path.rsplit('/', 1)[-1]) or urlsplit(url).hostname
    if mime_type == 'application/pdf':
        if not body.startswith(b'%PDF-'):
            raise Refused('PDF content has no PDF header')
        if find_spec('pypdf') is None:
            return title[:140], [], [], set(), 'Install pypdf to extract text, or open the original PDF.'
        with tempfile.TemporaryDirectory(dir=private_folder) as temp:
            sample = Path(temp) / 'input.pdf'
            sample.write_bytes(body)
            try:
                extracted = subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), '--pdf-worker', str(sample)],
                    capture_output=True, timeout=max(0.1, min(12, deadline - time.monotonic())),
                    check=True, text=True,
                )
                hints = json.loads(extracted.stdout)
                note = '' if hints else 'No text mentions found in the first 40 pages. Image-only pages require manual review.'
            except subprocess.TimeoutExpired:
                hints, note = [], 'PDF text extraction timed out. Open the original PDF to review.'
            except (subprocess.SubprocessError, ValueError):
                hints, note = [], 'PDF text could not be read. Open the original PDF to review.'
        return title[:140], hints, [], set(), note
    decoded = body.decode('utf-8', errors='replace')
    if mime_type == 'text/plain':
        return title[:140], extract_hints(decoded, 'Text'), [], set(), ''
    parser = DocumentHTML()
    parser.feed(decoded)
    title = ' '.join(''.join(parser.title).split()) or title
    return title[:140], extract_hints(''.join(parser.fragments), 'Page text'), parser.links, parser.directives, ''


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def exclusive_state(folder):
    with (folder / '.collector.lock').open('a+b') as handle:
        if os.name == 'nt':
            import msvcrt

            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise Refused('Collector state is already in use') from error
        else:
            import fcntl

            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Refused('Collector state is already in use') from error
        yield


def retry_after(value, now):
    try:
        if (value or '').isdecimal():
            return max(60, float(value))
        if value:
            parsed = parsedate_to_datetime(value)
            return max(60, parsed.timestamp() - now)
    except (ValueError, OverflowError):
        pass
    return 3600


class Collector:
    def __init__(self, db, folder, rules, deadline, max_requests, max_depth, requester=fetch,
                 discover_links=False, request_interval=0, max_cache_bytes=TOTAL_LIMIT):
        self.db, self.folder, self.rules = db, folder, rules
        self.deadline, self.max_requests, self.max_depth = deadline, max_requests, max_depth
        self.requester = requester
        self.discover_links, self.request_interval = discover_links, request_interval
        self.max_cache_bytes = max_cache_bytes
        self.next_request = 0
        self.requests = 0
        self.stopped = None
        self.total_bytes = db.execute('SELECT COALESCE(SUM(size),0) FROM blobs').fetchone()[0]
        self.queue_size = db.execute('SELECT COUNT(*) FROM frontier').fetchone()[0]
        self.discovered = {row['url'] for row in db.execute('SELECT url FROM frontier WHERE parent IS NOT NULL')}
        self.discovered_by_host = dict(db.execute('SELECT host,COUNT(*) FROM frontier WHERE parent IS NOT NULL GROUP BY host'))

    def eligible(self, url):
        if self.discover_links and url in self.discovered and urlsplit(url).hostname in self.rules:
            return url
        return approved_url(url, self.rules)

    def related_link(self, url, href):
        target = canonical_url(urljoin(url, href))
        try:
            return self.eligible(target)
        except Refused:
            parts = urlsplit(target)
            readable = unquote(parts.path).replace('_', '-')
            if (not self.discover_links or parts.hostname != urlsplit(url).hostname or
                    not TOPIC_LINK.search(readable) or ACCOUNT_LINK.search(readable) or
                    Path(readable).suffix.lower() not in {'', '.html', '.htm', '.pdf', '.txt', '.php', '.aspx'} or
                    self.discovered_by_host.get(parts.hostname, 0) >= MAX_DISCOVERED_PER_HOST):
                raise
            return target

    def enqueue(self, url, depth, parent=None):
        if self.queue_size >= MAX_QUEUE:
            return
        host = urlsplit(url).hostname
        added = self.db.execute(
            'INSERT OR IGNORE INTO frontier(url,host,depth,parent) VALUES(?,?,?,?)',
            (url, host, depth, parent),
        ).rowcount
        self.queue_size += added
        if added and parent and self.discover_links:
            self.discovered.add(url)
            self.discovered_by_host[host] = self.discovered_by_host.get(host, 0) + 1

    def request(self, url, limit, delay):
        delay_global = max(0, self.next_request - time.monotonic())
        if self.requests >= self.max_requests or time.monotonic() + delay_global >= self.deadline:
            raise BudgetReached
        if delay_global:
            time.sleep(delay_global)
        host = urlsplit(url).hostname
        self.next_request = time.monotonic() + self.request_interval
        self.requests += 1
        try:
            return self.requester(url, limit, self.deadline)
        finally:
            self.defer_host(host, time.time() + delay)
            self.db.commit()

    def defer_host(self, host, due):
        self.db.execute('INSERT INTO host_state(host,next_at) VALUES(?,?) ON CONFLICT(host) DO UPDATE '
                        'SET next_at=max(next_at,excluded.next_at)', (host, due))

    def prepare_robot_rules(self, host, rule, now):
        previous = self.db.execute('SELECT * FROM host_state WHERE host=?', (host,)).fetchone()
        if previous and previous['robots_until'] > now:
            return previous
        status, payload, ttl = 'temporary', '', 3600
        try:
            result = self.request(f'https://{host}/robots.txt', ROBOTS_LIMIT, rule.delay)
            if result.status in {404, 410}:
                status, ttl = 'none', ROBOTS_TTL
            elif result.status == 200:
                mime = result.headers.get('content-type', '').split(';', 1)[0].strip().lower()
                if mime != 'text/plain':
                    status, ttl = 'blocked', ROBOTS_TTL
                else:
                    payload = result.body.decode('utf-8-sig', errors='strict')
                    status, ttl = 'ok', ROBOTS_TTL
                    measured = parse_robots(payload).delay
                    if measured > rule.delay:
                        self.defer_host(host, time.time() + measured)
            elif result.status in {429, 503}:
                ttl = retry_after(result.headers.get('retry-after'), now)
            elif 300 <= result.status < 500:
                status, ttl = 'blocked', ROBOTS_TTL
        except (UnicodeError, Refused):
            status, ttl = 'blocked', ROBOTS_TTL
        except (OSError, http.client.HTTPException):
            pass
        self.db.execute('INSERT INTO host_state(host,robots_until,robots,robots_status) VALUES(?,?,?,?) '
                        'ON CONFLICT(host) DO UPDATE SET robots_until=excluded.robots_until, '
                        'robots=excluded.robots,robots_status=excluded.robots_status',
                        (host, now + ttl, payload, status))
        return None

    def stop_or_retry(self, row, message, retry):
        attempts = row['attempts'] + 1
        status = 'queued' if retry and attempts < MAX_ATTEMPTS else 'skipped'
        self.db.execute('UPDATE frontier SET status=?,attempts=?,due=?,detail=? WHERE url=?',
                        (status, attempts, time.time() + (retry or 0), message, row['url']))

    def advance(self, row):
        url, host, depth = row['url'], row['host'], row['depth']
        try:
            self.eligible(url)
            rule = self.rules[host]
            now = time.time()
            policy = self.prepare_robot_rules(host, rule, now)
            if policy is None:
                return
            if policy['robots_status'] == 'temporary':
                self.db.execute('UPDATE frontier SET due=?,detail=? WHERE url=?',
                                (policy['robots_until'], 'robots policy temporarily unavailable', url))
                return
            if policy['robots_status'] == 'blocked':
                raise Refused('Robots policy could not be safely accessed')
            robots = parse_robots(policy['robots'] or '')
            if not robots.allows(urlsplit(url).path):
                raise Refused('Robots excludes this path')
            result = self.request(url, RESOURCE_LIMIT, max(rule.delay, robots.delay))
            if result.status in {301, 302, 303, 307, 308}:
                target = self.related_link(url, result.headers.get('location', ''))
                if depth >= self.max_depth or target == url:
                    raise Refused('Redirect depth limit or loop')
                self.enqueue(target, depth + 1, url)
                self.stop_or_retry(row, 'Approved redirect queued', 0)
                return
            if result.status in {429, 503}:
                delay = retry_after(result.headers.get('retry-after'), now)
                self.defer_host(host, time.time() + delay)
                self.stop_or_retry(row, f'HTTP {result.status}', delay)
                return
            if result.status >= 500:
                self.stop_or_retry(row, f'HTTP {result.status}', 3600)
                return
            if result.status != 200:
                raise Refused(f'HTTP {result.status}')
            self.store_document(row, result, rule)
        except Refused as error:
            self.stop_or_retry(row, str(error), 0)
        except (OSError, http.client.HTTPException) as error:
            self.stop_or_retry(row, type(error).__name__, 3600)

    def store_document(self, row, result, rule):
        mime = result.headers.get('content-type', '').split(';', 1)[0].strip().lower()
        tags = directives(result.headers.get('x-robots-tag', ''))
        if (mime not in DOCUMENT_TYPES or tags & STOP_TAGS
                or 'no-store' in directives(result.headers.get('cache-control', ''))):
            raise Refused('Unsupported media or publisher disallows retention')
        url, depth = row['url'], row['depth']
        title, hints, links, local_tags, extraction_note = inspect_document(
            url, mime, result.body, self.folder, self.deadline
        )
        tags |= local_tags
        if tags & STOP_TAGS:
            raise Refused('Publisher disallows retention')
        digest = sha256(result.body).hexdigest()
        cache_path = f'cache/{digest}.blob'
        if not self.db.execute('SELECT 1 FROM blobs WHERE digest=?', (digest,)).fetchone():
            if self.total_bytes + len(result.body) > self.max_cache_bytes:
                raise BudgetReached('Private cache byte limit reached')
            atomic_write(self.folder / cache_path, result.body)
            self.db.execute('INSERT INTO blobs VALUES(?,?)', (digest, len(result.body)))
            self.total_bytes += len(result.body)
        first = hints[0] if hints else {}
        record = {
            'source_id': 'src-' + sha256(url.encode()).hexdigest()[:24], 'url': url,
            'kind': rule.kind, 'title': title, 'excerpt': first.get('excerpt', ''),
            'locator': first.get('locator', ''), 'hints': hints, 'fetched_at': datetime.now(timezone.utc).isoformat(),
            'sha256': digest, 'mime_type': mime, 'license_note': rule.license_note,
            'permission_note': rule.permission, 'cache_path': cache_path, 'discovered_from': row['parent'],
            'extraction_note': extraction_note, 'publication_state': 'unreviewed',
        }
        self.db.execute('INSERT INTO evidence VALUES(?,?,?) ON CONFLICT(url) DO UPDATE SET digest=excluded.digest, '
                        'record=excluded.record', (url, digest, json.dumps(record, ensure_ascii=False)))
        self.db.execute("UPDATE frontier SET status='done',detail='' WHERE url=?", (url,))
        if depth < self.max_depth and 'nofollow' not in tags:
            accepted = 0
            for href in links[:80]:
                try:
                    child = self.related_link(url, href)
                except ValueError:
                    continue
                if child == url:
                    continue
                self.enqueue(child, depth + 1, url)
                accepted += 1
                if self.discover_links and accepted >= 16:
                    break

    def run(self):
        while self.requests < self.max_requests and time.monotonic() < self.deadline:
            row = self.db.execute(
                "SELECT f.*,max(f.due,coalesce(h.next_at,0)) AS ready_at FROM frontier f "
                "LEFT JOIN host_state h ON f.host=h.host WHERE f.status='queued' ORDER BY ready_at,f.depth,f.url LIMIT 1"
            ).fetchone()
            if row is None:
                break
            delay = row['ready_at'] - time.time()
            if delay > self.deadline - time.monotonic():
                break
            if delay > 0:
                time.sleep(min(delay, 1))
                continue
            try:
                self.advance(row)
            except BudgetReached as error:
                self.stopped = str(error) or 'Per-run request or time cap reached'
                break
            finally:
                self.db.commit()

    def manifest(self):
        # Recheck current permissions. A revised allowlist must also stop old
        # material from appearing in the output, even if bytes remain cached.
        path = self.folder / 'evidence.jsonl'
        with tempfile.NamedTemporaryFile(dir=self.folder, mode='w', encoding='utf-8',
                                         newline='\n', delete=False) as handle:
            temporary = Path(handle.name)
            try:
                retained = 0
                for row in self.db.execute('SELECT url,record FROM evidence ORDER BY url'):
                    try:
                        self.eligible(row['url'])
                    except Refused:
                        continue
                    handle.write(row['record'] + '\n')
                    retained += 1
                handle.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        return retained

    def prune_out_of_scope(self):
        removed = 0
        for row in self.db.execute('SELECT url FROM evidence').fetchall():
            try:
                self.eligible(row['url'])
            except Refused:
                self.db.execute('DELETE FROM evidence WHERE url=?', (row['url'],))
                removed += 1
        orphaned = self.db.execute('SELECT digest,size FROM blobs WHERE NOT EXISTS '
                                   '(SELECT 1 FROM evidence WHERE evidence.digest=blobs.digest)').fetchall()
        self.db.executemany('DELETE FROM blobs WHERE digest=?', [(row['digest'],) for row in orphaned])
        self.db.commit()
        for row in orphaned:
            (self.folder / 'cache' / f"{row['digest']}.blob").unlink(missing_ok=True)
            self.total_bytes -= row['size']
        return removed


def collect(config, folder, max_requests, max_seconds, max_depth, requester=fetch, prune=False, public_seeds=False,
            discover_links=False, request_interval=0, max_cache_bytes=TOTAL_LIMIT):
    if discover_links and not public_seeds:
        raise Refused('Related-link discovery requires public seeds and its own state folder')
    rules, seeds = public_seeds_from_json(config) if public_seeds else config_from_json(config)
    folder = folder.resolve()
    private = (ROOT / 'data/private').resolve()
    if folder.is_relative_to(ROOT) and not folder.is_relative_to(private):
        raise Refused('Keep the evidence cache outside the repository or under data/private')
    folder.mkdir(parents=True, exist_ok=True)
    cache = folder / 'cache'
    cache.mkdir(exist_ok=True)
    if cache.is_symlink() or not cache.resolve().is_relative_to(folder):
        raise Refused('The cache directory must remain inside collector state')
    for filename in ('.collector.lock', 'collector.sqlite3', 'evidence.jsonl'):
        if (folder / filename).is_symlink():
            raise Refused('Collector state files must remain inside the state folder')
    with exclusive_state(folder), closing(sqlite3.connect(folder / 'collector.sqlite3')) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(SCHEMA)
        desired_version = 2 if discover_links else 0
        stored_version = db.execute('PRAGMA user_version').fetchone()[0]
        if stored_version != desired_version:
            if stored_version or db.execute('SELECT 1 FROM frontier LIMIT 1').fetchone():
                raise Refused('Use a separate state folder for related-link discovery')
            db.execute('PRAGMA user_version=2')
        collector = Collector(db, folder, rules, time.monotonic() + max_seconds, max_requests,
                              max_depth, requester=requester, discover_links=discover_links,
                              request_interval=request_interval, max_cache_bytes=max_cache_bytes)
        for url in seeds:
            collector.enqueue(url, 0)
        db.commit()
        removed = collector.prune_out_of_scope() if prune else 0
        collector.run()
        retained = collector.manifest()
        status = dict(db.execute('SELECT status,COUNT(*) FROM frontier GROUP BY status'))
    return {'requests_this_run': collector.requests, 'evidence_records': retained, 'frontier': status,
            'out_of_scope_records_pruned': removed, 'stopped': collector.stopped}


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--pdf-worker':
        pdf_worker(sys.argv[2])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument('--config', type=Path, help='Reviewed host and path prefixes')
    sources.add_argument('--public-seeds', type=Path, help='JSON list of exact public source URLs to investigate')
    parser.add_argument('--state', required=True, type=Path, help='Private cache and crawl checkpoint')
    parser.add_argument('--max-requests', type=int, default=20, help='Per-run request cap including robots')
    parser.add_argument('--max-seconds', type=float, default=90)
    parser.add_argument('--max-depth', type=int, default=1)
    parser.add_argument('--discover-links', action='store_true', help='Queue related same-host links from public seeds')
    parser.add_argument('--prune-out-of-scope', action='store_true',
                        help='Remove local cached records excluded by the current host and path configuration')
    args = parser.parse_args()
    if not (1 <= args.max_requests <= 1000 and 1 <= args.max_seconds <= 1200 and 0 <= args.max_depth <= MAX_DEPTH):
        parser.error('Set max requests 1–1000, max seconds 1–1200, and max depth 0–3')
    try:
        config = json.loads((args.public_seeds or args.config).read_text(encoding='utf-8-sig'))
        print(json.dumps(collect(config, args.state, args.max_requests, args.max_seconds, args.max_depth,
                                 prune=args.prune_out_of_scope, public_seeds=args.public_seeds is not None,
                                 discover_links=args.discover_links, request_interval=1 if args.discover_links else 0)))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'Collector could not complete: {error}\n')


if __name__ == '__main__':
    main()
