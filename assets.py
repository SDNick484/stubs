"""Cache busting for the shell (post-v1 #57): every ES module in static/js/ and static/style.css is addressed by a hash
of its content, so a browser can keep it for a year and still get the new one on the next page load after a deploy.

versions(static_dir)          {"js/core.js": "<10 hex of its SHA-256>", ..., "style.css": ...}. The directory is listed on
                              every call, and the files are read again only when one's mtime or size changed or one was
                              added or removed, so a long-running server never serves a stale hash.
shell(page, versions, nonce)  static/index.html with the stylesheet versioned and its one module script replaced by an
                              import map (inline, so it carries the CSP nonce), a modulepreload link for every module and
                              the versioned main.js. Modules import each other as "./core.js"; the import map turns that
                              into /static/js/core.js?v=<hash>."""
import hashlib
import json
from pathlib import Path

ENTRY = '<script type="module" src="/static/js/main.js"></script>'
STYLESHEET = 'href="/static/style.css"'

_cache = {"key": None, "versions": {}}


def versions(static_dir):
    root = Path(static_dir)
    files = sorted((root / "js").glob("*.js")) + [root / "style.css"]
    stats = [f.stat() for f in files]
    key = (str(root), *((f.name, s.st_mtime_ns, s.st_size) for f, s in zip(files, stats)))
    if key != _cache["key"]:
        _cache["versions"] = {f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()[:10]
                              for f in files}
        _cache["key"] = key
    return _cache["versions"]


def shell(page, versions, nonce):
    urls = {f"/static/{name}": f"/static/{name}?v={v}" for name, v in versions.items() if name.startswith("js/")}
    # The import map has to come before the first module is fetched (a preload counts), or the browser ignores it.
    tags = [f'<script type="importmap" nonce="{nonce}">{json.dumps({"imports": urls})}</script>']
    tags += [f'<link rel="modulepreload" href="{url}">' for url in urls.values()]
    tags.append(f'<script type="module" src="{urls["/static/js/main.js"]}"></script>')
    page = page.replace(STYLESHEET, f'href="/static/style.css?v={versions["style.css"]}"')
    return page.replace(ENTRY, "\n".join(tags))
