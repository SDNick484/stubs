"""Playwright smoke test of the Pictures panel's upload form at phone width (412 px): a file over the 8 MB limit is
refused in the browser with a message that names its size, and nothing is sent; a file within it uploads and shows.
Same setup as test_show_ui.py; skips without Playwright or Chromium unless STUBS_UI_REQUIRED=1."""
import os
import threading

import pytest

import app as stubs
import images
from conftest import WRITE_KEY, mk_show, mk_venue

REQUIRED = os.environ.get("STUBS_UI_REQUIRED") == "1"
PHONE = {"width": 412, "height": 915}
TOO_BIG = "That file is over 8 MB (12.4 MB). Save it as a JPEG or make it smaller."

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


def test_an_oversized_file_is_refused_before_upload_and_a_small_one_uploads(server, browser, con):
    show = mk_show(con, "The Paper Lanterns", "2025-07-19", mk_venue(con, "Granite Hall"))
    ctx = browser.new_context(viewport=PHONE, extra_http_headers={"X-API-Key": WRITE_KEY})
    page = ctx.new_page()
    errors, posts = [], []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: r.method == "POST" and posts.append(r.url))
    page.goto(f"{server}/admin#/show/{show}")

    form = page.locator("form.pic-upload")
    alert = form.locator(".error")
    big = b"\x89PNG\r\n\x1a\n" + bytes(12_971_514 - 8)
    form.locator('input[type="file"]').set_input_files(
        {"name": "edited.png", "mimeType": "image/png", "buffer": big})
    expect(alert).to_have_text(TOO_BIG)  # as soon as it's chosen
    alert.evaluate("p => { p.hidden = true; }")
    form.get_by_role("button", name="Upload").click()
    expect(alert).to_have_text(TOO_BIG)  # and again on Upload, without sending it
    assert posts == []
    assert images.list_images(con, show, editor=True) == []

    small = b"\xff\xd8\xff\xe0" + bytes(2048)
    form.locator('input[type="file"]').set_input_files(
        {"name": "poster.jpg", "mimeType": "image/jpeg", "buffer": small})
    expect(alert).to_be_hidden()  # a good file clears the message
    form.get_by_role("button", name="Upload").click()
    expect(page.locator('[data-panel="Pictures"] figure.pic-photo')).to_have_count(1)
    assert len(posts) == 1 and posts[0].endswith(f"/admin/api/shows/{show}/images")
    assert errors == []
    ctx.close()
