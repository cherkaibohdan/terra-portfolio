# Terra public app — 2026-10-19

A plain map workspace with persistent accounts and contributions. This app is separate from the existing private survey, scan and LiDAR-review tools. No private mapping APIs or stores are mounted.

## Local run

```sh
python -m venv .venv-public
# Windows:
.venv-public/Scripts/python -m pip install -r apps/public_explore/requirements.txt
.venv-public/Scripts/python apps/public_explore/server.py
# Linux: use .venv-public/bin/python instead.
```

Open http://127.0.0.1:8781/. Data is stored in the ignored `data/private/public-explore/` directory: SQLite records and an attachments directory. Set `TERRA_DATA` to an absolute private path for a different storage location. Do not serve that directory from a web server. The first implementation's browser-local saves/journal are no longer the active store; its JSON exports can be retained, but no automatic migration/import has been implemented.

## Built

Place types: Cave, Lava tube, Tunnel, Storm drain, Catacomb, Mine, Heritage site and Other. Type is separate from access/permission. Existing records are not reclassified. GeoJSON import edits a place's geometry; full-place/account bulk import is not implemented.

- Map, search, type/access filters, saved places, My places and My notes; no hero section or marketing panels.
- Account creation, sign-in/out, password changes, hashed passwords, expiring server sessions, HttpOnly/SameSite cookies, Origin and CSRF checks, and basic rate limits.
- Password recovery with expiring, hashed, single-use tokens and session revocation. Email delivery requires SMTP configuration. No email sent during development. Recovery token, expiry and mail-failure behavior tested with a fake mailer; real deliverability remains unverified.
- Server-backed places, dated/private or shared notes, file attachments, per-account saves and JSON export.
- Uploads capped at 20 MB/file and 100 MB/account. Allowed documents, images, GPX/KML/GeoJSON and text files are downloaded as attachments, never executed or rendered inline. Access checks apply to every file request. Public file sharing is opt-in. No malware scanning is provided; files remain untrusted downloads.
- Optional named entrance, exit and waypoint markers with straight-line connections; point names/roles can be changed, and removing a point removes its linked segments. Legacy entrances/freehand passages and GeoJSON imports remain supported. The overlay is a sketch, not a measured underground route. New places show only the essential fields; mapping, description/access, source/permit and publication details use collapsible sections.
- Public source and permit/booking links. Permit URLs can be added now; no SCCI permit integration or imported SCCI records yet.
- Private-by-default locations; a public submission requires a source and publication permission, then reviewer approval. Sensitive records cannot be submitted. Editing a public place hides it until reviewed again. Optimistic versions protect edits and review from stale overwrites.
- Reviewer controls to approve/return places and remove shared notes/files. Account promotion is a local operator command; signing up never grants reviewer powers. Place authors and reviewers can view private/pending place records; personal unshared notes/files stay scoped to their author in the app.
- Separate container deployment configuration, HTTPS reverse proxy, persistent volume, health check, backup command and focused GitHub Actions workflow.
- Owner setup through a local-operator, email-bound, one-time invitation; the owner chooses their own password. The secret is hashed, expires after 24 hours, and is passed in a URL fragment. Normal signup never grants administrator access.
- Campaign briefs, review/published versions, history, export, a public beta/feedback form and private inquiry records. Editing a draft leaves the last reviewed public snapshot intact. Materials are explicit templates, not a runtime AI claim. Qualification is an operator assessment; test responses are separate from real responses and page requests are not unique people.
- Editable personal notes with version conflicts; removing public places archives them, preserving other contributors' journals/files without exposing a withdrawn place's new private details. Password changes invalidate recovery links. Seed records load once rather than reappearing after removal.

## Class demo and owner setup

October 20 marketing preparation now includes a matching 1200 × 1200 image ad, private before/after previews and reviewed PNG/bundle exports. The bundle preserves the exact brief/image/copy version and includes an acquisition plan plus observed counts, with unknown delivery/conversion values left null. Exporting does not publish or send. Existing published pages acquire no image until a new reviewed version is explicitly published. `prepare_oct20.py` stages the caver campaign privately without overwriting edits. Direct Studio links accept `?campaign=terra-cavers-oct20`. See docs/32 for the corrected October 7 syllabus and five-minute run-through; the investment presentation was cancelled.

The current temporary HTTPS demo is [open here](https://runner-instrument-mean-reported.trycloudflare.com/). [Beta and feedback page](https://runner-instrument-mean-reported.trycloudflare.com/join.html?campaign=terra-beta). Once signed in as an owner, open `/studio.html` for campaigns and responses. Ian completed owner setup on October 19. Use normal Sign in with the password Ian chose; the consumed one-use link is no longer needed. GitHub repository access is separate from Terra accounts; see docs/33-bohdan-handoff-2026-10-19.md.

The optional [practice starter](https://runner-instrument-mean-reported.trycloudflare.com/#/new/example) opens an unsaved draft with three explicitly fictional points near 0,0. Connect Entrance A to Bend and Bend to Exit B, then save privately. It describes no real site and has no source/publication permission. It is only opened by its direct link; normal beta users start with a blank place. The [five-minute class walkthrough](../../docs/32-class-launch-2026-10-19.md#five-minute-walkthrough) covers the product and required campaign demo. Real-user feedback is deferred at Ian's request, not fabricated.

Local operator: `python apps/public_explore/server.py --owner-invite EMAIL` prints an email-bound owner setup link for the configured `TERRA_ORIGIN`. `seed_beta.py` explicitly prepares the factual free-beta campaign without overwriting existing operator edits or inventing traffic/contacts. Neither command is exposed through an HTTP route.

On the authorized VPS, `/home/tradingbot/terra/` contains versioned releases, the current-release link, its own virtual environment, private data and configuration. Only this app is deployed; repository/private mapping data is excluded. `terra-web.service` runs on loopback and `terra-demo-tunnel.service` supplies a temporary HTTPS hostname. Existing VPS services were left unchanged. The supervisor updates the exact allowed Origin if the tunnel hostname changes. Access logs are disabled; the database does not store visitor IPs. Rate limits remain process-local and conservative behind the tunnel.

The official Cloudflare binary was checksum-verified. [Quick Tunnels are temporary testing facilities](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/), with no uptime guarantee and a new hostname after restart. A stable domain, verified recovery-mail delivery and production checks are still required before the November 5 launch. No customer outreach, paid advertising, email or purchase occurred.

## Map layers and source limits

- Street: [OpenStreetMap](https://www.openstreetmap.org/copyright). Keep attribution; do not bulk-download tiles. Review provider limits before significant traffic.
- LiDAR / elevation: [USGS cached relief](https://basemap.nationalmap.gov/arcgis/rest/services/USGSShadedReliefOnly/MapServer) through zoom 16; [USGS 3DEP ImageServer](https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer) for closer views. Cached relief uses 3DEP at large/medium scales and GMTED2010 at small scales. Resolution varies by location and zoom; this is not uniformly 1 m LiDAR, cave detection or underground geometry. No raw LiDAR processing is performed here; the existing advanced tools remain available separately.
- Karst: [US karst tile service](https://tiles.arcgis.com/tiles/hoKRg7d6zCP8hwp2/arcgis/rest/services/uskarst/MapServer), USGS OFR 2004-1352 with NPS/AGI classifications, compiled by Esri. Based on the 1984 national map at 1:7,500,000, for broad regional use only. Attribution retained; no tile export or scraping. High zooms enlarge the regional layer rather than increasing geological accuracy.
- Imagery: [USGS imagery service](https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer).

All three external geology/elevation/imagery services returned real image responses for a representative Mammoth Cave-area request on 2026-10-09 (HTTP 200; 3DEP 10,551 bytes, karst 8,293 bytes, imagery 12,025 bytes). That validates those requests, not nationwide coverage or continuous availability. Browser layer switching and the karst overlay were also inspected. External map services receive IP/map-area requests, even for private records. No browser geolocation or analytics.

Six managed visitor sites seed the public catalogue. The original editorial summaries cite NPS or Virginia DCR pages. The October 19 audit recovered official visitor-access coordinates for five, retaining regional/not-an-entrance labels and unknown positional accuracy. Staple Bend stays approximate; its interior closure is stated explicitly while the approach trail remains open. Coordinate provenance is in notes/ian/public-source-pilot/coordinate-audit.json. Their absence of mapped passages is intentional; no invented public underground routes were added.

## Review and permitted data

Register a reviewer account, then run on the authorized server:

```sh
python apps/public_explore/server.py --make-admin reviewer@example.com
```

Review pending records in the app, inspect the actual source, publication permission and sensitivity, then confirm publication. Legacy place review allows an administrator to review their own submission. The separate Search areas workflow requires an independent reviewer. The offline source collector keeps candidate documents private for manual source review. See [discovery demo and release status](../../docs/terra_discovery_release.md) and the [earlier source pilot](../../notes/ian/public-source-pilot/REPORT.md). Ian's scans, cave names and exact locations must never enter the public catalogue.

## HTTPS deployment

From `apps/public_explore/` on a VPS with Docker/Compose and ports 80/443 available:

1. Copy `.env.example` to `.env`; set a real `TERRA_DOMAIN` with DNS pointed to that server.
2. Configure SMTP host, port, username, password and sender if enabling recovery. SMTP uses STARTTLS with server certificate and hostname verification. Keep `.env` out of Git; it is ignored.
3. Run `docker compose up -d --build`. Caddy terminates HTTPS; the app has no directly published port. `TERRA_ORIGIN` must match the browser's public origin exactly for cookie/CSRF checks.
4. Register and locally promote the intended reviewer. Confirm HTTPS, registration/login, recovery delivery, upload/download permissions, map tiles and moderation in the deployed browser.

The Docker build copies only this app and its curated seed data. It never includes the private mapping app, repository root or private data. The app container runs as an unprivileged user. This container-based production path remains untested; the actual HTTPS class demo uses the user services described above. For an existing proxy, run the app privately behind it with `TERRA_ORIGIN=https://your-domain`; external binding without an HTTPS origin is refused.

Rate limits are process-local. The supplied proxy uses a dedicated network and fixed IP; Uvicorn trusts forwarded client addresses only from that proxy IP. If using another proxy, set `TERRA_PROXY_IPS` to its exact trusted IPs, keep the app port private, and verify client-address handling. If the chosen Docker subnet conflicts with the VPS, change the network and both fixed IPs together. Without trusted forwarding, limits apply to the immediate client (and can be shared behind a proxy). Use one app instance for this SQLite launch and add proxy abuse controls before broad traffic. Session cookies have a seven-day expiry. No email ownership verification, cross-account collaboration invitations, reports queue, offline maps, photos displayed inline, or bulk importer yet. No load test or independent security audit has been completed.

## Backups

For a live-consistent complete backup, stop the app, snapshot the database and attachments volume together, then restart it. In the supplied Compose deployment the named `records` volume holds both. Encrypt and restrict backup access because records can be private. Test restoration before launch.

The local operator command below uses SQLite's online backup API for a database snapshot; back up attachments separately, with writes stopped, for a full restore:

```sh
python apps/public_explore/server.py --backup /private/path/terra.sqlite3
```

Account JSON export contains owned places, notes, save IDs and file metadata. File bytes require a full server backup or individual downloads. It is an export, not an automatic full restore.

Private publication-permission and reviewer-note text is returned only to the place owner and reviewers. Public place geometry and source/access fields remain public; note/file sharing remains a separate opt-in. Shared items on private places become publicly visible if the place is later published.

## Verification — 2026-10-19

```sh
pip install -r apps/public_explore/requirements.txt -r apps/public_explore/requirements-test.txt
python -m pytest apps/public_explore -q
node --check apps/public_explore/static/app.js
node --test apps/public_explore/test_tiles.cjs apps/public_explore/test_waypoints.cjs
```

132/132 focused Python tests and 14/14 Node checks pass locally including the image campaign. Coverage includes accounts, files, waypoint integrity, attribution, safe visual generation, private reviewed export, immutable assets/history and test/real counts. The previous release also passed on the VPS and GitHub; image-release deployment checks are recorded in docs/32. The Starlette TestClient emits a deprecation warning for httpx; tests pass.

Four additional Node regression tests cover transient map retries, cancellation on tile/layer removal, recovery, and active-layer manual retry. A final real browser check found six failed dynamic USGS tiles; a subsequent direct request returned 200, indicating intermittent service failure. Wider views now use the official cached terrain service, with two delayed retries and a layer-specific Retry control. The repaired browser view loaded with zero failed or pending tiles. Detailed elevation still depends on upstream availability; missing tiles are shown explicitly rather than treated as data.

Browser verification: account creation, private storm-drain record, two separately placed entrances and a drawn passage, permit link display, literal-text note storage, file upload, layer selection and overlay display. These UI fixtures are synthetic and private; they establish functionality, not real passage accuracy or safe traversal. Desktop/mobile layouts and restart persistence were inspected. Disposable deployed records were removed. Backup/restore tests include an account, geometry, note and attachment. The actual VPS snapshot was also restored into an isolated directory: integrity passed, with six public sites, one campaign and zero users/responses/files; restored health and published campaign passed. No real-customer attachment restore is claimed. Existing scientific tools were not edited or retested.

October 19 deployed checks: HTTPS login with Secure cookies, private note creation/edit/reload in the browser; API upload/download, saved place, two entrances/passage geometry, anonymous isolation and persistence across an actual service restart. Disposable deployed account/records were removed afterward. Campaign offer change, review/publish, feedback intake and test-only qualification were verified through the browser in an isolated localhost database; no deployed test administrator was created. Actual customer responses and three outside-user trials remain unverified. See docs/32 for the syllabus and remaining launch work.
