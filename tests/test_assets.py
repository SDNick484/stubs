"""Post-v1 #57: the shell versions every module and style.css by content hash (assets.py), through an import map that
carries the CSP nonce, and /static/ is kept for a year only under the current ?v=."""
import glob
import hashlib
import json
import os
import re
import shutil

import pytest

import app as stubs
import settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")
JS = sorted(os.path.basename(p) for p in glob.glob(os.path.join(STATIC, "js", "*.js")))
IMMUTABLE = "public, max-age=31536000, immutable"


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:10]


def import_map(page):
    m = re.search(r'<script type="importmap" nonce="([^"]+)">(.*?)</script>', page, re.S)
    assert m, "no import map with a nonce"
    return m.group(1), json.loads(m.group(2))["imports"]


def urls(client, path="/"):
    """{module or style.css: the URL the page asks for}."""
    page = client.get(path).get_data(as_text=True)
    found = {k.rsplit("/", 1)[1]: v for k, v in import_map(page)[1].items()}
    found["style.css"] = re.search(r'<link rel="stylesheet" href="([^"]+)"', page).group(1)
    return found


@pytest.fixture
def static_copy(tmp_path, monkeypatch):
    """A copy of static/ that the app serves from, to edit."""
    copy = tmp_path / "static"
    shutil.copytree(STATIC, copy)
    monkeypatch.setattr(stubs.app, "static_folder", str(copy))
    monkeypatch.setattr(settings, "APP_DIR", tmp_path)
    return copy


@pytest.mark.parametrize("path", ["/", "/admin"])
def test_shell_versions_every_module_and_the_stylesheet(client, path):
    page = client.get(path).get_data(as_text=True)
    imports = import_map(page)[1]
    assert imports == {f"/static/js/{f}": f"/static/js/{f}?v={digest(os.path.join(STATIC, 'js', f))}" for f in JS}
    entry = f'<script type="module" src="{imports["/static/js/main.js"]}"></script>'
    assert page.count('type="module"') == 1 and entry in page
    preloads = re.findall(r'<link rel="modulepreload" href="([^"]+)">', page)
    assert sorted(preloads) == sorted(imports.values())
    # A map that comes after the first module fetch is ignored.
    assert page.index('<script type="importmap"') < page.index('rel="modulepreload"') < page.index(entry)
    assert f'href="/static/style.css?v={digest(os.path.join(STATIC, "style.css"))}"' in page


def test_changing_a_file_changes_its_url_and_only_its(client, static_copy):
    before = urls(client)
    assert urls(client) == before
    for name, path in (("show.js", static_copy / "js" / "show.js"), ("style.css", static_copy / "style.css")):
        path.write_text(path.read_text() + "\n/* changed */\n")
        after = urls(client)
        assert after[name] != before[name]
        assert {k: v for k, v in after.items() if k != name} == {k: v for k, v in before.items() if k != name}
        before = after
    (static_copy / "js" / "brand-new.js").write_text("export {};\n")  # a module added later is mapped with no edit
    assert urls(client)["brand-new.js"].startswith("/static/js/brand-new.js?v=")


def test_a_matching_v_is_immutable_and_a_stale_or_missing_one_is_not(client, static_copy):
    url = urls(client)["show.js"]
    style = urls(client)["style.css"]
    for current in (url, style):
        r = client.get(current)
        assert r.status_code == 200 and r.headers["Cache-Control"] == IMMUTABLE, current
    for other in ("/static/js/show.js", "/static/js/show.js?v=0123456789", "/static/js/show.js?v=",
                  "/static/style.css", "/static/icon.svg", "/static/vendor/leaflet/leaflet.js?v=1"):
        r = client.get(other)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache", other
    again = client.get(url, headers={"If-None-Match": client.get(url).headers["ETag"]})
    assert again.status_code == 304 and again.headers["Cache-Control"] == IMMUTABLE

    path = static_copy / "js" / "show.js"
    path.write_text(path.read_text() + "\n// changed\n")
    assert client.get(url).headers["Cache-Control"] == "no-cache"  # the old URL, after a deploy
    assert client.get(urls(client)["show.js"]).headers["Cache-Control"] == IMMUTABLE
    assert client.get("/static/js/nope.js?v=1").status_code == 404


def test_the_shell_is_revalidated_and_its_nonce_is_fresh(client):
    a, b = client.get("/"), client.get("/")
    assert a.headers["Cache-Control"] == "no-cache"
    nonces = [import_map(r.get_data(as_text=True))[0] for r in (a, b)]
    assert nonces[0] != nonces[1]
    for r, nonce in zip((a, b), nonces):
        assert f"script-src 'self' 'nonce-{nonce}';" in r.headers["Content-Security-Policy"]


@pytest.mark.parametrize("path", ["/", "/admin", "/admin/"])
def test_the_csp_allows_no_inline_script_but_the_nonced_import_map(client, path):
    r = client.get(path)
    page, csp = r.get_data(as_text=True), r.headers["Content-Security-Policy"]
    assert "unsafe" not in csp and "style-src 'self';" in csp
    assert re.search(r"script-src 'self' 'nonce-[\w-]{20,}';", csp)
    inline = [attrs for attrs in re.findall(r"<script\b([^>]*)>", page) if " src=" not in attrs]
    assert inline == [f' type="importmap" nonce="{import_map(page)[0]}"']


def test_only_the_shell_gets_a_nonce(client):
    for path in ("/api/session", "/admin/api/session", "/manifest.json", "/healthz", "/nope", "/static/js/main.js"):
        assert "nonce" not in client.get(path).headers["Content-Security-Policy"], path
