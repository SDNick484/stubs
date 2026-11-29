"""The posters page: images.list_posters(con, editor=) and GET /api/posters, /admin/api/posters. Editors see every poster,
upcoming shows first; the public sees attended shows' posters only, and none unless PUBLIC_POSTERS=1."""
import settings
import images
from conftest import mk_show, mk_venue


def jpeg(seed):
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes([seed % 256]) * 8 + b"\xff\xd9"


def poster(con, show_id, seed):
    return images.save_image(con, show_id, "poster", jpeg(seed), caption=f"cap {seed}")


def seed(con):
    v = mk_venue(con, "Granite Hall", "Oakland", "CA", "US")
    older = mk_show(con, "The Paper Lanterns", "2019-05-04", v)
    newer = mk_show(con, "Marigold Static", "2021-08-01", v)
    upcoming = mk_show(con, "Cold Harbor", "2099-09-09", v, status="upcoming")
    no_poster = mk_show(con, "Ninefold", "2020-01-01", v)
    poster(con, older, 1)
    poster(con, newer, 2)
    poster(con, upcoming, 3)
    # a photo is not a poster
    images.save_image(con, no_poster, "photo", jpeg(4))
    return older, newer, upcoming


def test_editor_sees_every_poster_upcoming_first(con):
    older, newer, upcoming = seed(con)
    items = images.list_posters(con, editor=True)
    assert [i["show"]["id"] for i in items] == [upcoming, newer, older]
    assert items[0]["show"]["status"] == "upcoming"
    assert items[1]["poster"]["url"].startswith("/admin/images/")
    assert items[1]["poster"]["caption"] == "cap 2"


def test_public_sees_attended_posters_only_when_allowed(con, monkeypatch):
    older, newer, _ = seed(con)
    monkeypatch.setattr(settings, "PUBLIC_POSTERS", False)
    assert images.list_posters(con, editor=False) == []
    monkeypatch.setattr(settings, "PUBLIC_POSTERS", True)
    items = images.list_posters(con, editor=False)
    assert [i["show"]["id"] for i in items] == [newer, older]
    assert all(i["poster"]["url"].startswith("/images/") for i in items)
    assert all(i["show"]["status"] == "attended" for i in items)


def test_show_rows_are_the_browse_contract(con):
    seed(con)
    row = images.list_posters(con, editor=True)[1]["show"]
    assert set(row) >= {"id", "date", "precision", "billing", "status", "venue", "headliners"}
    assert row["venue"]["city"] == "Oakland"


def test_routes(client, editor, con, monkeypatch):
    seed(con)
    monkeypatch.setattr(settings, "PUBLIC_POSTERS", False)
    r = client.get("/api/posters")
    assert r.status_code == 200 and r.get_json() == []
    assert "no-store" in r.headers["Cache-Control"]
    assert client.get("/admin/api/posters").status_code == 401
    r = editor.get("/admin/api/posters")
    assert r.status_code == 200 and len(r.get_json()) == 3


def test_public_view_off_is_gated(client, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_VIEW", False)
    assert client.get("/api/posters").status_code == 403
