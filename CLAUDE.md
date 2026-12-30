# Stubs

A self-hosted concert history (Flask + SQLite): every show the owner has been to, who was on the bill, where, and
what proves it; imported from a CSV, edited by hand, browsed on a map with a year strip. Spec:
`docs/superpowers/specs/2026-11-13-stubs-design.md`. Plan: `docs/superpowers/plans/2026-11-13-stubs.md` (each task is
delivered as one PR; the plan's task block is the contract for names, signatures and messages; where it and the spec
disagree, the spec wins and the PR says so).

## Commands

```
python -m pytest -q                                 # report the skip count and reasons
node --test tests/*.test.mjs                        # DOM-free helpers in static/js/
for f in static/js/*.js; do node --check "$f"; done
ruff check
shellcheck -s sh installer/setup-head.sh installer/build.sh ops/stubs-backup ops/stubs-watch deploy/build.sh deploy/rehearse.sh
sh installer/build.sh && sh -n dist/setup-stubs.sh  # writes dist/setup-stubs.sh (git-ignored)
python3 app.py                                      # dev server on 127.0.0.1:8773
```

Run the whole gate before every commit. CI (`.github/workflows/ci.yml`) runs the same in the jobs Lint, UI smoke,
Python 3.12–3.14, Alpine and release. The UI smoke job runs `tests/test_*_ui.py` with Playwright and Chromium at 412 px and
fails on any skip (`STUBS_UI_REQUIRED=1`); the other jobs leave those files out. Locally they run when Playwright and
its Chromium are installed (`pip install playwright && python -m playwright install chromium`) and skip otherwise.
The MCP job runs `tests/test_mcp_*.py` with `requirements-mcp.txt` and httpx and fails on any skip
(`STUBS_MCP_REQUIRED=1`); the other jobs leave those files out. Locally they run once
`pip install -r requirements-mcp.txt httpx` is done, and skip otherwise.
A change to `deploy/`, `installer/`, `ops/`, an init script or `/healthz` also runs the release rehearsal (the CI job
`release`). It tests `HEAD`, from a full plain clone (not a git worktree), and must end with `ALL OK`:
`docker run --rm -v "$PWD:/src:ro" alpine:3.24 sh /src/deploy/rehearse.sh`.
`tests/test_hygiene.py` walks `git ls-files`, so new files must be added to git before it sees them.

## Rules that must keep holding

- Python 3.12–3.14 (no newer syntax or stdlib). Runtime dependencies are only the Alpine packages `py3-flask
  py3-gunicorn py3-jwt py3-cryptography`, plus `sqlite` for the backup. Everything else is the standard library
  (`urllib.request`, `html.parser`, `csv`, `json`, `ipaddress`, `socket`, `unicodedata`): no requests, no Pillow, no
  BeautifulSoup. Dev only: pytest, ruff, shellcheck-py (pins in `requirements-dev.txt`), playwright (UI smoke job).
- The one exception (as in Matinee): the separate `stubs-mcp` venv, `/opt/stubs-mcp/venv`, with
  `requirements-mcp.txt` (mcp, uvicorn, pyjwt[crypto]; Python 3.10+). `mcp_server.py`, `mcp_http.py` and
  `mcp_remote.py` run there: they never import `app` or a module that imports Flask (`common`, `db`, ...), reach Stubs
  only over HTTP with one key (`STUBS_READ_KEY` at `STUBS_MCP_WRITES=none`, `STUBS_API_KEY` at `import`), and have no
  tool that applies, edits or deletes. No tool output carries companions. `mcp_remote.py` is a verbatim copy of
  mcp-server-shared's `remote.py` (`tests/test_mcp_http.py` checks its sha256): change it upstream, never here.
- No frontend framework, bundler or npm step. Native ES modules in `static/js/`, with `static/js/package.json` =
  `{"type": "module"}`. Third-party JS only in `static/vendor/`, pinned, with version and licence in
  `static/vendor/README.md`.
- Never committed: the owner's real concert CSV or any row of it, real people's names, the owner's domain or
  hostnames, LAN addresses, container IDs, API keys, `data/`, `dist/`, `.env`. Tests use invented acts (The Paper
  Lanterns, Marigold Static, Cold Harbor…), invented people (Alex, Sam, Jordan, Riley), `concerts.example.com` and
  `192.168.1.100`. `.gitignore` ignores `*.csv` except `tests/fixtures/*.csv`.
- Schema changes go through the idempotent `migrate()` and bump `SCHEMA_VERSION`. No manual DB step on the host.
- Writes live under `/admin/api/` with `@editor_required`; public reads under `/api/` with `@public_read` (403
  `{"error": "Sign in to view"}` when `PUBLIC_VIEW=0` and not an editor).
- Public responses never carry: upcoming shows, notes, sources, confidence, companions, ratings, posters (unless
  `PUBLIC_POSTERS=1`), stubs, imports. A public request for an upcoming show's id is 404, never 403.
  `tests/test_privacy.py` checks every `/api/` GET rule.
- Every response: `X-Robots-Tag: noindex, nofollow`, `Referrer-Policy: strict-origin-when-cross-origin`,
  `X-Content-Type-Options: nosniff`, and CSP `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'
  data: https://<TILE_URL host>; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`.
  The shell (`/`, `/admin`) alone has `script-src 'self' 'nonce-<fresh per response>'`, for the one inline script there
  is: the import map the server writes into it (post-v1 #57).
  `Cache-Control: no-store` on `/api/` and `/admin/api/`.
- Caching (post-v1 #57): the shell is `no-cache` and addresses every `static/js/*.js` and `style.css` as
  `?v=<content hash>` (`assets.py`); `/static/<file>?v=<current hash>` is `public, max-age=31536000, immutable`, every
  other `/static/` request (no `?v=`, a stale one, `static/vendor/`) is `no-cache`. Modules keep importing each other
  as `"./name.js"`: never write a `?v=` in one.
- Escaping: every `${...}` that builds markup is exactly one call to `esc`, `fmtDate` or a `render*` function;
  `innerHTML` is only assigned a template literal, `""` or a `render*` call; no inline `<script>`/`<style>` (the
  nonce'd import map the server writes into the shell is the only inline script),
  `style="..."`, `on*=`, `.onclick =`, `confirm(` or `alert(` in `static/js/`. `tests/test_frontend.py` scans for all
  of it (it doesn't parse regex literals: keep quotes and backticks out of them, as `\x22`, `\x27`, `\x60`).
- Errors are JSON `{"error": str}` via `common.ApiError(status, message, **extra)` (extra keys join the body: the MusicBrainz 409 adds `artist_id`). Bodies via `json_body()`; strings via
  `text(data, key, max_len)`; text over its limit is 400, never cut.
- Outbound HTTP sends `settings.UA` (`stubs/1.0 (concert history; https://github.com/SDNick484/stubs)`) and a timeout;
  tests use recorded fixtures under `tests/fixtures/` and never touch the network. External features test a hit, a
  miss, an HTTP error and a timeout.
- Commits: Conventional Commits, one logical change each, author `SDNick484 <SDNick484@users.noreply.github.com>`, on
  a feature branch merged by PR. Docs use OpenRC commands and say `vim`.
- Default port 8773 (`PORT`); gunicorn binds `127.0.0.1` only.

## Layout

The module-by-module map (every function, route, status code, and JS export) is `docs/code-map.md`, with the build
status line. Open it when you need to find where something lives. Add each new module to it when it lands.

## Shared append points

These files are added to by many tasks. Add only inside your own task's marked section, so parallel PRs touch
different hunks.

| File | What a task adds |
|---|---|
| `app.py` | Its imports and routes, under `# ==== Task N: <name>` |
| `static/js/main.js` | Its `import` line and `route(...)` / `headerLink(...)` / `registerShowPanel(...)` / `registerAdminCard(...)` calls, under `// ==== Task N` |
| `static/style.css` | Its rules, under `/* ==== Task N */` |
| `tests/conftest.py` | Only helpers two or more test files use, appended at the end; prefer helpers inside your own test file |
| `tests/test_privacy.py` | A line in `PARAM_SAMPLES` only if a new public route uses a path parameter not already listed |
| `docs/code-map.md` | Its module in **Layout** and its task number in the **Status** line (`Built: Task 1, …`) |

`deploy/build.sh`, which `installer/build.sh` runs too, copies every top-level `*.py` and `static/`, so a new module needs
no edit there or in the installer; anything else the app reads at run time is added to `deploy/build.sh`. The
UI smoke job runs `tests/test_*_ui.py` by glob, so a new UI test needs no CI edit. Every setting already exists
(spec section 8): a task that needs a new one adds it to `settings.py`, `.env.example`, the installer's `add_setting`
list and the `export` line of `deploy/stubs.initd` (`tests/test_installer_static.py` checks all four).

## Conventions

- Route-free logic lives in sibling modules that take a `sqlite3.Connection` and never import `app`; routes call
  `db()`. Connections are autocommit: wrap anything that must be atomic in `with db.transaction(con):` (nests as a
  savepoint).
- Schema decisions (v1 to v6: every table, column, and cascade) are in `docs/code-map.md`; open it before changing
  `db.py`, a migration, or code that deletes rows, and add each new schema version there. Three of them bind every
  writer, quoted from it: Artists, venues, runs and people are never cascaded: a venue or artist still in use can't
  be deleted (merge first). Songs are never cascaded: writers that drop setlist entries call
  `records.drop_unused_songs`. A small file is seen by whoever may see its original and is removed with it, so
  anything that drops image rows must drop both files.
- Access (`app.py`): `access_identity()` is `"api-key"` (`STUBS_API_KEY` as `X-API-Key` or `Authorization: Bearer`),
  `"read-key"` (`STUBS_READ_KEY`: editor reads, no writes), the email of a Cloudflare Access JWT
  (`Cf-Access-Jwt-Assertion`, RS256, audience `CF_AUD`, issuer `https://<CF_TEAM_DOMAIN>`) that is in
  `ADMIN_EMAILS`, or `"lan"` (`LAN_EDIT=1`, no `Cf-Ray`/`Cf-Connecting-Ip`/JWT header, and a `Host` in `LAN_HOSTS`),
  else None. `editor_required` refuses a cross-site browser request (403, `Origin` host or `Sec-Fetch-Site:
  cross-site`), then non-editors (401 `Sign in to edit`), then the read key on a write (403).
- Cloudflare Access guards only `/admin`, so only requests under `/admin` carry the editor's JWT. The shell is served
  at `/` and `/admin`; main.js asks `/admin/api/session` on pages under `/admin` and `/api/session` elsewhere. Editor
  pages fetch `/admin/api/...`; public pages fetch `/api/...`. With `PUBLIC_VIEW=0`, `/` redirects to `/admin`.
- Tests: `tests/conftest.py` puts every setting in the environment before importing `app` (so `/etc/conf.d/stubs`
  and `.env` can't leak in), gives every test a fresh database, and offers `client` (anonymous, `LAN_EDIT` off,
  `PUBLIC_VIEW` on), `editor` (sends `X-API-Key: test-write-key`), `con`, `clock` (`clock.set("2026-11-14")` freezes
  `common.today()`, even where it was imported by name), and the seeders `mk_artist(con, name)`,
  `mk_venue(con, name, city="Oakland", region="CA", country="US", lat=None, lon=None)` and
  `mk_show(con, billing, date, venue_id, lineup=((billing, "headliner"),), status="attended", **cols)`. Settings are
  read as `settings.X` at request time, so tests change them with `monkeypatch.setattr(settings, ...)`.
- Frontend: a route renders into `ctx.view` (`ctx = {view, params, query, session, alive, rerender}`); check
  `ctx.alive()` after each await. Show panels and admin cards plug in through `registry.js` with an `order`
  (spec'd orders: Edit 0, Pictures 10, Setlists 15, Setlist 20, With 40, From a link 50; cards Did you go? 10, Coming up 15,
  To confirm 20, Imports waiting 30, Not on the map 40, Artists without a MusicBrainz link 45, New near you 12). An admin card's `render(el)` may return `false` to hide
  itself; with nothing left `#/admin` says "Nothing needs you." `core.js` touches no DOM at import so `node --test`
  can load it. `document.title` is set only in `main.js`, from `session.app_name`. Deletes and confirmations use an
  inline "Delete? Yes / No", never `window.confirm`.
- Installer: Alpine + OpenRC, service `stubs` (gunicorn on `127.0.0.1:${PORT}` as user `stubs`), `/opt/stubs`
  replaced on each run, `/var/lib/stubs` (with `images/`) and `/etc/conf.d/stubs` (root only, 0600) kept;
  `STUBS_PORT` picks the port on a first install. `add_setting` only adds missing keys, single-quoted. Nightly
  `/etc/periodic/daily/stubs-backup`, 14 days, optional `BACKUP_TARGET` copy and health check via `/etc/conf.d/ops`.
  Post-v1 #46: service `stubs-mcp` (`/etc/init.d/stubs-mcp`, user `stubs-mcp` with no home and no access to
  `/var/lib/stubs`, venv `/opt/stubs-mcp/venv` from `requirements-mcp.txt`; a pip failure skips only it). Its settings
  (`STUBS_URL`, `STUBS_MCP_WRITES`, `MCP_HTTP_*`, `MCP_PUBLIC_HOSTS`, `CF_ACCESS_AUD`, `MCP_ALLOWED_EMAILS`) live in
  `/etc/conf.d/stubs` and are exported by its own init script, not gunicorn's; it starts, joins the runlevel and gets
  a `HEALTH_CHECKS` line only once configured and answering.
  Hourly `/etc/periodic/hourly/stubs-watch` (#47) goes through the app, never opening the database as root.

## Deployment (ha-deploy, post-v1 #65)

[ha-deploy](https://github.com/SDNick484/ha-deploy)'s release mode can deploy every green merge to `main`; its
`docs/contract.md` is the format. Nothing host specific is in this repo. These change together:

- `deploy/app.toml`: `apk_packages` is the installer's `apk add` list. No `migrate` (the app migrates at start), no
  `snapshot_exclude` (images are uploads), no `[[cron]]` (both jobs need root, so the installer installs them), and only
  the `stubs` service. A new file or directory that a release does not hold belongs in `ignore_paths`.
- `deploy/build.sh` is the only list of files that ship. It never writes `COMMIT`: ha-deploy does, and
  `installer/build.sh` does for a plain install (only from a clean checkout).
- Whatever names the code's directory uses `/opt/stubs/current` when it exists, else `/opt/stubs`: `deploy/stubs.initd`
  and the `stubs-mcp` init script in `installer/setup-head.sh`.
- With `/opt/stubs/current` there (`RELEASE=1`), the installer never stops, replaces or starts the app: it adds settings,
  the cron jobs and `stubs-mcp`.
- `/healthz` is public: `ok`, `status` and `commit` (line 1 of `COMMIT`, read on every request, only a full SHA), and
  nothing more. A failing database stays a 500: ha-deploy takes a 503 with the right commit as deployed.
- `stubs-mcp` needs `stubs`, so OpenRC restarts it on a deploy. Its venv is only the installer's to update, and after a
  rolled-back deploy it is stopped, or still on the failed release, until `rc-service stubs-mcp restart`.

## Departures from Matinee's conventions (spec section 12)

1. **No MCP server in v1** (Matinee rule 6). It came after v1 (post-v1 #46: `mcp_server.py`, `mcp_http.py`,
   `docs/mcp-setup.md`), built on the import API, so Matinee's rule 6 now applies here too: new data an assistant
   would want means a new or extended tool in `mcp_server.py`, a test in `tests/test_mcp_server.py`, and an update to
   `docs/mcp-setup.md`.
2. **A strict CSP**, taken from Gift Exchange (above). This brings Gift Exchange's escaping rules (`esc()` on every
   interpolation, no inline handlers or `style=` in markup) and its scan test.
3. **Referrer policy `strict-origin-when-cross-origin`** instead of `same-origin`, for OSM tiles.
4. **Vendored third-party JavaScript** in `static/vendor/` (Leaflet, marker cluster), exempt from the ES-module rules
   and from `node --check`'s glob.
5. **The server fetches arbitrary URLs** (spec 7.12), behind the SSRF guard. Matinee only calls fixed APIs.
6. **The app runs a scheduled job and sends outbound notifications** (spec 7.15): hourly `ops/stubs-watch` asks the
   app to check watched artists, and new concerts are pushed to `WATCH_NOTIFY_URL`.
