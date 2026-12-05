from __future__ import annotations

import pytest

from void_pos.errors import InvalidRequest
from void_pos.social.content import (
    THEMES,
    TONES,
    CaptionBrief,
    format_price,
    generate_captions,
    hashtag,
)
from void_pos.social.poster import (
    INSTAGRAM_CAPTION_MAX,
    SocialPost,
    count_hashtags,
    validate_post,
)


def _brief(theme: str = "dish", tone: str = "friendly", **kw: object) -> CaptionBrief:
    base: dict[str, object] = {
        "venue_name": "Madras Curry House",
        "suburb": "Brisbane City",
        "dish_name": "Masala Dosa",
        "dish_price_cents": 1850,
        "details": "two curries for $30",
        "link": "https://shop.example/order/LOC1",
    }
    base.update(kw)
    return CaptionBrief(theme=theme, tone=tone, **base)  # type: ignore[arg-type]


def test_same_seed_same_captions_other_seed_other_wording() -> None:
    a = generate_captions(_brief(), count=3, seed=7)
    b = generate_captions(_brief(), count=3, seed=7)
    assert [c.text for c in a] == [c.text for c in b]
    assert [c.text for c in a] != [c.text for c in generate_captions(_brief(), count=3, seed=8)]


def test_options_are_distinct() -> None:
    caps = generate_captions(_brief(), count=5, seed=1)
    assert len({c.text for c in caps}) == 5


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("tone", TONES)
def test_every_theme_and_tone_fits_both_networks(theme: str, tone: str) -> None:
    for seed in range(5):
        for cap in generate_captions(_brief(theme, tone), count=3, seed=seed):
            assert "{" not in cap.text and "}" not in cap.text
            assert "Madras Curry House" in cap.text
            assert len(cap.text) <= INSTAGRAM_CAPTION_MAX
            assert count_hashtags(cap.text) == len(cap.hashtags) > 0
            validate_post(SocialPost("instagram", cap.text, image_url="https://x/i.jpg"))
            validate_post(SocialPost("facebook", cap.text))


def test_dish_posts_carry_the_price_and_dish_hashtag() -> None:
    texts = [c.text for c in generate_captions(_brief("dish"), count=5, seed=3)]
    assert any("$18.50" in t for t in texts)
    assert all("#MasalaDosa" in t and "Masala Dosa" in t for t in texts)


def test_no_price_when_none_picked() -> None:
    for c in generate_captions(_brief("new_dish", dish_price_cents=None), count=5, seed=2):
        assert "$" not in c.text


def test_order_online_includes_the_storefront_link() -> None:
    for c in generate_captions(_brief("order_online"), count=3, seed=4):
        assert "https://shop.example/order/LOC1" in c.text


def test_holiday_hours_and_offer_use_the_owners_words() -> None:
    caps = generate_captions(
        _brief("holiday_hours", details="Open 5-9pm Christmas Eve, closed Christmas Day."),
        seed=1,
    )
    assert all("Open 5-9pm Christmas Eve, closed Christmas Day" in c.text for c in caps)
    assert all("Day.." not in c.text for c in caps)


def test_missing_ingredients_are_refused() -> None:
    with pytest.raises(InvalidRequest, match="pick a dish"):
        generate_captions(_brief("todays_special", dish_name=None))
    with pytest.raises(InvalidRequest, match="offer"):
        generate_captions(_brief("weekend_offer", details=" "))
    with pytest.raises(InvalidRequest, match="hours"):
        generate_captions(_brief("holiday_hours", details=None))
    with pytest.raises(InvalidRequest, match="online ordering"):
        generate_captions(_brief("order_online", link=None))
    with pytest.raises(InvalidRequest, match="name"):
        generate_captions(_brief(venue_name=" "))
    with pytest.raises(InvalidRequest, match="tone"):
        generate_captions(_brief(tone="angry"))


def test_long_details_drop_hashtags_then_refuse() -> None:
    cap = generate_captions(_brief("weekend_offer", details="x " * 1000), count=1)[0]
    assert len(cap.text) <= INSTAGRAM_CAPTION_MAX
    with pytest.raises(InvalidRequest, match="too long"):
        generate_captions(_brief("weekend_offer", details="x " * 1500))


def test_helpers() -> None:
    assert format_price(1850) == "$18.50" and format_price(1800) == "$18"
    assert hashtag("Madras Curry House") == "#MadrasCurryHouse"
    assert hashtag("Joe's Café") == "#JoesCafé"
    assert hashtag("!!!") is None


def test_instagram_hashtag_limit_enforced() -> None:
    from void_pos.social.poster import count_mentions

    tags = " ".join(f"#t{i}" for i in range(31))
    with pytest.raises(InvalidRequest, match="hashtags"):
        validate_post(SocialPost("instagram", f"hi {tags}", image_url="https://x/i.jpg"))
    validate_post(SocialPost("facebook", f"hi {tags}"))
    assert count_mentions("mail a@b.com or @us") == 1
