"""The Meta poster against a mocked HTTP transport. Nothing here reaches Meta."""

from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs

import httpx
import pytest

from void_pos.errors import InvalidRequest
from void_pos.social.meta import GRAPH_API, GRAPH_API_VERSION, MetaPoster
from void_pos.social.poster import SocialPost

TOKEN = "EAAB-super-secret-page-token"
IMG = "https://cdn.example/dosa.jpg"


class Recorder:
    def __init__(self, *replies: tuple[int, dict]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str, dict[str, str]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append((str(request.url), request.url.path, form))
        status, body = self.replies.pop(0)
        return httpx.Response(status, json=body)


def _poster(rec: Recorder, **kw: object) -> MetaPoster:
    client = httpx.Client(
        base_url=f"{GRAPH_API}/{GRAPH_API_VERSION}", transport=httpx.MockTransport(rec)
    )
    return MetaPoster(
        page_access_token=TOKEN,
        page_id="PAGE1",
        instagram_account_id="IG1",
        client=client,
        sleep=lambda _s: None,
        **kw,  # type: ignore[arg-type]
    )


def _error(code: int, message: str = "bad", subcode: int | None = None) -> dict:
    err: dict = {"message": message, "code": code, "fbtrace_id": "TRACE"}
    if subcode:
        err["error_subcode"] = subcode
    return {"error": err}


def test_facebook_text_post_with_link_goes_to_feed() -> None:
    rec = Recorder((200, {"id": "PAGE1_999"}))
    r = _poster(rec).post(SocialPost("facebook", "Dosa night", link="https://shop/order/L"))
    assert (r.status, r.external_ref) == ("posted", "PAGE1_999")
    url, path, form = rec.calls[0]
    assert path == f"/{GRAPH_API_VERSION}/PAGE1/feed"
    assert form["message"] == "Dosa night" and form["link"] == "https://shop/order/L"
    assert TOKEN not in url  # the token travels in the body, never the address
    assert form["access_token"] == TOKEN


def test_facebook_text_only_has_no_link_field() -> None:
    rec = Recorder((200, {"id": "1"}))
    _poster(rec).post(SocialPost("facebook", "Hi"))
    assert "link" not in rec.calls[0][2]


def test_facebook_photo_post_uses_photos_with_link_in_caption() -> None:
    rec = Recorder((200, {"id": "PHOTO1", "post_id": "PAGE1_55"}))
    r = _poster(rec).post(SocialPost("facebook", "Dosa", image_url=IMG, link="https://shop/o"))
    assert r.external_ref == "PAGE1_55"
    _, path, form = rec.calls[0]
    assert path.endswith("/PAGE1/photos")
    assert form["url"] == IMG and form["caption"] == "Dosa\n\nhttps://shop/o"


def test_instagram_makes_a_container_then_publishes_it() -> None:
    rec = Recorder((200, {"id": "CONT1"}), (200, {"id": "MEDIA1"}))
    r = _poster(rec).post(SocialPost("instagram", "Dosa #yum", image_url=IMG))
    assert (r.status, r.external_ref) == ("posted", "MEDIA1")
    assert [c[1].rsplit("/", 2)[-2:] for c in rec.calls] == [["IG1", "media"], ["IG1", "media_publish"]]
    assert rec.calls[0][2]["image_url"] == IMG and rec.calls[0][2]["caption"] == "Dosa #yum"
    assert rec.calls[1][2]["creation_id"] == "CONT1"


def test_instagram_waits_for_a_container_that_is_not_ready() -> None:
    rec = Recorder((200, {"id": "C"}), (400, _error(9007)), (400, _error(9007)), (200, {"id": "M"}))
    r = _poster(rec).post(SocialPost("instagram", "x", image_url=IMG))
    assert r.status == "posted" and len(rec.calls) == 4


def test_instagram_gives_up_on_a_container_that_never_gets_ready() -> None:
    rec = Recorder((200, {"id": "C"}), *[(400, _error(9007))] * 4)
    r = _poster(rec, publish_attempts=4).post(SocialPost("instagram", "x", image_url=IMG))
    assert r.status == "failed"


@pytest.mark.parametrize(
    ("network", "reply", "expect"),
    [
        ("facebook", _error(190, "Error validating access token: expired"), "expired"),
        ("facebook", _error(200, "(#200) permissions"), "pages_manage_posts"),
        ("facebook", _error(10, "no permission"), "pages_manage_posts"),
        ("instagram", _error(10, "no permission"), "instagram_content_publish"),
        ("facebook", _error(324, "Missing or invalid image file"), "public web address"),
        ("instagram", _error(100, "x", 2207052), "public web address"),
        ("instagram", _error(100, "x", 2207005), "JPEG"),
        ("facebook", _error(4, "rate"), "limiting"),
        ("facebook", _error(2, "down"), "their side".replace("their", "its")),
        ("facebook", _error(100, "Some odd thing"), "refused the post: Some odd thing"),
    ],
)
def test_failures_become_plain_messages(network: str, reply: dict, expect: str) -> None:
    rec = Recorder((400, reply))
    r = _poster(rec).post(SocialPost(network, "x", image_url=IMG))  # type: ignore[arg-type]
    assert r.status == "failed" and r.external_ref is None
    assert r.detail is not None and expect in r.detail
    assert "Traceback" not in r.detail and TOKEN not in r.detail


def test_network_down_is_a_plain_failure() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    client = httpx.Client(transport=httpx.MockTransport(boom), base_url="https://x")
    r = MetaPoster(page_access_token=TOKEN, page_id="P", client=client).post(
        SocialPost("facebook", "x")
    )
    assert r.status == "failed" and r.detail is not None and "Couldn't reach Facebook" in r.detail


def test_missing_ids_fail_plainly_without_calling_meta() -> None:
    rec = Recorder()
    p = MetaPoster(page_access_token=TOKEN, client=httpx.Client(transport=httpx.MockTransport(rec)))
    a = p.post(SocialPost("facebook", "x"))
    b = p.post(SocialPost("instagram", "x", image_url=IMG))
    assert a.status == b.status == "failed" and not rec.calls


def test_the_posts_rules_are_checked_before_anything_is_sent() -> None:
    rec = Recorder()
    with pytest.raises(InvalidRequest, match="needs an image"):
        _poster(rec).post(SocialPost("instagram", "x"))
    assert not rec.calls


def test_a_token_echoed_by_meta_is_scrubbed_and_nothing_logs_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rec = Recorder((400, _error(100, f"weird {TOKEN} echo")))
    with caplog.at_level(logging.DEBUG):
        poster = _poster(rec)
        r = poster.post(SocialPost("facebook", "x"))
    assert TOKEN not in (r.detail or "") and TOKEN not in caplog.text
    assert TOKEN not in repr(poster)
    assert json.dumps(r.__dict__).find(TOKEN) == -1
