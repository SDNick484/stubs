# Stubs code map

Where everything in Stubs lives: every module with its functions, routes, and status codes, every JS module's
exports, the schema decisions, and the build status. Agents: open this when you need to find where something lives,
and add to it when you add a module, a route, or a schema version. The rules are in [`CLAUDE.md`](../CLAUDE.md).

## Build status

**Status:** Built: Task 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20. Post-v1: #43, #44, #45, #46, #47, #56, #57, #65.

## Layout

```
app.py            Flask object, access (access_identity, lan_host, cross_site, is_editor, editor_required,
                  public_read), the security-header hook, error handlers, every route. Task 1's routes: /, /admin,
                  /manifest.json, /robots.txt, /healthz, /api/session, /admin/api/session. Section markers
                  `# ==== Task N: <name>` for each later task.
assets.py         versioned static files (post-v1 #57): versions(static_dir) (content hashes of js/*.js, found by
                  listing the directory, and style.css; re-read only when a file's mtime or size changes), shell(page,
                  versions, nonce) (import map, modulepreload links, versioned main.js and stylesheet); app.py's _shell
                  and static_caching (under "Post-v1 #57") use them
settings.py       environment config, read once at import after /etc/conf.d/stubs and ./.env (keys not already set)
db.py             SCHEMA (v6, spec section 5), SCHEMA_VERSION, connect(), transaction(), migrate() (MIGRATIONS: _to_v1,
                  _to_v2 moves v1's per-show setlist_link onto lineup entries, _to_v3 adds _V3_SCHEMA's stored-setlist
                  tables, _to_v4 adds artist.mbid / mb_disambiguation, _to_v5 adds _V5_SCHEMA's concert watch tables,
                  _to_v6 adds image.small / small_w / small_h),
                  db() (per request, in g), close_db(), init_db()
common.py         ApiError, json_body, text, norm, venue_norm, parse_date, period_end, today
csvimport.py      parse_csv(bytes) -> Proposals (UTF-8/BOM or cp1252, any CRLF), split_billing, parse_city, US_STATES,
                  CA_PROVINCES (spec 7.3 step 1); tests/fixtures/concerts.csv is its invented sample, reused by Task 4
records.py        write-side core taking a Connection: resolve_artist (mbid, then norm, then aliases), get_or_create_artist
                  (a new artist stores an act's mbid)/venue/run, find_venue,
                  create_show, add_lineup_entry, add_source, delete_show (unlinks image files); songs (#43):
                  resolve_song(con, artist_id, title) (song.norm, then song_alias.norm, within the artist),
                  get_or_create_song, drop_unused_songs(con, artist_ids) (not played, not in_catalog, no alias),
                  move_setlist_songs (a renamed lineup entry's setlist follows it). Bad input is ApiError
browse.py         the browse reads (Task 6): show_row (the Show row contract, from a SHOW_SELECT row), list_shows,
                  show_detail (each lineup entry carries its stored `setlist` or None), artist_detail, venue_detail,
                  years, city_detail; each served at /api/ (editor=False,
                  whoever asks) and /admin/api/ (editor=True). Public: attended shows only, no editor-only field;
                  an upcoming show, and an artist, venue or city with no attended show, is None -> 404 "Not found".
                  Lists newest first (editors' upcoming shows first). City paths: /api/cities/<country>/<region>/<city>,
                  a missing country or region written "-" (/api/cities/FR/-/Lyon), matched case-insensitively
stats.py          stats(con): totals, shows per year, top artists/venues/cities/songs (attended only; top_songs is #44); GET /api/stats
people.py         companions (editor-only): list_people, create_person, companions, set_companions, person_shows
geocode.py        Nominatim lookup (1 req/s, UA, 10 s), locate_venue, set_coords, missing_coords (Task 16); its
                  front end is static/js/venues.js (#/admin/venues, the "Not on the map" card)
setlistfm.py      setlist.fm client (Task 18, per act since #40): search(artist, date), search_venue(venue, city, date),
                  find_for_show(con, show_id) (venue + date, matched to the lineup through resolve_artist; links
                  nothing), fetch_setlist(id) (1 h in-memory cache, never stored), link/unlink/linked(con, lineup_id)
                  (setlist_link: id and url only), panel(con, show_id, editor=) (each linked act, lineup order),
                  Unavailable. Routes in app.py: GET .../shows/<id>/setlist, GET /admin/api/shows/<id>/setlistfm/search
                  [?lineup_id=], PUT/DELETE /admin/api/shows/<id>/lineup/<lineup_id>/setlistfm
images.py         posters, photos, stubs (spec 7.9): MAX_IMAGE_BYTES, sniff_image, save_image, list_images, update_image,
                  delete_image, visible_file (who may see a file), list_posters (the posters page: GET /api/posters and
                  /admin/api/posters); routes in app.py under Task 17. Small poster versions (post-v1 #56): SMALL_WIDTH,
                  MAX_SMALL_HEIGHT, MAX_SMALL_BYTES, jpeg_size, check_small, set_small (PUT
                  /admin/api/images/<id>/small, under "Post-v1 #56"); save_image takes `small`. The server resizes
                  nothing: the editor's browser makes them. list_posters gives each poster "small" or None
merge.py          merge_artists, merge_venues (atomic; aliases and former names kept, shows' version bumped; an artist
                  merge folds songs by title/alias and moves a folded entry's stored setlist like its setlist_link),
                  search_artists, search_venues (GET /admin/api/artists|venues?q=, also Task 11's venue picker); an artist merge
                  keeps the kept artist's MusicBrainz id, else takes the dropped one's
musicbrainz.py    MusicBrainz links (#45): search(name) (1 req/s, UA, 10 s; 502 "Lookup failed"), exact(name, candidates),
                  suggest(con, id), link (400 bad UUID, 409 with `artist_id`), unlink, unlinked; routes in app.py under
                  Post-v1 #45: GET /admin/api/artists/unlinked, GET .../artists/<id>/musicbrainz/search, PUT/DELETE
                  .../artists/<id>/musicbrainz. Public artist detail has `mbid`; `mb_disambiguation` is editors only
imports.py        import batches (spec 7.3 steps 2-4): validate_proposal, match, create_batch, batch_view (the review
                  shape Task 5 reads), update_row, apply_batch (one IMMEDIATE transaction; a second apply is 409),
                  discard_batch, pending_batches; routes in app.py under Task 4 at /admin/api/imports and
                  /admin/api/import-rows/<id>
confirm.py        the to-confirm list (Task 13): to_confirm(con), confirm(con, kind, id, source_label, source_url);
                  routes GET /admin/api/to-confirm, POST /admin/api/to-confirm/confirm in app.py
upcoming.py       upcoming shows (Task 14): due(con, today), upcoming(con), resolve(con, show_id, went) (went -> attended,
                  version bumped; not went -> records.delete_show; 409 if not upcoming); routes in app.py
map.py            venue_points(con, year=None), unmapped_count(con, year=None): attended shows grouped by venue
                  (coordinates only) for GET /api/map?year= (Task 9)
fetchurl.py       fetch from a URL (spec 7.12) behind the SSRF guard: check_host (every resolved address public;
                  inet_aton spellings and IPv4-in-IPv6 unmasked), safe_fetch (http.client pinned to the checked
                  address, 5 redirects each re-checked, 5 s, 2 MB), extract (og:image, og:title, JSON-LD Event),
                  suggestions, apply (poster, performer, source). Routes in app.py; tests patch _open and getaddrinfo
editing.py        show editing (Task 11): create, update_show (version-checked, 409 STALE), set_lineup, delete,
                  add_show_source, remove_source, list_runs; routes in app.py (POST/PATCH/DELETE
                  /admin/api/shows[/<id>], PUT .../lineup, sources, GET /admin/api/runs)
setlists.py       stored setlists (post-v1 #43): parse_setlist(text) (the paste parser: numbering, headings, encores,
                  segues, notes; 400 naming the line), preview, save (version-checked, bumps it; songs made per act),
                  delete, for_show(con, show_id, editor=) (what show_detail adds; source_label/url for editors only);
                  routes in app.py under "Post-v1 #43": POST /admin/api/lineup/<id>/setlist/preview, PUT and DELETE
                  /admin/api/lineup/<id>/setlist. 409 "Add a setlist after the show." on an upcoming show
songs.py          song counts and catalog (post-v1 #44): artist_songs(con, artist_id), never_heard, song_detail(con, id,
                  editor=), search_songs, parse_catalog, set_catalog (-> added/already), remove_from_catalog (a song with
                  plays or an alias stays, any other goes), merge_songs (same act only, 400; entries and aliases move,
                  the dropped title becomes an alias, shows' version bumped). A play is a setlist entry on an attended
                  show; a song is visible when played or in_catalog (public: also its artist has an attended show, else
                  404). Aliases are returned as norms. Routes in app.py under "Post-v1 #44": GET /api/artists/<id>/songs,
                  /api/songs/<id> (and under /admin/api/; ?q= searches), POST /admin/api/artists/<id>/catalog,
                  DELETE /admin/api/songs/<id>/catalog, POST /admin/api/songs/merge
watch.py          concert watch (post-v1 #47, editor-only): suggest_from_history(con, min_times), suggest_from_lastfm,
                  add_watch (resolve_artist, MBID first, else a new never-seen artist), watch_artist, update_watch,
                  remove_watch (a watch-only artist goes too), watched, artist_watch, add_area/list_areas/remove_area,
                  distance_km/near (haversine), locate (a known venue, else geocode.lookup venue then city), have
                  (imports.match "have": "You have tickets", never pushed), sightings, add_sighting (an upcoming show,
                  headliner, source labelled with the source), dismiss, file_email (the email source), run(con, now,
                  limit=40) (oldest last_checked first, BUDGET 40 s, a lock row `watch_run` in meta: 409 while one is
                  going; expired and vanished sightings deleted; then notify). Routes in app.py under "Post-v1 #47":
                  /admin/api/watch[/<artist_id>|/suggestions|/lastfm|/artists/<id>|/areas[/<id>]|/sightings[/<id>/add|
                  /dismiss]|/run]
ticketmaster.py   Discovery API client (#47): events(name, mbid, today) (UA, 10 s, 5 req/s; music, upcoming, not
                  cancelled; an attraction is the artist by MusicBrainz id when both have one, else exact norm; 502
                  "Lookup failed", never the key)
lastfm.py         Last.fm client (#47): top_artists(user) (user.gettopartists by API key, no login; 1 req/s; 502)
notify.py         concert watch pushes (#47): payload(items, fmt) (ntfy: text + Title/Click headers; json: {"title",
                  "message", "items"}), push, notify_new(con, items) (sets notified_at only after a successful push)
venueedit.py      venue editing (Task 20): view, update_venue (name/city/region/country; a rename keeps the old name,
                  coordinates kept), add_name, remove_name (409 for the current name, a name a ticket uses, or a name
                  another venue in the city has); routes in app.py under Task 20 at /admin/api/venues/<id>[/names]
mcp_server.py     the MCP server (post-v1 #46, docs/mcp-setup.md): StubsClient (JSON over HTTP to STUBS_URL with one
                  key), write_level/service_key/startup_problem/client_for (from an env mapping), the read tools
                  find_artist, times_seen, search_shows, get_show, get_stats, upcoming_shows, to_confirm, songs_heard,
                  song_count, never_heard, and at STUBS_MCP_WRITES=import import_shows (POST /admin/api/imports; returns
                  counts and review_link /admin#/admin/import/<id>) and list_imports; build_server(writes=), TOOL_HINTS,
                  instructions_for; `python mcp_server.py` is stdio. Copies common.norm/venue_norm (_norm, _venue_norm)
mcp_http.py       the stubs-mcp service: Streamable HTTP on MCP_HTTP_BIND:MCP_HTTP_PORT (127.0.0.1:8774) at
                  MCP_HTTP_PATH (/stubs/mcp) behind Cloudflare Access (CF_TEAM_DOMAIN, CF_ACCESS_AUD,
                  MCP_ALLOWED_EMAILS, MCP_PUBLIC_HOSTS); /healthz follows Stubs' own; main() refuses unsafe settings
mcp_remote.py     verbatim copy of SDNick484/mcp-server-shared src/mcp_shared/remote.py (header: source commit and
                  upstream-sha256); never edited here
requirements-mcp.txt  the stubs-mcp venv's pins (the app's own dependencies stay apk-only)
docs/mcp-setup.md the tools, keys and write levels, the stubs-mcp settings, tunnel and Access setup, rollback
static/           index.html (the shell; / and /admin fill in __APP_NAME__), style.css (markers `/* ==== Task N */`),
                  manifest.json (GET /manifest.json sets name and short_name), icon.svg, robots.txt
static/js/        hash-routed ES modules, no build step: main.js (router, header, document.title; route(),
                  headerLink(); markers `// ==== Task N`), core.js (esc, fmtDate, placeLabel, roleLabel,
                  renderShowRow, parseHash, matchRoute, pickRoute; no DOM at import), api.js (get, send, ApiError),
                  registry.js (registerShowPanel, registerAdminCard, showPanels, adminCards), admin.js (#/admin)
  stats.js        #/stats: renderBars, cityHref, renderStats
  posters.js      #/posters (header link Posters, order 62): the grid of show posters, renderPosters, showPosters;
                  cards use the small version (with width and height), and editors get "Make small versions" (#56)
  smallimage.js   a poster's small version, made on a canvas (#56): smallSize, makeSmall (no CSP change:
                  createImageBitmap); used on upload by images.js and by posters.js
  companions.js   the With show panel (order 40) and #/admin/people
  venueedit.js    #/admin/venue/<id>/edit and the "Edit venue" link on the venue page under /admin: renderNameRow,
                  renderVenueForm, changedFields
  venues.js       #/admin/venues and the "Not on the map" admin card (order 40)
  setlist.js      the Setlist show panel (order 20): each linked act's set; editors get Find setlists (confirm the
                  ticked acts) and Find per act. renderPanelBody, renderAct, renderShowMatches, defaultPick,
                  renderResults
  setlists.js     the Setlists show panel (order 15, #43): the owner's setlists from the show detail, by set and
                  encore; editors get Add setlist / Edit (paste, Preview with new songs tagged, source, Save) and an
                  inline Delete. renderSets, groupEntries, setlistText, renderPreview, renderPanelBody,
                  renderSetlistsPanel
  songs.js        #/song/<id> and, around the artist page (main.js wraps Task 8's showArtist), "Songs heard" and "Never
                  heard" (#44); editors paste the catalog, merge a song ("Merge 'X' into 'Y'? 3 plays move.").
                  The page stays hidden until artist and songs are both
                  drawn (#57). heardLabel, renderHeard, renderNeverHeard, renderMergeConfirm, renderPlay, renderSong, showSong
  images.js       the Pictures show panel (order 10): groupImages, renderPictures, renderPicturesPanel, MAX_IMAGE_BYTES,
                  uploadProblem (a file over the limit is refused before upload; tests/test_images.py keeps it equal)
  musicbrainz.js  the artist page's MusicBrainz link and editor Link / Change / Unlink, #/admin/artists (Suggest, Suggest for
                  all unlinked, Link all exact) and the "Artists without a MusicBrainz link (N)" card (order 45):
                  renderMbBlock, mountMbControls, renderSuggestion, renderCandidate, renderMergeLink
  merge.js        #/admin/merge (also `?keep=<id>&drop=<id>` preselects two artists): renderMergeConfirm, renderPick
  confirm.js      #/admin/confirm and the To confirm admin card (order 20): renderConfirmItem, renderConfirmPage,
                  renderConfirmCard
  didyougo.js     the "Did you go?" (order 10) and "Coming up" (order 15) admin cards: renderDue, renderUpcoming
  show.js         #/show/<id>: renderLineup, renderSources, renderShow, drawPanels (each panel isolated), renderShowPage (Previous / Next hidden until the
                  panels are drawn, at most 3 s, #57)
  pages.js        #/artist/:id, #/venue/:id, #/year/:yyyy, #/city/:country/:region/:city: renderArtistSummary,
                  renderVenueSummary
  home.js         #/: map, year strip, show list; renderYearStrip, renderUnmapped, renderPopup
  leaflet-loader.js  loadLeaflet(): loads the vendored Leaflet and markercluster once, resolves with window.L
  urlfetch.js     the "From a link" show panel (editor-only, order 50): renderSuggestions
  imports.js      #/admin/import, #/admin/import/<id> and the Imports waiting admin card (order 30): renderImportRow,
                  renderGroups
  edit.js         #/admin/show/new, #/admin/show/<id>/edit, the Edit show panel (order 0), "+ Show" header link
  watch.js        concert watch (#47): the "New near you (N)" admin card (order 12; Add as upcoming / Dismiss),
                  #/admin/watch, the "Watch" header link and, around the artist page (main.js wraps #44's wrapper),
                  Watch / Watching. seenLabel, renderSighting, renderWatchedRow, renderLastfm, renderSources,
                  renderArtistWatch, parseNumber, showArtistWithWatch
static/vendor/    pinned third-party files (README.md lists them): leaflet/ 1.9.4 (BSD-2-Clause),
                  markercluster/ 1.5.3 (MIT); exempt from the static/js/ rules
tests/            conftest.py + one test file per module; test_privacy.py (public walk), test_hygiene.py,
                  test_frontend.py (shell, CSP and escaping scans), test_installer_static.py, test_shell_ui.py
                  (Playwright), frontend.test.mjs (node --test); test_mcp_server.py (the tools, through the Flask test
                  client) and test_mcp_http.py (stubs-mcp, Access, the mcp_remote.py sha256), the MCP job's; test_release_static.py
                  (deploy/, the installer's payload and COMMIT, /healthz)
deploy/           ha-deploy's release mode (#65; "Deployment" in CLAUDE.md): app.toml (the manifest), build.sh (the one list of
                  what the app needs to run: every top-level *.py, requirements-mcp.txt, static/), stubs.initd (the
                  stubs init script), rehearse.sh (the CI job release); tests/test_release_static.py
installer/        setup-head.sh (the installer's text), build.sh (head + base64 tarball of what deploy/build.sh ships,
                  plus README.md, .env.example, ops/, deploy/stubs.initd and COMMIT -> dist/setup-stubs.sh)
ops/              stubs-backup (nightly `sqlite3 .backup` + images tarball, 0600 in /var/backups/stubs, 14 days);
                  stubs-watch (#47, hourly: busybox wget POST 127.0.0.1:$PORT/admin/api/watch/run with STUBS_API_KEY
                  from /etc/conf.d/stubs; nothing without the key, or without TICKETMASTER_API_KEY and WATCH_NOTIFY_URL)
.env.example      every setting, with its default
```

Add each new module to this list when it lands.

## Schema decisions

- Schema decisions (v1, plus v2's per-act `setlist_link`, v3's stored setlists and v4's MusicBrainz columns): names match through `artist.norm`
  (UNIQUE) and `artist_alias.norm`; every name a venue has had is a `venue_name` row (`UNIQUE(norm, venue_id)`, norm =
  `venue_norm`), the current one included. `show.date` is `YYYY`, `YYYY-MM` or `YYYY-MM-DD` with `date_precision` and
  `sort_date` (first day of the period) from `common.parse_date`. `ON DELETE CASCADE` from `lineup`, `source`,
  `show_person`, `image` to `show`, from `source` and `setlist_link` (one per lineup entry, schema v2) to `lineup`, and
  from `import_row` to `import_batch`; `import_row.match_show_id` is set to NULL when its show is deleted. Artists,
  venues, runs and people are never cascaded: a venue or artist still in use can't be deleted (merge first). Schema v3
  (#43): `song(id, artist_id, title, norm, in_catalog, created_at, updated_at)` `UNIQUE(artist_id, norm)` (a song is the
  performing act's; `in_catalog` is for #44), `song_alias(artist_id, norm, song_id)` PRIMARY KEY `(artist_id, norm)`,
  `setlist(lineup_id PRIMARY KEY, source_label, source_url, created_at, updated_at)` (one per lineup entry, cascades
  from `lineup`), `setlist_entry(id, lineup_id, position, set_name, encore, song_id, note, segue)` `UNIQUE(lineup_id,
  position)` (cascades from `setlist`). Songs are never cascaded: writers that drop setlist entries call
  `records.drop_unused_songs`. Schema v4 (#45): `artist.mbid TEXT` (NULL allowed, unique where set via the
  partial index `artist_mbid`; lowercase UUID) and `artist.mb_disambiguation TEXT` (MusicBrainz's note, shown to editors
  only). Schema v6 (#56): `image.small` (a file name in IMAGE_DIR, a poster's small version, NULL without one),
  `image.small_w`, `image.small_h`; a small file is seen by whoever may see its original and is removed with it, so
  anything that drops image rows must drop both files. Schema v5 (#47, concert watch, editor-only): `watch(artist_id PRIMARY KEY, origin, anywhere, muted,
  last_checked, created_at)` (origin history/manual/lastfm; never cascaded, merge_artists moves it: both watched keeps
  the kept row, `anywhere` either), `watch_area(id, name, lat, lon, radius_km, created_at)`, `sighting(id, artist_id,
  source, source_event_id, date, venue, city, region, country, lat, lon, url, on_sale, note, status, first_seen,
  last_seen, notified_at)` `UNIQUE(source, source_event_id)`, cascading from `artist` (source ticketmaster/bandsintown/
  email, status new/dismissed/added; deleted the day after its date and when its source stops returning it). A run
  holds the `meta` row `watch_run`. Timestamps are SQLite `CURRENT_TIMESTAMP` text.
