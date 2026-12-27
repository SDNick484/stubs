"""Post-v1 #56: small poster versions. The browser makes them; here they are minimal JPEG headers of a given size."""
import io
import os
import re
import struct
from pathlib import Path

import pytest

import db
import images
import records
import settings
from common import ApiError
from conftest import mk_show, mk_venue


def jpeg(seed=0, width=480, height=640, pad=0):
    """The start of a JPEG: SOI, an APP0 segment, a baseline frame header, then filler and EOI."""
    app0 = b"\xff\xe0\x00\x10JFIF\x00" + bytes([seed % 256]) * 9
    sof = b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", height, width) + b"\x03" + bytes(9)
    return b"\xff\xd8" + app0 + sof + bytes(pad) + b"\xff\xd9"


ORIGINAL = jpeg(1, 2400, 3200)


@pytest.fixture
def show(con):
    return mk_show(con, "The Paper Lanterns", "2025-07-19", mk_venue(con, "Granite Hall"))


def files():
    return sorted(os.listdir(settings.IMAGE_DIR)) if settings.IMAGE_DIR.exists() else []


def row(con, image_id):
    return con.execute("SELECT * FROM image WHERE id = ?", (image_id,)).fetchone()


def upload(c, show_id, data, small=None, kind="poster"):
    form = {"file": (io.BytesIO(data), "p.jpg"), "kind": kind}
    if small is not None:
        form["small"] = (io.BytesIO(small), "small.jpg")
    return c.post(f"/admin/api/shows/{show_id}/images", data=form, content_type="multipart/form-data")


def put(c, image_id, data, of):
    return c.put(f"/admin/api/images/{image_id}/small", data={"small": (io.BytesIO(data), "small.jpg"), "of": of},
                 content_type="multipart/form-data")


def test_jpeg_size():
    assert images.jpeg_size(jpeg(width=480, height=700)) == (480, 700)
    assert images.jpeg_size(b"\xff\xd8\xff\xe0\x00\x02\xff\xda\x00\x02") is None  # no frame header
    assert images.jpeg_size(b"\xff\xd8\xff\xc0\x00\x11\x08") is None  # cut short
    assert images.jpeg_size(b"\xff\xd8\xff\xe0\x00\x00") is None  # impossible length
    assert images.jpeg_size(b"\x89PNG\r\n\x1a\n") is None


def test_upload_stores_the_small_file_and_its_size(editor, con, show):
    iid = upload(editor, show, ORIGINAL, small=jpeg(2, 480, 640)).get_json()["id"]
    r = row(con, iid)
    assert re.fullmatch(rf"{show}-small-[0-9a-f]{{12}}\.jpg", r["small"])
    assert (r["small_w"], r["small_h"]) == (480, 640)
    assert files() == sorted([r["file"], r["small"]])
    item = editor.get("/admin/api/posters").get_json()[0]["poster"]
    assert item["small"] == {"url": f"/admin/images/{r['small']}", "width": 480, "height": 640}
    assert item["url"] == f"/admin/images/{r['file']}"
    # the show page keeps the original
    assert editor.get(f"/admin/api/shows/{show}/images").get_json()[0]["url"] == item["url"]


@pytest.mark.parametrize("small", [
    b"hello", b"\x89PNG\r\n\x1a\n" + bytes(20), jpeg(2, 481, 640), jpeg(2, 480, 2401), jpeg(2, 0, 10),
    jpeg(2, pad=images.MAX_SMALL_BYTES),
])
def test_an_unusable_small_file_is_left_out_of_an_upload(editor, con, show, small):
    r = upload(editor, show, ORIGINAL, small=small)
    assert r.status_code == 201
    assert row(con, r.get_json()["id"])["small"] is None
    assert len(files()) == 1


def test_only_a_poster_keeps_a_small_file(editor, con, show):
    iid = upload(editor, show, ORIGINAL, small=jpeg(2), kind="photo").get_json()["id"]
    assert row(con, iid)["small"] is None and len(files()) == 1


def test_the_biggest_original_still_uploads_with_a_small_file(editor, show):
    big = ORIGINAL + bytes(images.MAX_IMAGE_BYTES - len(ORIGINAL))
    assert upload(editor, show, big, small=jpeg(2, pad=200_000)).status_code == 201


def test_put_adds_and_replaces_a_small_file(editor, con, show):
    iid = upload(editor, show, ORIGINAL).get_json()["id"]
    original = row(con, iid)["file"]
    assert editor.get("/admin/api/posters").get_json()[0]["poster"]["small"] is None
    assert put(editor, iid, jpeg(2, 480, 600), original).status_code == 200
    first = row(con, iid)["small"]
    assert put(editor, iid, jpeg(3, 300, 400), original).status_code == 200
    r = row(con, iid)
    assert r["small"] != first and (r["small_w"], r["small_h"]) == (300, 400)
    assert files() == sorted([original, r["small"]])
    assert put(editor, iid, jpeg(3, 300, 400), original).status_code == 200  # the same again keeps its file
    assert files() == sorted([original, r["small"]])


def test_put_refuses(editor, client, con, show):
    iid = upload(editor, show, ORIGINAL).get_json()["id"]
    of = row(con, iid)["file"]
    photo = upload(editor, show, ORIGINAL, kind="photo").get_json()["id"]
    assert put(client, iid, jpeg(2), of).status_code == 401
    assert put(client.application.test_client(), iid, jpeg(2), of).status_code == 401
    reader = client.application.test_client()
    reader.environ_base.update(HTTP_X_API_KEY="test-read-key")
    assert put(reader, iid, jpeg(2), of).status_code == 403
    assert put(editor, iid, b"hello", of).status_code == 400
    assert put(editor, iid, jpeg(2, 481, 10), of).status_code == 400
    assert put(editor, iid, jpeg(2, pad=images.MAX_SMALL_BYTES), of).status_code == 413
    assert put(editor, iid, jpeg(2), "another.jpg").status_code == 409
    assert put(editor, photo, jpeg(2), row(con, photo)["file"]).status_code == 400
    assert put(editor, 9999, jpeg(2), of).status_code == 404
    assert editor.put(f"/admin/api/images/{iid}/small", data={"of": of}).status_code == 400
    assert row(con, iid)["small"] is None and not [f for f in files() if "-small-" in f]


@pytest.mark.parametrize("status", ["attended", "upcoming"])
@pytest.mark.parametrize("public_posters", [False, True])
@pytest.mark.parametrize("public_view", [False, True])
def test_a_small_file_is_seen_exactly_where_its_original_is(client, editor, con, monkeypatch, status, public_posters,
                                                            public_view):
    sid = mk_show(con, "Cold Harbor", "2099-09-09", mk_venue(con, "Granite Hall"), status=status)
    iid = images.save_image(con, sid, "poster", ORIGINAL, small=jpeg(2))
    monkeypatch.setattr(settings, "PUBLIC_POSTERS", public_posters)
    monkeypatch.setattr(settings, "PUBLIC_VIEW", public_view)
    r = row(con, iid)
    for who in (client, editor):
        for prefix in ("/images/", "/admin/images/"):
            assert who.get(prefix + r["small"]).status_code == who.get(prefix + r["file"]).status_code
    expected = 200 if status == "attended" and public_posters and public_view else 404
    assert client.get(f"/images/{r['small']}").status_code == expected
    assert editor.get(f"/admin/images/{r['small']}").status_code == 200
    listed = client.get("/api/posters")
    if expected == 200:
        assert listed.get_json()[0]["poster"]["small"]["url"] == f"/images/{r['small']}"
    else:
        assert r["small"] not in listed.get_data(as_text=True)


def test_replace_and_delete_remove_both_files(editor, con, show):
    upload(editor, show, ORIGINAL, small=jpeg(2))
    second = upload(editor, show, jpeg(3, 900, 900), small=jpeg(4)).get_json()["id"]
    r = row(con, second)
    assert files() == sorted([r["file"], r["small"]])
    assert editor.delete(f"/admin/api/images/{second}").status_code == 200
    assert files() == []


def test_the_same_poster_again_keeps_both_files(editor, con, show):
    upload(editor, show, ORIGINAL, small=jpeg(2))
    iid = upload(editor, show, ORIGINAL, small=jpeg(2)).get_json()["id"]
    assert files() == sorted([row(con, iid)["file"], row(con, iid)["small"]])


def test_deleting_the_show_removes_both_files(con, show):
    images.save_image(con, show, "poster", ORIGINAL, small=jpeg(2))
    images.save_image(con, show, "photo", jpeg(5))
    records.delete_show(con, show)
    assert files() == []


def test_set_small_directly(con, show):
    iid = images.save_image(con, show, "poster", ORIGINAL)
    with pytest.raises(ApiError) as e:
        images.set_small(con, iid, jpeg(2), "nope.jpg")
    assert e.value.status == 409
    images.set_small(con, iid, jpeg(2), row(con, iid)["file"])
    assert row(con, iid)["small"] in files()


def test_a_v5_database_upgrades_and_its_posters_still_show(tmp_path, con, show):
    iid = images.save_image(con, show, "poster", ORIGINAL)
    for col in ("small", "small_w", "small_h"):
        con.execute(f"ALTER TABLE image DROP COLUMN {col}")
    con.execute("UPDATE meta SET v = '5' WHERE k = 'schema_version'")
    db.migrate(con)
    db.migrate(con)
    assert con.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()[0] == "6"
    item = images.list_posters(con, editor=True)[0]["poster"]
    assert item["id"] == iid and item["small"] is None and item["url"].endswith(row(con, iid)["file"])


@pytest.mark.parametrize("name", ["SMALL_WIDTH", "MAX_SMALL_HEIGHT", "MAX_SMALL_BYTES"])
def test_the_browser_uses_the_servers_limits(name):
    js = (Path(__file__).resolve().parent.parent / "static" / "js" / "smallimage.js").read_text(encoding="utf-8")
    m = re.search(rf"export const {name} = ([\d *]+);", js)
    assert m
    product = 1
    for factor in m.group(1).split("*"):
        product *= int(factor)
    assert product == getattr(images, name)
