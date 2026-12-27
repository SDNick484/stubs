"""Posters, photos and stubs on a show (spec 7.9). Files sit flat in settings.IMAGE_DIR under a content-hashed name,
`<show_id>-<kind>-<sha1[:12]><ext>`; the `image` table says which show a file belongs to and who may see it. Types
are sniffed from the first bytes (no Pillow); the server resizes nothing. A poster may also have a small version
(post-v1 #56), a JPEG up to SMALL_WIDTH wide that the editor's browser makes (static/js/smallimage.js), stored as
`<show_id>-small-<sha1[:12]>.jpg` and named in image.small: it is seen by whoever may see its original, and goes with
it. Takes a sqlite3.Connection, never imports app.

Who sees what: editors see everything. Everyone else sees photos, and posters only with PUBLIC_POSTERS=1; stubs are
never public, and nothing of an upcoming show is (a public request for one is 404, never 403)."""
import hashlib
import os

import settings
from browse import SHOW_SELECT, show_row
from common import ApiError
from db import transaction

MAX_IMAGE_BYTES = 8 * 1024 * 1024
SMALL_WIDTH = 480
MAX_SMALL_HEIGHT = 2400
MAX_SMALL_BYTES = 512 * 1024
KINDS = ("poster", "photo", "stub")
MIME = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
MAX_CAPTION = 200
MAX_URL = 2000

_ORDER = "CASE kind WHEN 'poster' THEN 0 WHEN 'photo' THEN 1 ELSE 2 END, position, id"


def sniff_image(data):
    """".jpg", ".png" or ".webp" from the file's first bytes, else None."""
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def jpeg_size(data):
    """(width, height) from a JPEG's start-of-frame segment, else None."""
    if data[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xFF:  # fill byte
            at += 1
            continue
        if marker == 0xDA:  # the picture itself starts: no frame header came before it
            return None
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if at + 9 > len(data):
                return None
            return (int.from_bytes(data[at + 7:at + 9], "big"), int.from_bytes(data[at + 5:at + 7], "big"))
        length = int.from_bytes(data[at + 2:at + 4], "big")
        if length < 2:
            return None
        at += 2 + length
    return None


def check_small(data):
    """(width, height) of a usable small version: a JPEG of at most MAX_SMALL_BYTES, SMALL_WIDTH wide and
    MAX_SMALL_HEIGHT tall. 400 or 413 otherwise."""
    if len(data) > MAX_SMALL_BYTES:
        raise ApiError(413, "That small version is over 512 KB.")
    size = jpeg_size(data)
    if size is None:
        raise ApiError(400, "The small version must be a JPEG.")
    width, height = size
    if not (0 < width <= SMALL_WIDTH and 0 < height <= MAX_SMALL_HEIGHT):
        raise ApiError(400, f"The small version must be at most {SMALL_WIDTH} by {MAX_SMALL_HEIGHT} pixels.")
    return size


def _item(row, editor):
    """The public shape of an image. Editors are given the /admin path, which is what carries their sign-in when
    Cloudflare Access guards only /admin."""
    return {"id": row["id"], "kind": row["kind"], "url": _prefix(editor) + row["file"], "caption": row["caption"]}


def _prefix(editor):
    return "/admin/images/" if editor else "/images/"


def _caption(value):
    if value is not None and not isinstance(value, str):
        raise ApiError(400, "caption must be text.")
    value = (value or "").strip()
    if len(value) > MAX_CAPTION:
        raise ApiError(400, f"caption must be at most {MAX_CAPTION} characters.")
    return value or None


def _source_url(value):
    if value is None:
        return None
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        return None
    if len(value) > MAX_URL or not value.lower().startswith(("http://", "https://")):
        raise ApiError(400, "source_url must be an http or https address.")
    return value


def _unlink_if_unused(con, file):
    """Delete the file unless a row still names it (the same bytes uploaded twice share one name). None is ignored."""
    if file is None or con.execute("SELECT 1 FROM image WHERE file = ? OR small = ?", (file, file)).fetchone():
        return
    try:
        os.remove(settings.IMAGE_DIR / file)
    except FileNotFoundError:
        pass


def _write(name, data):
    """Put the bytes in IMAGE_DIR under `name`, whole or not at all."""
    settings.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = settings.IMAGE_DIR / f".{name}.part"
    tmp.write_bytes(data)
    os.replace(tmp, settings.IMAGE_DIR / name)


def _small_name(show_id, data):
    return f"{show_id}-small-{hashlib.sha1(data).hexdigest()[:12]}.jpg"


def save_image(con, show_id, kind, data, caption=None, source_url=None, small=None):
    """Store an uploaded image for a show and return the new row's id. A new poster replaces the old row and file
    (a show has one). `small` is a poster's small version; one check_small refuses is left out and the original is
    stored all the same (it can be made later). Photos and stubs go last in their order. 400 when the bytes aren't a JPEG, PNG or WebP (or the
    kind, caption or source is bad), 413 over MAX_IMAGE_BYTES, 404 for an unknown show."""
    if kind not in KINDS:
        raise ApiError(400, "kind must be poster, photo or stub.")
    if len(data) > MAX_IMAGE_BYTES:
        raise ApiError(413, "That file is over 8 MB.")
    ext = sniff_image(data)
    if ext is None:
        raise ApiError(400, "That isn't a JPEG, PNG or WebP image.")
    caption, source_url = _caption(caption), _source_url(source_url)
    if not con.execute("SELECT 1 FROM show WHERE id = ?", (show_id,)).fetchone():
        raise ApiError(404, "Not found")
    name = f"{show_id}-{kind}-{hashlib.sha1(data).hexdigest()[:12]}{ext}"
    small_name, width, height = None, None, None
    if kind == "poster" and small:
        try:
            width, height = check_small(small)
            small_name = _small_name(show_id, small)
        except ApiError:
            pass
    _write(name, data)
    try:
        if small_name:
            _write(small_name, small)
        with transaction(con):
            old = []
            if kind == "poster":
                old = [f for r in con.execute("SELECT file, small FROM image WHERE show_id = ? AND kind = 'poster'",
                                              (show_id,)) for f in r]
                con.execute("DELETE FROM image WHERE show_id = ? AND kind = 'poster'", (show_id,))
                position = 0
            else:
                position = con.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM image WHERE show_id = ? AND kind = ?",
                                       (show_id, kind)).fetchone()[0]
            iid = con.execute(
                "INSERT INTO image (show_id, kind, file, caption, source_url, position, small, small_w, small_h) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (show_id, kind, name, caption, source_url, position, small_name, width, height)).lastrowid
    except BaseException:
        _unlink_if_unused(con, name)
        _unlink_if_unused(con, small_name)
        raise
    for file in old:
        _unlink_if_unused(con, file)
    return iid


def set_small(con, image_id, data, of):
    """Give a poster its small version (or a new one). `of` is the original's file name as the browser read it: ids can
    be reused, so a poster replaced in the meantime is 409 rather than given its predecessor's picture. 404 for an
    unknown image, 400 for one that isn't a poster or bytes check_small refuses (413 when too big)."""
    width, height = check_small(data)
    with transaction(con):
        row = con.execute("SELECT show_id, kind, file, small FROM image WHERE id = ?", (image_id,)).fetchone()
        if not row:
            raise ApiError(404, "Not found")
        if row["kind"] != "poster":
            raise ApiError(400, "Only a poster has a small version.")
        if row["file"] != of:
            raise ApiError(409, "That poster has changed. Reload the page.")
        name = _small_name(row["show_id"], data)
        _write(name, data)
        con.execute("UPDATE image SET small = ?, small_w = ?, small_h = ? WHERE id = ?", (name, width, height, image_id))
    if row["small"] != name:
        _unlink_if_unused(con, row["small"])


def list_posters(con, *, editor):
    """[{"show": a show row (browse.show_row), "poster": {"id", "url", "caption", "small"}}] ("small" is {"url", "width",
    "height"}, or None when the poster has no small version) for each show with a poster this
    requester may see. Editors get every poster, upcoming shows first, then newest first (sort_date, then id). The
    public gets attended shows' posters only, and none at all unless PUBLIC_POSTERS=1 (the same rule as visible_file)."""
    if not editor and not settings.PUBLIC_POSTERS:
        return []
    where = "" if editor else " AND s.status = 'attended'"
    rows = con.execute("SELECT i.id, i.show_id, i.file, i.caption, i.small, i.small_w, i.small_h FROM image i JOIN show s ON s.id = i.show_id "
                       f"WHERE i.kind = 'poster'{where} "
                       "ORDER BY s.status = 'upcoming' DESC, s.sort_date DESC, s.id DESC").fetchall()
    out = []
    for img in rows:
        show = con.execute(f"{SHOW_SELECT} WHERE s.id = ?", (img["show_id"],)).fetchone()
        poster = _item({"id": img["id"], "kind": "poster", "file": img["file"], "caption": img["caption"]}, editor)
        poster["small"] = None
        if img["small"]:
            poster["small"] = {"url": _prefix(editor) + img["small"], "width": img["small_w"], "height": img["small_h"]}
        out.append({"show": show_row(con, show), "poster": poster})
    return out


def list_images(con, show_id, *, editor):
    """[{"id", "kind", "url", "caption"}]: poster, photos, stubs, each in order. Public: photos only, plus the poster
    with PUBLIC_POSTERS; an upcoming show has none. 404 when the show doesn't exist, or (public) is upcoming."""
    show = con.execute("SELECT status FROM show WHERE id = ?", (show_id,)).fetchone()
    if not show or (not editor and show["status"] == "upcoming"):
        raise ApiError(404, "Not found")
    rows = con.execute(f"SELECT * FROM image WHERE show_id = ? ORDER BY {_ORDER}", (show_id,)).fetchall()
    if not editor:
        shown = ("photo", "poster") if settings.PUBLIC_POSTERS else ("photo",)
        rows = [r for r in rows if r["kind"] in shown]
    return [_item(r, editor) for r in rows]


def visible_file(con, name, *, editor):
    """The file name to serve for this request, or None when no image row naming it (as its file or its small version)
    may be seen by it."""
    if not name or os.path.basename(name) != name or name.startswith("."):
        return None
    rows = con.execute("SELECT i.kind, s.status FROM image i JOIN show s ON s.id = i.show_id "
                       "WHERE i.file = ? OR i.small = ?", (name, name))
    for row in rows:
        if editor or (row["status"] != "upcoming"
                      and (row["kind"] == "photo" or (row["kind"] == "poster" and settings.PUBLIC_POSTERS))):
            return name
    return None


def get_image(con, image_id, *, editor=True):
    row = con.execute("SELECT * FROM image WHERE id = ?", (image_id,)).fetchone()
    if not row:
        raise ApiError(404, "Not found")
    return _item(row, editor)


def update_image(con, image_id, caption=None, position=None):
    """Change an image's caption (an empty one clears it) and/or its place in the order; None leaves a field alone."""
    if not con.execute("SELECT 1 FROM image WHERE id = ?", (image_id,)).fetchone():
        raise ApiError(404, "Not found")
    if position is not None and (isinstance(position, bool) or not isinstance(position, int) or position < 0):
        raise ApiError(400, "position must be a whole number, 0 or more.")
    new_caption = _caption(caption) if caption is not None else None
    with transaction(con):
        if caption is not None:
            con.execute("UPDATE image SET caption = ? WHERE id = ?", (new_caption, image_id))
        if position is not None:
            con.execute("UPDATE image SET position = ? WHERE id = ?", (position, image_id))


def delete_image(con, image_id):
    """Delete the row and its files."""
    row = con.execute("SELECT file, small FROM image WHERE id = ?", (image_id,)).fetchone()
    if not row:
        raise ApiError(404, "Not found")
    con.execute("DELETE FROM image WHERE id = ?", (image_id,))
    _unlink_if_unused(con, row["file"])
    _unlink_if_unused(con, row["small"])
