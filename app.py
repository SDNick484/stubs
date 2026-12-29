"""Stubs: a personal concert history. The Flask object, access control, hooks and every route. Route-free logic lives
in sibling modules that take a sqlite3.Connection and never import this one.

Public:   /, /api/...            read-only, when PUBLIC_VIEW=1 (403 {"error": "Sign in to view"} otherwise)
Editors:  /admin, /admin/api/... the same shell, plus every write; put /admin behind Cloudflare Access
Health:   /healthz               {"ok": true, "status": "ok", "commit": "<full SHA>"}; commit only when COMMIT names one

Each later task adds its imports and routes under its own `# ==== Task N` marker below, so parallel changes touch
different parts of this file."""
import hmac
import html
import json
import os
import re
import secrets
from functools import wraps
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, redirect, request
from werkzeug.exceptions import HTTPException

import settings
from common import ApiError, json_body, text
from db import close_db, db, init_db

app = Flask(__name__, static_folder=str(settings.APP_DIR / "static"), static_url_path="/static")
app.teardown_appcontext(close_db)

READ_METHODS = ("GET", "HEAD", "OPTIONS")


# ==== Task 1: Scaffold — access, headers, errors, the shell
# ---------------------------------------------------------------- who is an editor
_jwks = None  # PyJWKClient for the team's Access certificates, made on first use


def _key_from_request():
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("X-API-Key", "").strip()


def _access_email(token):
    """The email of a valid Cloudflare Access JWT for this app, or None."""
    global _jwks
    import jwt
    try:
        if _jwks is None:
            _jwks = jwt.PyJWKClient(f"https://{settings.CF_TEAM_DOMAIN}/cdn-cgi/access/certs", cache_keys=True)
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=settings.CF_AUD,
                            issuer=f"https://{settings.CF_TEAM_DOMAIN}")
    except Exception as e:  # noqa: BLE001 - any failure means "not an editor"
        app.logger.warning("Access JWT rejected: %s", e)
        return None
    return (claims.get("email") or "").strip().lower() or None


def lan_host():
    """True when the request's Host (port ignored) is one of LAN_HOSTS."""
    host = urlsplit("//" + request.host).hostname
    return bool(host) and host.lower() in settings.LAN_HOSTS


def access_identity():
    """Who this request is, as an editor: "api-key" (the write key), "read-key", the Access email, or "lan". None for
    everyone else. Worked out once per request."""
    if "identity" in g:
        return g.identity
    who = None
    key = _key_from_request()
    if key and settings.STUBS_API_KEY and hmac.compare_digest(key.encode(), settings.STUBS_API_KEY.encode()):
        who = "api-key"
    elif key and settings.STUBS_READ_KEY and hmac.compare_digest(key.encode(), settings.STUBS_READ_KEY.encode()):
        who = "read-key"
    else:
        token = request.headers.get("Cf-Access-Jwt-Assertion")
        if token:
            if settings.CF_TEAM_DOMAIN and settings.CF_AUD:
                email = _access_email(token)
                who = email if email and email in settings.ADMIN_EMAILS else None
        else:
            via_cloudflare = request.headers.get("Cf-Ray") or request.headers.get("Cf-Connecting-Ip")
            if settings.LAN_EDIT and not via_cloudflare and lan_host():
                who = "lan"
    g.identity = who
    return who


def is_editor() -> bool:
    return access_identity() is not None


def cross_site():
    """A browser request from another site: its Origin names another host, or Sec-Fetch-Site says cross-site. Only
    the host is compared: behind the tunnel the app sees http while the browser's Origin says https."""
    origin = (request.headers.get("Origin") or "").strip()
    if origin and urlsplit(origin).netloc.lower() != request.host.lower():
        return True
    return (request.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site"


def editor_required(fn):
    """Every /admin/api/ route. Refuses cross-site browser requests (403), anyone not an editor (401), and the read
    key on anything but a read (403). g.editor holds who it was."""
    @wraps(fn)
    def inner(*a, **kw):
        if cross_site():
            raise ApiError(403, "Cross-site request refused")
        who = access_identity()
        if not who:
            raise ApiError(401, "Sign in to edit")
        if who == "read-key" and request.method not in READ_METHODS:
            raise ApiError(403, "This key can only read.")
        g.editor = who
        return fn(*a, **kw)
    return inner


def public_read(fn):
    """Every public /api/ read: open to anyone while PUBLIC_VIEW=1, else editors only."""
    @wraps(fn)
    def inner(*a, **kw):
        if not settings.PUBLIC_VIEW and not is_editor():
            raise ApiError(403, "Sign in to view")
        return fn(*a, **kw)
    return inner


# ---------------------------------------------------------------- every response
def csp(nonce=None):
    """The Content-Security-Policy, with TILE_URL's scheme and host allowed as images ({s} subdomains as *). `nonce` is
    given only for the shell, whose one inline script is the import map (post-v1 #57)."""
    tiles = urlsplit(settings.TILE_URL.replace("{s}", "*"))
    tile_src = f" {tiles.scheme}://{tiles.netloc}" if tiles.scheme in ("http", "https") and tiles.netloc else ""
    script_src = f"'self' 'nonce-{nonce}'" if nonce else "'self'"
    return (f"default-src 'self'; script-src {script_src}; style-src 'self'; img-src 'self' data:{tile_src}; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")


@app.after_request
def security_headers(resp):
    resp.headers["Content-Security-Policy"] = csp(g.get("csp_nonce"))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if request.path.startswith(("/api/", "/admin/api/")):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(ApiError)
def api_error(e):
    return jsonify(error=e.message, **e.extra), e.status


@app.errorhandler(HTTPException)
def http_error(e):
    return jsonify(error="Not found" if e.code == 404 else e.name), e.code


# ---------------------------------------------------------------- the shell
def _shell():
    """static/index.html with APP_NAME (escaped) as its title and its assets versioned (post-v1 #57). Everything after
    this is hash-routed by main.js. Never reused without asking: the hashes in it change with a deploy."""
    with open(settings.APP_DIR / "static" / "index.html", encoding="utf-8") as f:
        page = f.read().replace("__APP_NAME__", html.escape(settings.APP_NAME, quote=True))
    g.csp_nonce = secrets.token_urlsafe(18)
    resp = app.response_class(assets.shell(page, assets.versions(app.static_folder), g.csp_nonce), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/")
def index():
    if not settings.PUBLIC_VIEW and not is_editor():
        return redirect("/admin")
    return _shell()


@app.get("/admin")
@app.get("/admin/")
def admin_index():
    """The same shell. Cloudflare Access guards this path, so pages opened here call /admin/api/session."""
    return _shell()


@app.get("/manifest.json")
def manifest():
    """static/manifest.json with name and short_name set to APP_NAME."""
    with open(settings.APP_DIR / "static" / "manifest.json", encoding="utf-8") as f:
        data = {**json.load(f), "name": settings.APP_NAME, "short_name": settings.APP_NAME}
    return app.response_class(json.dumps(data), mimetype="application/manifest+json")


@app.get("/robots.txt")
def robots():
    return app.send_static_file("robots.txt")


def deployed_commit():
    """The full commit SHA on line 1 of the COMMIT file beside this code, or None when there is no such file or the line
    is not 40 lowercase hex digits. installer/build.sh writes COMMIT for a plain install, and ha-deploy writes it into
    every release. Read on every request: ha-deploy compares it with the commit it just deployed."""
    try:
        with open(settings.APP_DIR / "COMMIT", "rb") as f:
            line = f.readline(64)
    except OSError:
        return None
    sha = line.removesuffix(b"\n").decode("ascii", "replace")
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None


@app.get("/healthz")
def healthz():
    """Answers without a login, so it says nothing but this. There is no 503: a failing database is a 500, which
    ha-deploy counts as no answer and rolls back."""
    db().execute("SELECT 1")
    commit = deployed_commit()
    return jsonify(ok=True, status="ok", **({"commit": commit} if commit else {}))


def _session():
    return jsonify(editor=is_editor(), public=settings.PUBLIC_VIEW, app_name=settings.APP_NAME,
                   tile_url=settings.TILE_URL)


@app.get("/api/session")
def session_info():
    """Never gated, so the shell can always tell a visitor to sign in."""
    return _session()


@app.get("/admin/api/session")
def admin_session_info():
    """The same answer for pages under /admin, whose requests carry the Access JWT (not editor_required: a visitor
    gets editor false, not 401)."""
    return _session()


# ==== Task 2: Records


# ==== Task 3: CSV parser


# ==== Task 4: Import batches — match, review, apply, import API
# Editor-only (never under /api/). Upload or post a batch, read it back for review, tick or edit rows, then apply
# (one transaction; a second apply is 409) or discard. Batch and row shapes: imports.batch_view.
import imports  # noqa: E402
from common import today as _t4_today  # noqa: E402
from csvimport import parse_csv  # noqa: E402


@app.post("/admin/api/imports/csv")
@editor_required
def import_csv():
    """multipart `file` (the concerts CSV) -> 201 {"id", "counts"}: a pending batch labelled "CSV import <today>",
    which becomes a source on every show it creates."""
    if request.content_length and request.content_length > imports.MAX_CSV_BYTES + 64 * 1024:
        raise ApiError(413, "That file is too large.")
    upload = request.files.get("file")
    if upload is None:
        raise ApiError(400, "Choose a CSV file.")
    data = upload.stream.read(imports.MAX_CSV_BYTES + 1)
    if len(data) > imports.MAX_CSV_BYTES:
        raise ApiError(413, "That file is too large.")
    try:
        proposals = parse_csv(data)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    con = db()
    batch_id = imports.create_batch(con, "csv", f"CSV import {_t4_today()}", proposals)
    return jsonify(id=batch_id, counts=imports.batch_view(con, batch_id)["counts"]), 201


@app.post("/admin/api/imports")
@editor_required
def import_api_batch():
    """{"label": str (default "API import <today>"), "shows": [Proposal, ...]} -> 201 {"id", "counts"}. A bad
    proposal is 400 "Row N: ..." and stores nothing."""
    data = json_body()
    label = data.get("label")
    if label is None:
        label = f"API import {_t4_today()}"
    con = db()
    batch_id = imports.create_batch(con, "api", label, data.get("shows"))
    return jsonify(id=batch_id, counts=imports.batch_view(con, batch_id)["counts"]), 201


@app.get("/admin/api/imports")
@editor_required
def import_list():
    """{"batches": [{"id", "origin", "label", "status", "created_at", "counts"}]}: pending batches, newest first."""
    return jsonify(batches=imports.pending_batches(db()))


@app.get("/admin/api/imports/<int:batch_id>")
@editor_required
def import_view(batch_id):
    return jsonify(imports.batch_view(db(), batch_id))


@app.patch("/admin/api/import-rows/<int:row_id>")
@editor_required
def import_row_update(row_id):
    """{"parsed"?: Proposal, "include"?: bool} -> the row as in batch_view. A new `parsed` is matched again."""
    data = json_body()
    if "parsed" not in data and "include" not in data:
        raise ApiError(400, "Send parsed or include.")
    if "parsed" in data and data["parsed"] is None:
        raise ApiError(400, "parsed must be a show.")
    return jsonify(imports.update_row(db(), row_id, parsed=data.get("parsed"), include=data.get("include")))


@app.post("/admin/api/imports/<int:batch_id>/apply")
@editor_required
def import_apply(batch_id):
    """-> {"created": n}; 409 {"error": "This import was already applied."} on a second apply."""
    return jsonify(imports.apply_batch(db(), batch_id))


@app.post("/admin/api/imports/<int:batch_id>/discard")
@editor_required
def import_discard(batch_id):
    imports.discard_batch(db(), batch_id)
    return jsonify(ok=True)



# ==== Task 5: Import screens


# ==== Task 6: Browse API — shows, artists, venues, years, cities
# Each read twice: /api/ is the public view whoever asks (editor=False), /admin/api/ the editor's (editor=True).
import browse  # noqa: E402


def _int_arg(name):
    """A whole-number query parameter, None when absent or empty, 400 otherwise."""
    raw = (request.args.get(name) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ApiError(400, f"{name} must be a whole number.") from None


def _found(data):
    if data is None:
        raise ApiError(404, "Not found")
    return jsonify(data)


def _shows(editor):
    return jsonify(browse.list_shows(db(), editor=editor, year=_int_arg("year"), artist_id=_int_arg("artist_id"),
                                     venue_id=_int_arg("venue_id"), city=(request.args.get("city") or "").strip() or None))


@app.get("/api/shows")
@public_read
def api_shows():
    return _shows(False)


@app.get("/admin/api/shows")
@editor_required
def admin_api_shows():
    return _shows(True)


@app.get("/api/shows/<int:show_id>")
@public_read
def api_show(show_id):
    return _found(browse.show_detail(db(), show_id, editor=False))


@app.get("/admin/api/shows/<int:show_id>")
@editor_required
def admin_api_show(show_id):
    return _found(browse.show_detail(db(), show_id, editor=True))


@app.get("/api/artists/<int:artist_id>")
@public_read
def api_artist(artist_id):
    return _found(browse.artist_detail(db(), artist_id, editor=False))


@app.get("/admin/api/artists/<int:artist_id>")
@editor_required
def admin_api_artist(artist_id):
    return _found(browse.artist_detail(db(), artist_id, editor=True))


@app.get("/api/venues/<int:venue_id>")
@public_read
def api_venue(venue_id):
    return _found(browse.venue_detail(db(), venue_id, editor=False))


@app.get("/admin/api/venues/<int:venue_id>")
@editor_required
def admin_api_venue(venue_id):
    return _found(browse.venue_detail(db(), venue_id, editor=True))


@app.get("/api/years")
@public_read
def api_years():
    return jsonify(browse.years(db(), editor=False))


@app.get("/admin/api/years")
@editor_required
def admin_api_years():
    return jsonify(browse.years(db(), editor=True))


@app.get("/api/cities/<country>/<region>/<city>")
@public_read
def api_city(country, region, city):
    """A missing country or region is "-" in the path: /api/cities/FR/-/Lyon."""
    return _found(browse.city_detail(db(), country, region, city, editor=False))


@app.get("/admin/api/cities/<country>/<region>/<city>")
@editor_required
def admin_api_city(country, region, city):
    return _found(browse.city_detail(db(), country, region, city, editor=True))


# ==== Task 7: Show page


# ==== Task 8: Artist, venue, year and city pages


# ==== Task 9: Home — map, year strip and list
from map import unmapped_count, venue_points  # noqa: E402


@app.get("/api/map")
@public_read
def api_map():
    """{"points": [...], "unmapped": n} for attended shows, optionally ?year=YYYY."""
    year = request.args.get("year", "").strip()
    if year and not (year.isdigit() and len(year) == 4):
        raise ApiError(400, "year must be four digits")
    year = int(year) if year else None
    return jsonify({"points": venue_points(db(), year=year), "unmapped": unmapped_count(db(), year=year)})


# ==== Task 10: Stats
from stats import stats  # noqa: E402


@app.get("/api/stats")
@public_read
def api_stats():
    return jsonify(stats(db()))


# ==== Task 11: Show editing
# Writes behind the edit form (spec 7.8): create, edit (fields and lineup, each checked against the show's version),
# sources, delete, and the run names the form offers. Edits answer with the show as GET /admin/api/shows/<id> gives
# it, so the form picks up the new version and lineup ids without another request.
import editing  # noqa: E402
from browse import show_detail as _t11_show_detail  # noqa: E402


def _t11_detail(show_id):
    return jsonify(_t11_show_detail(db(), show_id, editor=True))


@app.post("/admin/api/shows")
@editor_required
def edit_create_show():
    """{billing, date, status?, venue_id | venue + city (+ region, country), venue_label?, run?, tour?, notes?,
    rating?, confidence?, confidence_note?, lineup?} -> 201 {"id"}."""
    return jsonify(id=editing.create(db(), json_body())), 201


@app.patch("/admin/api/shows/<int:show_id>")
@editor_required
def edit_update_show(show_id):
    """{version, ...fields} -> the show (editor view) with its new version. A stale version is 409."""
    data = json_body()
    version = data.pop("version", None)
    editing.update_show(db(), show_id, data, version)
    return _t11_detail(show_id)


@app.put("/admin/api/shows/<int:show_id>/lineup")
@editor_required
def edit_set_lineup(show_id):
    """{version, lineup: [{id?, name, role, confidence?, confidence_note?, rating?}]} -> the show. Stale is 409."""
    data = json_body()
    editing.set_lineup(db(), show_id, data.get("lineup"), data.get("version"))
    return _t11_detail(show_id)


@app.delete("/admin/api/shows/<int:show_id>")
@editor_required
def edit_delete_show(show_id):
    editing.delete(db(), show_id)
    return jsonify(ok=True)


@app.post("/admin/api/shows/<int:show_id>/sources")
@editor_required
def edit_add_source(show_id):
    """{label, url?, lineup_id?} -> 201 {"id", "label", "url", "lineup_id"}."""
    return jsonify(editing.add_show_source(db(), show_id, json_body())), 201


@app.delete("/admin/api/sources/<int:source_id>")
@editor_required
def edit_remove_source(source_id):
    editing.remove_source(db(), source_id)
    return jsonify(ok=True)


@app.get("/admin/api/runs")
@editor_required
def edit_runs():
    """[{"id", "name", "shows"}] by name, for the edit form's run suggestions."""
    return jsonify(editing.list_runs(db()))


# ==== Task 12: Companions
import people  # noqa: E402


def _need_show(con, show_id):
    if not con.execute("SELECT 1 FROM show WHERE id = ?", (show_id,)).fetchone():
        raise ApiError(404, "Not found")


@app.get("/admin/api/people")
@editor_required
def people_list():
    return jsonify(people=people.list_people(db()))


@app.post("/admin/api/people")
@editor_required
def people_create():
    con = db()
    name = json_body().get("name")
    known = {p["id"] for p in people.list_people(con)}
    pid = people.create_person(con, name)
    return jsonify(id=pid, name=next(p["name"] for p in people.list_people(con) if p["id"] == pid)), (
        200 if pid in known else 201)


@app.get("/admin/api/shows/<int:show_id>/people")
@editor_required
def show_people(show_id):
    con = db()
    _need_show(con, show_id)
    return jsonify(people=people.companions(con, show_id))


@app.put("/admin/api/shows/<int:show_id>/people")
@editor_required
def show_people_set(show_id):
    con = db()
    _need_show(con, show_id)
    ids = json_body().get("person_ids")
    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
        raise ApiError(400, "person_ids must be a list of ids.")
    people.set_companions(con, show_id, ids)
    return jsonify(people=people.companions(con, show_id))


@app.get("/admin/api/people/<int:person_id>/shows")
@editor_required
def person_show_list(person_id):
    con = db()
    if not con.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone():
        raise ApiError(404, "Not found")
    return jsonify(shows=people.person_shows(con, person_id))


# ==== Task 13: To-confirm list
import confirm  # noqa: E402


@app.get("/admin/api/to-confirm")
@editor_required
def admin_to_confirm():
    return jsonify(items=confirm.to_confirm(db()))


@app.post("/admin/api/to-confirm/confirm")
@editor_required
def admin_to_confirm_confirm():
    data = json_body()
    kind, item_id = data.get("kind"), data.get("id")
    if kind not in confirm.KINDS:
        raise ApiError(400, "kind must be show or lineup.")
    if not isinstance(item_id, int) or isinstance(item_id, bool):
        raise ApiError(400, "id must be a number.")
    confirm.confirm(db(), kind, item_id, text(data, "source_label", 200), text(data, "source_url", 2000))
    return jsonify(ok=True)


# ==== Task 14: Upcoming and "Did you go?"
import upcoming  # noqa: E402
from common import today  # noqa: E402


@app.get("/admin/api/did-you-go")
@editor_required
def admin_did_you_go():
    return jsonify(shows=upcoming.due(db(), today()))


@app.get("/admin/api/upcoming")
@editor_required
def admin_upcoming():
    return jsonify(shows=upcoming.upcoming(db()))


@app.post("/admin/api/did-you-go/<int:show_id>")
@editor_required
def admin_did_you_go_resolve(show_id):
    went = json_body().get("went")
    if not isinstance(went, bool):
        raise ApiError(400, "went must be true or false.")
    upcoming.resolve(db(), show_id, went)
    return jsonify(ok=True)


# ==== Task 15: Merge artists and venues
import merge  # noqa: E402
from common import json_body as _t15_json_body, text as _t15_text  # noqa: E402


def _t15_query():
    return _t15_text(request.args, "q", 200) or ""


def _t15_pair():
    """{"keep": id, "drop": id} from the body, as ints (not bools, not text)."""
    data = _t15_json_body()
    keep, drop = data.get("keep"), data.get("drop")
    if not all(isinstance(x, int) and not isinstance(x, bool) and 0 < x < 2 ** 63 for x in (keep, drop)):
        raise ApiError(400, "keep and drop must be ids.")
    return keep, drop


@app.get("/admin/api/artists")
@editor_required
def merge_search_artists():
    """?q= -> up to 20 artists [{"id", "name", "shows"}] whose name or an alias contains q."""
    return jsonify(merge.search_artists(db(), _t15_query()))


@app.get("/admin/api/venues")
@editor_required
def merge_search_venues():
    """?q= -> up to 20 venues [{"id", "name", "city", "region", "country", "shows"}] with a name, current or former,
    that contains q. The merge screen and the show editor's venue picker (Task 11) both use it."""
    return jsonify(merge.search_venues(db(), _t15_query()))


@app.post("/admin/api/artists/merge")
@editor_required
def merge_artists_route():
    """{"keep", "drop"} -> the kept artist {"id", "name", "shows"} after folding drop into it."""
    keep, drop = _t15_pair()
    con = db()
    merge.merge_artists(con, keep, drop)
    return jsonify(merge.artist_summary(con, keep))


@app.post("/admin/api/venues/merge")
@editor_required
def merge_venues_route():
    """{"keep", "drop"} -> the kept venue (search_venues' shape) after folding drop into it."""
    keep, drop = _t15_pair()
    con = db()
    merge.merge_venues(con, keep, drop)
    return jsonify(merge.venue_summary(con, keep))


# ==== Task 16: Venue coordinates (Nominatim)
import geocode  # noqa: E402


@app.get("/admin/api/venues/missing-coords")
@editor_required
def admin_venues_missing_coords():
    return jsonify(venues=geocode.missing_coords(db()))


@app.post("/admin/api/venues/<int:venue_id>/locate")
@editor_required
def admin_venue_locate(venue_id):
    return jsonify(geocode.locate_venue(db(), venue_id))


@app.put("/admin/api/venues/<int:venue_id>/coords")
@editor_required
def admin_venue_coords(venue_id):
    data = json_body()
    return jsonify(geocode.set_coords(db(), venue_id, data.get("lat"), data.get("lon")))


# ==== Task 17: Images — posters, photos, stubs
import images  # noqa: E402
from flask import send_from_directory  # noqa: E402


@app.post("/admin/api/shows/<int:show_id>/images")
@editor_required
def upload_image(show_id):
    """multipart: file, kind (poster|photo|stub), caption (optional), source_url (optional), small (optional, a
    poster's small version)."""
    if request.content_length and request.content_length > images.MAX_IMAGE_BYTES + images.MAX_SMALL_BYTES + 64 * 1024:
        raise ApiError(413, "That file is over 8 MB.")
    upload = request.files.get("file")
    if upload is None:
        raise ApiError(400, "Choose an image file.")
    data = upload.stream.read(images.MAX_IMAGE_BYTES + 1)
    small = request.files.get("small")
    con = db()
    iid = images.save_image(con, show_id, request.form.get("kind", ""), data, caption=request.form.get("caption"),
                            source_url=request.form.get("source_url"),
                            small=small.stream.read(images.MAX_SMALL_BYTES + 1) if small else None)
    return jsonify(images.get_image(con, iid)), 201


@app.get("/api/shows/<int:show_id>/images")
@public_read
def public_images(show_id):
    return jsonify(images.list_images(db(), show_id, editor=is_editor()))


@app.get("/admin/api/shows/<int:show_id>/images")
@editor_required
def admin_images(show_id):
    return jsonify(images.list_images(db(), show_id, editor=True))


@app.patch("/admin/api/images/<int:image_id>")
@editor_required
def patch_image(image_id):
    data = json_body()
    con = db()
    caption = (text(data, "caption", images.MAX_CAPTION) or "") if data.get("caption") is not None else None
    images.update_image(con, image_id, caption=caption, position=data.get("position"))
    return jsonify(images.get_image(con, image_id))


@app.delete("/admin/api/images/<int:image_id>")
@editor_required
def delete_image(image_id):
    images.delete_image(db(), image_id)
    return jsonify(ok=True)


@app.get("/api/posters")
@public_read
def public_posters():
    return jsonify(images.list_posters(db(), editor=is_editor()))


@app.get("/admin/api/posters")
@editor_required
def admin_posters():
    return jsonify(images.list_posters(db(), editor=True))


def _serve_image(name, editor):
    if not editor and not settings.PUBLIC_VIEW:
        raise ApiError(404, "Not found")
    if not images.visible_file(db(), name, editor=editor):
        raise ApiError(404, "Not found")
    resp = send_from_directory(settings.IMAGE_DIR, name, mimetype=images.MIME.get(os.path.splitext(name)[1].lower()))
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@app.get("/images/<name>")
def image_file(name):
    """A file only if this requester may see its row (see images.py); 404 for anything else, a guessed path included."""
    return _serve_image(name, is_editor())


@app.get("/admin/images/<name>")
@editor_required
def admin_image_file(name):
    """The same files for editors under /admin, where Cloudflare Access puts the sign-in."""
    return _serve_image(name, True)



# ==== Task 18: setlist.fm panel
import setlistfm  # noqa: E402


def _setlist_show(show_id, *, public):
    row = db().execute("SELECT id, status, date, date_precision, billing FROM show WHERE id = ?", (show_id,)).fetchone()
    if not row or (public and row["status"] == "upcoming"):
        raise ApiError(404, "Not found")
    return row


def _setlist_entry(show_id, lineup_id):
    """The lineup entry (id, artist name) if it is on this show; 404 otherwise."""
    row = db().execute("SELECT l.id, a.name FROM lineup l JOIN artist a ON a.id = l.artist_id "
                       "WHERE l.id = ? AND l.show_id = ?", (lineup_id, show_id)).fetchone()
    if row is None:
        raise ApiError(404, "Not found")
    return row


@app.get("/api/shows/<int:show_id>/setlist")
@public_read
def show_setlist(show_id):
    """Each linked act's setlist, fetched live (never stored). A friend following a link to an upcoming show gets
    404."""
    _setlist_show(show_id, public=True)
    return jsonify(setlistfm.panel(db(), show_id))


@app.get("/admin/api/shows/<int:show_id>/setlist")
@editor_required
def admin_show_setlist(show_id):
    """The same, for pages under /admin (whose requests carry the editor's login), upcoming shows included, plus the
    acts with no setlist linked."""
    _setlist_show(show_id, public=False)
    return jsonify(setlistfm.panel(db(), show_id, editor=True))


@app.get("/admin/api/shows/<int:show_id>/setlistfm/search")
@editor_required
def admin_setlistfm_search(show_id):
    """Without lineup_id: every act's setlist at the show's venue on its date, matched to the lineup
    ({"available", "acts", "unmatched"}). With ?lineup_id=: that act's setlists on the date by its name
    ({"available", "results"}). {"available": false} on no key or an upstream error. Links nothing."""
    show = _setlist_show(show_id, public=False)
    raw = request.args.get("lineup_id")
    entry = None
    if raw is not None:
        if not (raw.isascii() and raw.isdigit() and len(raw) <= 18):
            raise ApiError(400, "lineup_id must be a lineup entry's id.")
        entry = _setlist_entry(show_id, int(raw))
    if show["date_precision"] != "day":
        raise ApiError(400, "Searching setlist.fm needs a show with a full date.")
    try:
        if entry is not None:
            return jsonify(available=True, results=setlistfm.search(entry["name"], show["date"]))
        return jsonify(available=True, **setlistfm.find_for_show(db(), show_id))
    except setlistfm.Unavailable as e:
        app.logger.warning("setlist.fm search failed: %s", e)
        if entry is not None:
            return jsonify(available=False, results=[])
        return jsonify(available=False, acts=[], unmatched=[])


@app.put("/admin/api/shows/<int:show_id>/lineup/<int:lineup_id>/setlistfm")
@editor_required
def admin_setlistfm_link(show_id, lineup_id):
    """{"id", "url"}: this act's setlist.fm page. Only the id and the link are kept."""
    _setlist_entry(show_id, lineup_id)
    data = json_body()
    sid, url = text(data, "id", 24, required=True), text(data, "url", 500, required=True)
    if not setlistfm.valid_id(sid):
        raise ApiError(400, "id is not a setlist.fm id.")
    if not setlistfm.valid_url(url):
        raise ApiError(400, "url must be a setlist.fm page.")
    setlistfm.link(db(), lineup_id, sid, url)
    return jsonify(ok=True)


@app.delete("/admin/api/shows/<int:show_id>/lineup/<int:lineup_id>/setlistfm")
@editor_required
def admin_setlistfm_unlink(show_id, lineup_id):
    _setlist_entry(show_id, lineup_id)
    setlistfm.unlink(db(), lineup_id)
    return jsonify(ok=True)


# ==== Task 19: Fetch from a URL
import fetchurl  # noqa: E402


@app.post("/admin/api/shows/<int:show_id>/fetch-url")
@editor_required
def fetch_url_suggestions(show_id):
    """{"url"} -> what that page offers the show (fetchurl.suggestions). Fetches through the SSRF guard; writes
    nothing."""
    url = text(json_body(), "url", fetchurl.MAX_URL, required=True)
    return jsonify(fetchurl.suggestions(db(), show_id, url))


@app.post("/admin/api/shows/<int:show_id>/fetch-url/apply")
@editor_required
def fetch_url_apply(show_id):
    """{"kind": "poster"|"performer"|"source", "value", "url"} -> 201 with what was added (fetchurl.apply)."""
    data = json_body()
    kind = text(data, "kind", 20, required=True)
    value = text(data, "value", fetchurl.MAX_URL)
    url = text(data, "url", fetchurl.MAX_URL, required=True)
    return jsonify(fetchurl.apply(db(), show_id, kind, value, url)), 201


# ==== Task 20: Venue editing
import venueedit  # noqa: E402


@app.get("/admin/api/venues/<int:venue_id>/names")
@editor_required
def admin_venue_edit_view(venue_id):
    """The venue's fields and every name it has had, each with the number of shows that have it on the ticket."""
    return jsonify(venueedit.view(db(), venue_id))


@app.patch("/admin/api/venues/<int:venue_id>")
@editor_required
def admin_venue_update(venue_id):
    """Any of name, city, region, country -> the venue view plus coordinates_kept (true when the place changed and the
    venue has coordinates: offer "Locate again"). A rename keeps the old name as a former name."""
    return jsonify(venueedit.update_venue(db(), venue_id, json_body()))


@app.post("/admin/api/venues/<int:venue_id>/names")
@editor_required
def admin_venue_add_name(venue_id):
    """{"name"} -> the venue view; 201 when the name is new, 200 when the venue already had it."""
    out, added = venueedit.add_name(db(), venue_id, json_body().get("name"))
    return jsonify(out), 201 if added else 200


@app.delete("/admin/api/venues/<int:venue_id>/names")
@editor_required
def admin_venue_remove_name(venue_id):
    """{"name"} -> the venue view without it; 409 when it is the current name or a ticket uses it."""
    return jsonify(venueedit.remove_name(db(), venue_id, json_body().get("name")))


# ==== Post-v1 #43: stored setlists
# The owner's own setlists, one per act on a show (setlists.py). Reads come with the show (browse.show_detail); these
# are the editor's writes. Save and delete carry the show's version like the edit form, and answer with the new one.
import setlists  # noqa: E402


@app.post("/admin/api/lineup/<int:lineup_id>/setlist/preview")
@editor_required
def setlist_preview(lineup_id):
    """{"text"} -> {"entries": [{"title", "set_name", "encore", "note", "segue", "song_id"}]}; song_id is null for a
    song new to this act. Stores nothing."""
    return jsonify(setlists.preview(db(), lineup_id, json_body()))


@app.put("/admin/api/lineup/<int:lineup_id>/setlist")
@editor_required
def setlist_save(lineup_id):
    """{"entries", "source_label", "source_url"?, "version"} -> {"version", "setlist"}. Replaces the act's setlist."""
    return jsonify(setlists.save(db(), lineup_id, json_body()))


@app.delete("/admin/api/lineup/<int:lineup_id>/setlist")
@editor_required
def setlist_delete(lineup_id):
    """{"version"} -> {"version"}."""
    return jsonify(setlists.delete(db(), lineup_id, json_body()))


# ==== Post-v1 #44: songs
# Song counts, the artist song catalog, song pages and song merging (songs.py). Reads are served twice like Task 6's:
# /api/ for the public (editor=False), /admin/api/ for editors. The writes are the editor's.
import songs  # noqa: E402


def _t44_artist_songs(artist_id, editor):
    if not songs.artist_visible(db(), artist_id, editor=editor):
        raise ApiError(404, "Not found")
    return jsonify(songs.artist_songs(db(), artist_id))


@app.get("/api/artists/<int:artist_id>/songs")
@public_read
def api_artist_songs(artist_id):
    """The artist's songs [{"id", "title", "plays", "shows", "first", "last", "in_catalog"}], most played first."""
    return _t44_artist_songs(artist_id, False)


@app.get("/admin/api/artists/<int:artist_id>/songs")
@editor_required
def admin_artist_songs(artist_id):
    """The same list; with ?q= the artist's songs matching q, [{"id", "title", "plays"}] (the merge picker)."""
    q = text(request.args, "q", 200)
    if q is None:
        return _t44_artist_songs(artist_id, True)
    if not songs.artist_visible(db(), artist_id, editor=True):
        raise ApiError(404, "Not found")
    return jsonify(songs.search_songs(db(), artist_id, q))


@app.get("/api/songs/<int:song_id>")
@public_read
def api_song(song_id):
    return _found(songs.song_detail(db(), song_id, editor=False))


@app.get("/admin/api/songs/<int:song_id>")
@editor_required
def admin_song(song_id):
    return _found(songs.song_detail(db(), song_id, editor=True))


@app.post("/admin/api/artists/<int:artist_id>/catalog")
@editor_required
def song_catalog_add(artist_id):
    """{"text"} (one title per line) -> {"added", "already"}."""
    return jsonify(songs.set_catalog(db(), artist_id, songs.catalog_text(json_body())))


@app.delete("/admin/api/songs/<int:song_id>/catalog")
@editor_required
def song_catalog_remove(song_id):
    """-> {"id", "in_catalog": false, "deleted"}; a song with plays or an alias stays, any other goes."""
    return jsonify(songs.remove_from_catalog(db(), song_id))


@app.post("/admin/api/songs/merge")
@editor_required
def song_merge():
    """{"keep", "drop"} -> {"keep", "moved"}; the same act's songs only (400)."""
    keep, drop = _t15_pair()
    return jsonify(songs.merge_songs(db(), keep, drop))


# ==== Post-v1 #45: MusicBrainz
# Link an artist to MusicBrainz (musicbrainz.py): the editor picks from the search results, nothing links itself. The
# lookup is made by the server (the browser's connect-src is 'self'). The public artist page carries the mbid.
import musicbrainz  # noqa: E402


@app.get("/admin/api/artists/unlinked")
@editor_required
def mb_unlinked():
    """-> {"artists": [{"id", "name", "shows"}]}, the busiest first: artists without a MusicBrainz id."""
    return jsonify(artists=musicbrainz.unlinked(db()))


@app.get("/admin/api/artists/<int:artist_id>/musicbrainz/search")
@editor_required
def mb_search(artist_id):
    """-> {"candidates": [{"mbid", "name", "disambiguation", "country", "score"}], "exact": mbid or null}. 502
    "Lookup failed" when MusicBrainz can't be reached. Stores nothing."""
    return jsonify(musicbrainz.suggest(db(), artist_id))


@app.put("/admin/api/artists/<int:artist_id>/musicbrainz")
@editor_required
def mb_link(artist_id):
    """{"mbid", "disambiguation"?} -> {"id", "name", "mbid", "mb_disambiguation"}; 409 (with "artist_id") when
    another artist has the id."""
    data = json_body()
    return jsonify(musicbrainz.link(db(), artist_id, data.get("mbid"), data.get("disambiguation")))


@app.delete("/admin/api/artists/<int:artist_id>/musicbrainz")
@editor_required
def mb_unlink(artist_id):
    return jsonify(musicbrainz.unlink(db(), artist_id))


# ==== Post-v1 #47: concert watch
# Upcoming concerts by bands the owner watches (watch.py), pushed by notify.py; all editor-only. The server makes every
# outside call (Ticketmaster, Last.fm, Nominatim, the notification URL): the browser's connect-src is 'self'. Keys and
# WATCH_NOTIFY_URL never reach a response. ops/stubs-watch POSTs /admin/api/watch/run hourly with the write key.
import time as _t47_time  # noqa: E402

import watch  # noqa: E402
from common import today as _t47_today  # noqa: E402
from db import transaction as _t47_transaction  # noqa: E402


def _t47_now():
    return f"{_t47_today()} {_t47_time.strftime('%H:%M:%S')}"


@app.get("/admin/api/watch")
@editor_required
def watch_page():
    """-> {"watched": [...], "areas": [...], "sources": {"ticketmaster", "lastfm", "email", "notify"}}."""
    con = db()
    return jsonify(watched=watch.watched(con), areas=watch.list_areas(con), sources=watch.sources())


@app.get("/admin/api/watch/suggestions")
@editor_required
def watch_suggestions():
    """?min_times=N (default 1) -> {"artists": [{"artist_id", "name", "times", "last"}]} from attended shows."""
    raw = request.args.get("min_times", "1")
    if not raw.isdigit() or int(raw) < 1:
        raise ApiError(400, "min_times must be a whole number of at least 1.")
    return jsonify(artists=watch.suggest_from_history(db(), int(raw)))


@app.get("/admin/api/watch/lastfm")
@editor_required
def watch_lastfm():
    """-> {"enabled", "artists": [{"name", "playcount", "artist_id", "seen", "url"}]}; 502 when Last.fm fails."""
    return jsonify(enabled=watch.lastfm.enabled(), artists=watch.suggest_from_lastfm(db()))


@app.post("/admin/api/watch")
@editor_required
def watch_add():
    """{"name"} (made when unknown) or {"artist_id"} or {"artist_ids": [...]}, with "origin" (history, manual, lastfm;
    default manual) and "anywhere" -> 201 {"artist_ids": [...]}. Watching an artist already watched changes nothing."""
    data = json_body()
    origin = data.get("origin", "manual")
    anywhere = data.get("anywhere", False)
    if not isinstance(anywhere, bool):
        raise ApiError(400, "anywhere must be true or false.")
    con = db()
    if "artist_ids" in data:
        ids = data["artist_ids"]
        if not isinstance(ids, list) or not ids or len(ids) > 1000 or \
                not all(type(i) is int and i > 0 for i in ids):
            raise ApiError(400, "artist_ids must be a list of artist ids.")
        with _t47_transaction(con):
            out = [watch.watch_artist(con, i, origin, anywhere) for i in ids]
    elif "artist_id" in data:
        aid = data["artist_id"]
        if type(aid) is not int or aid < 1:
            raise ApiError(400, "artist_id must be an artist id.")
        out = [watch.watch_artist(con, aid, origin, anywhere)]
    else:
        out = [watch.add_watch(con, text(data, "name", watch.LEN["name"], required=True), anywhere, origin)]
    return jsonify(artist_ids=out), 201


@app.patch("/admin/api/watch/<int:artist_id>")
@editor_required
def watch_update(artist_id):
    """{"anywhere"?, "muted"?} -> the artist's watch (as GET .../watch/artists/<id>)."""
    data = json_body()
    return jsonify(watch.update_watch(db(), artist_id, data.get("anywhere"), data.get("muted")))


@app.delete("/admin/api/watch/<int:artist_id>")
@editor_required
def watch_remove(artist_id):
    watch.remove_watch(db(), artist_id)
    return jsonify(ok=True)


@app.get("/admin/api/watch/artists/<int:artist_id>")
@editor_required
def watch_artist_view(artist_id):
    """The artist page's Watch / Watching toggle and that artist's sightings."""
    return jsonify(watch.artist_watch(db(), artist_id))


@app.post("/admin/api/watch/areas")
@editor_required
def watch_area_add():
    """{"name", "lat", "lon", "radius_km"} -> 201 the area."""
    return jsonify(watch.add_area(db(), json_body())), 201


@app.delete("/admin/api/watch/areas/<int:area_id>")
@editor_required
def watch_area_remove(area_id):
    watch.remove_area(db(), area_id)
    return jsonify(ok=True)


@app.get("/admin/api/watch/sightings")
@editor_required
def watch_sightings():
    """-> {"sightings": [...]}: the new ones, soonest first, each with "have" (a show id: you have tickets)."""
    return jsonify(sightings=watch.sightings(db()))


@app.post("/admin/api/watch/sightings")
@editor_required
def watch_file_sightings():
    """The email source: {"source": "email", "events": [{"artist", "date", "venue", "city", "region"?, "country"?,
    "url"?, "note"?}]} (1 to 25) -> {"new", "seen", "skipped": [{"index", "artist", "reason"}]}."""
    return jsonify(watch.file_email(db(), json_body(), _t47_today(), _t47_now()))


@app.post("/admin/api/watch/sightings/<int:sighting_id>/add")
@editor_required
def watch_sighting_add(sighting_id):
    """Add as upcoming -> 201 {"show_id"}; 409 unless the sighting is new."""
    return jsonify(show_id=watch.add_sighting(db(), sighting_id)), 201


@app.post("/admin/api/watch/sightings/<int:sighting_id>/dismiss")
@editor_required
def watch_sighting_dismiss(sighting_id):
    watch.dismiss(db(), sighting_id)
    return jsonify(ok=True)


@app.post("/admin/api/watch/run")
@editor_required
def watch_run():
    """One check (watch.run) -> {"checked", "new", "notified"}; 409 while another is going."""
    return jsonify(watch.run(db(), _t47_now()))


# ==== Post-v1 #56: small poster images
@app.put("/admin/api/images/<int:image_id>/small")
@editor_required
def put_small_image(image_id):
    """multipart: small (the JPEG), of (the file name of the original it was made from)."""
    if request.content_length and request.content_length > images.MAX_SMALL_BYTES + 64 * 1024:
        raise ApiError(413, "That small version is over 512 KB.")
    upload = request.files.get("small")
    if upload is None:
        raise ApiError(400, "Choose an image file.")
    images.set_small(db(), image_id, upload.stream.read(images.MAX_SMALL_BYTES + 1), request.form.get("of", ""))
    return jsonify(ok=True)


# ==== Post-v1 #57: versioned static files
import assets  # noqa: E402

YEAR = 365 * 24 * 60 * 60


@app.after_request
def static_caching(resp):
    """/static/<file>?v=<its current hash> may be kept for a year; every other static request (no ?v=, a stale one, a
    file that isn't versioned such as static/vendor/) is revalidated, so it can never mix old with new."""
    if request.endpoint == "static" and resp.status_code in (200, 206, 304):
        v = request.args.get("v")
        current = v and v == assets.versions(app.static_folder).get(request.view_args["filename"])
        resp.headers["Cache-Control"] = f"public, max-age={YEAR}, immutable" if current else "no-cache"
    return resp


init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=settings.PORT)
