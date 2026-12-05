from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from support import ADMIN_TOKEN, TILL_TOKEN, Venue, api, auth, make_engine, seed_venue
from void_pos.config import Settings
from void_pos.errors import InvalidRequest
from void_pos.social.meta import MetaPoster
from void_pos.social.poster import LogPoster, PostResult, SocialPost
from void_pos.social.service import make_poster, post_now, poster_status, save_draft

ADMIN = auth(ADMIN_TOKEN)
Ctx = tuple[TestClient, Venue, Session]
IMG = "https://cdn.example/dosa.jpg"


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    engine = make_engine()
    with Session(engine) as s:
        venue = seed_venue(s)
        with api(engine) as client:
            yield client, venue, s


def _base(v: Venue) -> str:
    return f"/admin/locations/{v.location_id}/social"


def _draft(c: TestClient, v: Venue, **kw: object) -> dict:
    body = {"network": "facebook", "text": "Dosa night!", **kw}
    r = c.post(f"{_base(v)}/posts", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    return dict(r.json())


def test_admin_only(ctx: Ctx) -> None:
    c, v, _ = ctx
    assert c.get(f"{_base(v)}/posts").status_code == 401
    assert c.get(f"{_base(v)}/posts", headers=auth(TILL_TOKEN)).status_code in (401, 403)


def test_status_says_log_only_by_default(ctx: Ctx) -> None:
    c, v, _ = ctx
    body = c.get(f"{_base(v)}/status", headers=ADMIN).json()
    assert body["poster"] == "log" and body["real"] is False
    assert "token" not in str(body).lower()


def test_captions_for_a_dish_from_the_menu(ctx: Ctx) -> None:
    c, v, _ = ctx
    r = c.post(
        f"{_base(v)}/captions",
        json={"theme": "todays_special", "tone": "punchy", "dish_id": v.item_id, "seed": 3},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    options = r.json()
    assert len(options) == 3
    assert all("Masala Dosa" in o["text"] for o in options)
    assert any("$18.50" in o["text"] for o in options)
    again = c.post(
        f"{_base(v)}/captions",
        json={"theme": "todays_special", "tone": "punchy", "dish_id": v.item_id, "seed": 3},
        headers=ADMIN,
    ).json()
    assert again == options


def test_captions_refuse_missing_dish_and_unknown_dish(ctx: Ctx) -> None:
    c, v, _ = ctx
    r = c.post(f"{_base(v)}/captions", json={"theme": "dish"}, headers=ADMIN)
    assert r.status_code == 422 and "dish" in r.json()["detail"]
    r = c.post(f"{_base(v)}/captions", json={"theme": "dish", "dish_id": "nope"}, headers=ADMIN)
    assert r.status_code == 404


def test_draft_edit_list_delete(ctx: Ctx) -> None:
    c, v, _ = ctx
    d = _draft(c, v)
    assert d["status"] == "draft" and d["poster"] is None
    r = c.put(
        f"{_base(v)}/posts/{d['id']}",
        json={"network": "instagram", "text": "New text", "image_url": IMG},
        headers=ADMIN,
    )
    assert r.status_code == 200 and r.json()["network"] == "instagram"
    assert [p["id"] for p in c.get(f"{_base(v)}/posts", headers=ADMIN).json()] == [d["id"]]
    assert c.get(f"{_base(v)}/posts?status=posted", headers=ADMIN).json() == []
    assert c.delete(f"{_base(v)}/posts/{d['id']}", headers=ADMIN).status_code == 204
    assert c.get(f"{_base(v)}/posts", headers=ADMIN).json() == []


def test_bad_addresses_and_empty_text_refused(ctx: Ctx) -> None:
    c, v, _ = ctx
    for body in (
        {"network": "facebook", "text": "  "},
        {"network": "facebook", "text": "x", "image_url": "dosa.jpg"},
        {"network": "facebook", "text": "x", "link": "javascript:alert(1)"},
    ):
        assert c.post(f"{_base(v)}/posts", json=body, headers=ADMIN).status_code == 422


def test_post_now_with_log_poster_is_recorded_as_log(ctx: Ctx) -> None:
    c, v, _ = ctx
    d = _draft(c, v)
    r = c.post(f"{_base(v)}/posts/{d['id']}/post", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "posted" and body["poster"] == "log"
    assert body["posted_by"] == "admin" and body["posted_at"]
    # posted is history: no second post, no edit, no delete
    assert c.post(f"{_base(v)}/posts/{d['id']}/post", headers=ADMIN).status_code == 409
    assert c.delete(f"{_base(v)}/posts/{d['id']}", headers=ADMIN).status_code == 409
    r = c.put(f"{_base(v)}/posts/{d['id']}", json={"network": "facebook", "text": "x"}, headers=ADMIN)
    assert r.status_code == 409


def test_instagram_without_image_refused_and_post_stays_draft(ctx: Ctx) -> None:
    c, v, _ = ctx
    d = _draft(c, v, network="instagram")
    r = c.post(f"{_base(v)}/posts/{d['id']}/post", headers=ADMIN)
    assert r.status_code == 422 and "image" in r.json()["detail"]
    assert c.get(f"{_base(v)}/posts", headers=ADMIN).json()[0]["status"] == "draft"


def test_another_venues_post_is_not_found(ctx: Ctx) -> None:
    c, v, s = ctx
    d = _draft(c, v)
    other = seed_venue(s, location_name="Other", token="till-2-token-for-the-test-suite")
    r = c.delete(f"/admin/locations/{other.location_id}/social/posts/{d['id']}", headers=ADMIN)
    assert r.status_code == 404


class _Refuses:
    network = "facebook"

    def post(self, post: SocialPost) -> PostResult:
        return PostResult(post.network, "failed", detail="Facebook says the access token expired.")


def test_a_failed_post_keeps_the_message_and_can_be_retried(ctx: Ctx) -> None:
    _, v, s = ctx
    settings = Settings(_env_file=None, admin_token=ADMIN_TOKEN)  # type: ignore[call-arg]
    post = save_draft(s, v.location_id, network="facebook", text="Hi", image_url=None, link=None)
    out = post_now(s, v.location_id, post.id, poster=_Refuses(), settings=settings)
    assert (out.status, out.error) == ("failed", "Facebook says the access token expired.")
    out = post_now(s, v.location_id, post.id, poster=LogPoster(), settings=settings)
    assert out.status == "posted" and out.error is None


def test_poster_selection_from_settings() -> None:
    base = {"_env_file": None, "admin_token": ADMIN_TOKEN}
    assert isinstance(make_poster(Settings(**base)), LogPoster)  # type: ignore[arg-type]
    meta = Settings(social_poster="meta", **base)  # type: ignore[arg-type]
    with pytest.raises(InvalidRequest, match="META_PAGE_ACCESS_TOKEN"):
        make_poster(meta)
    ready = Settings(  # type: ignore[arg-type]
        social_poster="meta", meta_page_id="123", meta_page_access_token="s3cret-token", **base
    )
    poster = make_poster(ready)
    assert isinstance(poster, MetaPoster)
    assert "s3cret-token" not in repr(poster)
    st = poster_status(ready)
    assert st.real and st.facebook_ready and not st.instagram_ready
    assert "s3cret-token" not in repr(ready)
