"""Playwright smoke test of small poster versions (post-v1 #56) at phone width (412 px), in a real browser under the
real CSP: an upload sends a small JPEG along, "Make small versions" covers a poster without one, and the Posters page
then asks for the small files only. Same setup as test_show_ui.py; skips without Playwright or Chromium unless
STUBS_UI_REQUIRED=1."""
import os
import struct
import threading
import zlib

import pytest

import app as stubs
import images
import settings
from conftest import WRITE_KEY, mk_show, mk_venue

REQUIRED = os.environ.get("STUBS_UI_REQUIRED") == "1"
PHONE = {"width": 412, "height": 915}

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - depends on the machine
    if REQUIRED:
        raise
    pytest.skip("playwright is not installed", allow_module_level=True)


@pytest.fixture
def server():
    from werkzeug.serving import make_server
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


def png(width, height, shade):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = (b"\x00" + bytes([shade, 40, 90]) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def test_small_versions_are_made_and_the_posters_page_asks_only_for_them(server, browser, con):
    venue = mk_venue(con, "Granite Hall")
    uploaded = mk_show(con, "The Paper Lanterns", "2025-07-19", venue)
    older = mk_show(con, "Marigold Static", "2021-08-01", venue)
    images.save_image(con, older, "poster", png(1200, 1800, 200))  # as the server saves a fetched one: no small file

    ctx = browser.new_context(viewport=PHONE, extra_http_headers={"X-API-Key": WRITE_KEY})
    page = ctx.new_page()
    errors, fetched = [], []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: "/images/" in r.url and r.method == "GET" and r.resource_type == "image"
            and fetched.append(r.url.rsplit("/", 1)[1]))

    # an upload from the show page sends a small version with the original
    page.goto(f"{server}/admin#/show/{uploaded}")
    form = page.locator("form.pic-upload")
    form.locator('select[name="kind"]').select_option("poster")
    form.locator('input[type="file"]').set_input_files(
        {"name": "poster.png", "mimeType": "image/png", "buffer": png(960, 1280, 30)})
    form.get_by_role("button", name="Upload").click()
    expect(page.locator('[data-panel="Pictures"] figure.pic-poster')).to_have_count(1)
    row = con.execute("SELECT * FROM image WHERE show_id = ?", (uploaded,)).fetchone()
    assert (row["small_w"], row["small_h"]) == (480, 640)
    assert images.jpeg_size((settings.IMAGE_DIR / row["small"]).read_bytes()) == (480, 640)

    # the older one shows its original until the button is pressed
    page.goto(f"{server}/admin#/posters")
    cards = page.locator(".poster-card img")
    expect(cards).to_have_count(2)
    expect(cards.nth(1)).to_have_attribute("src", images.list_posters(con, editor=True)[1]["poster"]["url"])
    page.get_by_role("button", name="Make small versions (1)").click()
    expect(page.locator(".poster-tools")).to_have_count(0)
    made = con.execute("SELECT * FROM image WHERE show_id = ?", (older,)).fetchone()
    assert (made["small_w"], made["small_h"]) == (480, 720)

    # a fresh visit asks for the small files and nothing else, and each card knows its size
    fetched.clear()
    page.reload()
    expect(cards).to_have_count(2)
    for i in range(2):
        cards.nth(i).scroll_into_view_if_needed()
        expect(cards.nth(i)).to_have_js_property("complete", True)
        expect(cards.nth(i)).to_have_js_property("naturalWidth", 480)
    expect(cards.nth(0)).to_have_attribute("width", "480")
    expect(cards.nth(1)).to_have_attribute("height", "720")
    assert sorted(set(fetched)) == sorted([row["small"], made["small"]])
    assert errors == []
    ctx.close()
