"""Post-v1 #57: layout shift of the public show, artist and venue pages on a 390x844 phone. Every layout-shift entry
counts (phone emulation marks early ones hadRecentInput). The API is slowed a little so content that arrives after the
first paint really does arrive after it. Same setup as test_show_ui.py; skips without Playwright or Chromium unless
STUBS_UI_REQUIRED=1."""
import io
import os
import struct
import threading
import time
import zlib

import pytest

import app as stubs
from conftest import WRITE_KEY, mk_artist, mk_show, mk_venue

REQUIRED = os.environ.get("STUBS_UI_REQUIRED") == "1"
PHONE = {"width": 390, "height": 844}
API_DELAY = 0.2

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - depends on the machine
    if REQUIRED:
        raise
    pytest.skip("playwright is not installed", allow_module_level=True)

OBSERVE = """
window.__shifts = [];
new PerformanceObserver(list => {
  for (const e of list.getEntries()) {
    window.__shifts.push({ value: e.value, at: e.startTime,
      moved: (e.sources || []).map(s => (s.node && (s.node.className || s.node.nodeName)) || "?") });
  }
}).observe({ type: "layout-shift", buffered: true });
"""


@pytest.fixture
def server(monkeypatch):
    from werkzeug.serving import make_server
    inner = stubs.app.wsgi_app

    def slow_api(environ, start_response):
        path = environ["PATH_INFO"]
        if path.startswith(("/api/", "/images/")) and path != "/api/session":
            time.sleep(API_DELAY)
        return inner(environ, start_response)

    monkeypatch.setattr(stubs.app, "wsgi_app", slow_api)
    srv = make_server("127.0.0.1", 0, stubs.app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    t.join(timeout=5)


@pytest.fixture
def browser():
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - no usable Chromium here
            if REQUIRED:
                raise
            pytest.skip(f"Chromium won't launch: {e}")
        yield b
        b.close()


def photo(width=1200, height=900):
    """A plain grey PNG, big enough to take up room on the page."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    rows = b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def seed(con):
    """A venue with eight shows; the newest has a photo and a stored setlist per act."""
    v = mk_venue(con, "Granite Hall", city="Oakland", region="CA", country="US")
    shows = [mk_show(con, "Cold Harbor", f"201{n}-05-01", v,
                     lineup=(("Cold Harbor", "headliner"), ("Marigold Static", "opener"))) for n in range(8)]
    songs = ["Lantern Light", "Tidewater", "Paper Boats", "Northbound", "Glass Orchard", "Slow Signal", "Driftwood",
             "Copper Sky", "Night Ferry", "Low Winter", "Salt Road", "Embers"]
    client = stubs.app.test_client()
    headers = {"X-API-Key": WRITE_KEY}
    show = shows[-1]
    for row in con.execute("SELECT id FROM lineup WHERE show_id = ? ORDER BY position", (show,)).fetchall():
        path = f"/admin/api/lineup/{row['id']}/setlist"
        entries = client.post(f"{path}/preview", json={"text": "\n".join(songs)}, headers=headers).get_json()["entries"]
        version = con.execute("SELECT version FROM show WHERE id = ?", (show,)).fetchone()["version"]
        r = client.put(path, json={"entries": entries, "source_label": "typed", "version": version}, headers=headers)
        assert r.status_code == 200, r.get_json()
    r = client.post(f"/admin/api/shows/{show}/images", headers=headers, content_type="multipart/form-data",
                    data={"kind": "photo", "file": (io.BytesIO(photo()), "night.png")})
    assert r.status_code == 201, r.get_json()
    return v, shows[-1], mk_artist(con, "Cold Harbor")


def layout_shift(browser, url, ready):
    """The sum of every layout-shift entry once `ready` is on screen and the page has settled, and the entries."""
    ctx = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True, device_scale_factor=3)
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script(OBSERVE)
    page.goto(url)
    page.wait_for_selector(ready)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)
    shifts = page.evaluate("window.__shifts")
    assert errors == []
    ctx.close()
    return sum(s["value"] for s in shifts), shifts


@pytest.mark.parametrize("kind, ready", [
    ("show", ".show-step >> visible=true"),
    ("artist", ".artist-songs .song-list >> visible=true"),
    ("venue", ".show-row >> visible=true"),
])
def test_layout_shift_is_under_a_tenth(server, browser, con, kind, ready):
    venue, show, artist = seed(con)
    ids = {"show": show, "artist": artist, "venue": venue}
    total, shifts = layout_shift(browser, f"{server}/#/{kind}/{ids[kind]}", ready)
    print(f"layout shift {kind}: {total:.3f}")
    assert total < 0.1, shifts
