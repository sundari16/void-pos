"""Caption ideas for a social post, written from templates.

Free, offline and repeatable: no outside service is called, and the same brief with the
same seed always gives the same options, so the wording can be tested. A caption is an
opening line, the facts (the dish and its price, the offer, the hours), a sign-off naming
the venue and its suburb, and a line of hashtags. Every caption fits Instagram's limits
(the tighter of the two networks), so one caption can go to both.

Nothing here invents a fact: the dish and its price come from the menu, the offer and the
hours are the owner's own words, and the templates avoid claims a venue may not be able to
stand behind (delivery, payment, "best in town").
"""

from __future__ import annotations

import random
import unicodedata
from dataclasses import dataclass
from typing import Literal, get_args

from ..errors import InvalidRequest
from .poster import INSTAGRAM_CAPTION_MAX, INSTAGRAM_HASHTAG_MAX

Theme = Literal[
    "dish", "new_dish", "todays_special", "weekend_offer", "holiday_hours", "order_online"
]
Tone = Literal["friendly", "punchy", "festive"]

THEMES: tuple[Theme, ...] = get_args(Theme)
TONES: tuple[Tone, ...] = get_args(Tone)

# What each theme can't be written without.
DISH_REQUIRED: frozenset[str] = frozenset({"dish", "new_dish", "todays_special"})
DETAILS_REQUIRED: frozenset[str] = frozenset({"weekend_offer", "holiday_hours"})
LINK_REQUIRED: frozenset[str] = frozenset({"order_online"})
# Themes where a picked dish is mentioned as an extra line rather than the subject.
DISH_OPTIONAL: frozenset[str] = frozenset({"weekend_offer", "order_online"})

MAX_OPTIONS = 5


@dataclass(frozen=True)
class CaptionBrief:
    """What the caption is about. ``details`` is the offer or the hours in the owner's own
    words; ``link`` is the venue's storefront address for an order-online post."""

    venue_name: str
    theme: Theme
    tone: Tone = "friendly"
    suburb: str | None = None
    dish_name: str | None = None
    dish_price_cents: int | None = None
    details: str | None = None
    link: str | None = None


@dataclass(frozen=True)
class Caption:
    text: str  # the whole caption, hashtags included
    hashtags: tuple[str, ...]


# --- the wording ----------------------------------------------------------------------
#
# Fields a line may use: {dish}, {price_for} (" for $18.50" or nothing), {price_sentence}
# (" Yours for $18.50." or nothing), {venue}, {in_suburb} (" in Brisbane City" or nothing),
# {details}, {link}. Only the sign-off names the venue, so it is never said twice.

_OPENERS: dict[Theme, dict[Tone, tuple[str, ...]]] = {
    "dish": {
        "friendly": (
            "Have you tried our {dish} yet?",
            "A favourite from our kitchen: {dish}.",
            "Some dishes earn their place on the menu. Our {dish} is one of them.",
            "Not sure what to order next? Start with our {dish}.",
        ),
        "punchy": (
            "{dish}. Enough said.",
            "Craving sorted: {dish}.",
            "You know you want it: {dish}.",
            "{dish}. That's the post.",
        ),
        "festive": (
            "Good food is worth celebrating, and our {dish} is a fine place to start.",
            "Treat yourself today: our {dish} is calling.",
            "Make any day feel like a celebration with our {dish}.",
            "Gather everyone round and pass the {dish}!",
        ),
    },
    "new_dish": {
        "friendly": (
            "Something new has landed on our menu: {dish}.",
            "We've been busy in the kitchen. Say hello to our new {dish}.",
            "New on the menu: {dish}.",
            "Meet the newest addition to our menu, {dish}.",
        ),
        "punchy": (
            "New on the menu: {dish}.",
            "Just landed: {dish}.",
            "Fresh arrival. {dish}.",
            "It's new. It's {dish}.",
        ),
        "festive": (
            "Drum roll, please: {dish} has joined our menu!",
            "We have something to celebrate: our new {dish} is here!",
            "A new star has arrived in our kitchen: {dish}!",
            "Big news from the kitchen: say hello to {dish}!",
        ),
    },
    "todays_special": {
        "friendly": (
            "Today's special is {dish}.",
            "On special today: {dish}.",
            "Our kitchen's pick for today is {dish}.",
            "Wondering what to eat today? Our special is {dish}.",
        ),
        "punchy": (
            "Today's special: {dish}.",
            "Today only: {dish}.",
            "On special today. {dish}.",
            "Special of the day: {dish}.",
        ),
        "festive": (
            "Today calls for something special: {dish}!",
            "Make today delicious with our special, {dish}!",
            "Celebrate today with our special: {dish}!",
            "Today's reason to treat yourself: {dish}!",
        ),
    },
    "weekend_offer": {
        "friendly": (
            "Weekend plans? We've got a little something for you.",
            "Here's one more reason to look forward to the weekend.",
            "The weekend is coming, and we have an offer to go with it.",
            "Treat yourself this weekend.",
        ),
        "punchy": (
            "Weekend sorted.",
            "Your weekend just got better.",
            "Weekend offer, incoming.",
            "One for the weekend.",
        ),
        "festive": (
            "The weekend deserves a celebration!",
            "Cheers to the weekend!",
            "Let the weekend feasting begin!",
            "Good times, good food and a weekend offer to match!",
        ),
    },
    "holiday_hours": {
        "friendly": (
            "A quick note on our holiday hours.",
            "Planning ahead? Here are our holiday hours.",
            "Our opening hours are changing over the holidays.",
            "Before you head over, here are our holiday hours.",
        ),
        "punchy": (
            "Holiday hours.",
            "Heads up: holiday hours.",
            "Holiday trading hours, sorted.",
            "Save this post: our holiday hours.",
        ),
        "festive": (
            "Happy holidays from all of us!",
            "The holidays are here, and so are our holiday hours!",
            "Wishing you a wonderful holiday season!",
            "It's holiday time!",
        ),
    },
    "order_online": {
        "friendly": (
            "Dinner sorted, no queue.",
            "Skip the wait and order ahead online.",
            "Hungry? You can order from us online.",
            "Staying in? Let us do the cooking.",
        ),
        "punchy": (
            "Hungry? Order online.",
            "Skip the queue. Order online.",
            "Dinner in a few taps.",
            "No calls. No queue. Just order.",
        ),
        "festive": (
            "Feast at home tonight!",
            "Bring the celebration home!",
            "Having people over? Let us do the cooking!",
            "Make tonight a treat!",
        ),
    },
}

_MIDDLES: dict[Theme, dict[Tone, tuple[str, ...]]] = {
    "dish": {
        "friendly": (
            "It's on the menu now{price_for}.",
            "Add it to your next order{price_for}.",
            "One taste and you'll see why.{price_sentence}",
        ),
        "punchy": (
            "On the menu now{price_for}.",
            "Get it while it's hot.{price_sentence}",
            "Come and get it.{price_sentence}",
        ),
        "festive": (
            "It's on the menu now{price_for}.",
            "Bring someone to share it with.{price_sentence}",
            "Perfect for sharing, or not. We won't judge.{price_sentence}",
        ),
    },
    "new_dish": {
        "friendly": (
            "Be one of the first to try it{price_for}.",
            "It's available now{price_for}.",
            "Come in and tell us what you think.{price_sentence}",
        ),
        "punchy": (
            "Available now{price_for}.",
            "Try it first.{price_sentence}",
            "Be first in line.{price_sentence}",
        ),
        "festive": (
            "Be among the first to try it{price_for}.",
            "Bring your friends and try it together.{price_sentence}",
            "It's on the menu now{price_for}.",
        ),
    },
    "todays_special": {
        "friendly": (
            "It's on today only{price_for}.",
            "Get in while it lasts.{price_sentence}",
            "Come by today and try it{price_for}.",
        ),
        "punchy": (
            "While it lasts.{price_sentence}",
            "Don't miss it.{price_sentence}",
            "Get in early.{price_sentence}",
        ),
        "festive": (
            "It's on today only{price_for}.",
            "Bring a friend and enjoy it together.{price_sentence}",
            "Here for today, so don't wait.{price_sentence}",
        ),
    },
    "weekend_offer": {
        "friendly": (
            "This weekend: {details}.",
            "Our weekend offer: {details}.",
            "On this weekend: {details}.",
        ),
        "punchy": (
            "{details}.",
            "The offer: {details}.",
            "Here it is: {details}.",
        ),
        "festive": (
            "This weekend: {details}.",
            "Our weekend offer: {details}.",
            "To celebrate: {details}.",
        ),
    },
    "holiday_hours": {
        "friendly": ("{details}.", "Our hours: {details}."),
        "punchy": ("{details}.", "Our hours: {details}."),
        "festive": (
            "Here are our holiday hours: {details}.",
            "Our holiday hours: {details}.",
        ),
    },
    "order_online": {
        "friendly": (
            "Pick your favourites in a few taps.",
            "Browse the menu and order in a few taps.",
            "Your favourites are a few taps away.",
        ),
        "punchy": (
            "Fast and easy.",
            "The menu's online now.",
            "Your favourites, a few taps away.",
        ),
        "festive": (
            "Order your favourites online in a few taps.",
            "Our menu is online and ready for your order.",
            "Pick your favourites online and we'll take care of the rest.",
        ),
    },
}

# The extra line when a dish is picked for an offer or an order-online post.
_DISH_EXTRAS: dict[Tone, tuple[str, ...]] = {
    "friendly": (
        "Our {dish}{price_for} is a good place to start.",
        "May we suggest the {dish}{price_for}?",
    ),
    "punchy": (
        "Start with the {dish}{price_for}.",
        "Try the {dish}{price_for}.",
    ),
    "festive": (
        "Make it a feast with our {dish}{price_for}!",
        "Add our {dish}{price_for} and make it special!",
    ),
}

_SIGN_OFFS: dict[str, dict[Tone, tuple[str, ...]]] = {
    "visit": {
        "friendly": (
            "Come and see us at {venue}{in_suburb}.",
            "We'd love to see you at {venue}{in_suburb}.",
            "Find us at {venue}{in_suburb}.",
        ),
        "punchy": (
            "Only at {venue}{in_suburb}.",
            "See you at {venue}{in_suburb}.",
            "{venue}{in_suburb}. See you soon.",
        ),
        "festive": (
            "Come and celebrate with us at {venue}{in_suburb}!",
            "Gather your people and join us at {venue}{in_suburb}!",
            "The good times are at {venue}{in_suburb}!",
        ),
    },
    "hours": {
        "friendly": (
            "Thank you for your support. See you soon at {venue}{in_suburb}.",
            "We look forward to seeing you at {venue}{in_suburb}.",
            "From all of us at {venue}{in_suburb}, thank you.",
        ),
        "punchy": (
            "See you at {venue}{in_suburb}.",
            "Plan your visit to {venue}{in_suburb}.",
            "{venue}{in_suburb}. See you soon.",
        ),
        "festive": (
            "With love from the team at {venue}{in_suburb}!",
            "See you over the holidays at {venue}{in_suburb}!",
            "Warm wishes from everyone at {venue}{in_suburb}!",
        ),
    },
    "order": {
        "friendly": (
            "Order from {venue}{in_suburb} here: {link}",
            "Order online from {venue}{in_suburb}: {link}",
            "Start your order with {venue}{in_suburb}: {link}",
        ),
        "punchy": (
            "{venue}{in_suburb}. Order now: {link}",
            "Order from {venue}{in_suburb}: {link}",
            "Order now from {venue}{in_suburb}: {link}",
        ),
        "festive": (
            "Order from {venue}{in_suburb} and let the feast begin: {link}",
            "Celebrate with {venue}{in_suburb}. Order here: {link}",
            "Treat everyone to {venue}{in_suburb}: {link}",
        ),
    },
}

_SIGN_OFF_FOR: dict[Theme, str] = {
    "dish": "visit",
    "new_dish": "visit",
    "todays_special": "visit",
    "weekend_offer": "visit",
    "holiday_hours": "hours",
    "order_online": "order",
}

_THEME_TAGS: dict[Theme, tuple[str, ...]] = {
    "dish": ("#OnTheMenu", "#MenuFavourite", "#FoodLovers", "#ComeHungry"),
    "new_dish": ("#NewOnTheMenu", "#NewDish", "#ComeAndTry", "#FreshFromTheKitchen"),
    "todays_special": ("#TodaysSpecial", "#DailySpecial", "#SpecialOfTheDay", "#ChefsSpecial"),
    "weekend_offer": ("#WeekendOffer", "#WeekendVibes", "#WeekendEats", "#WeekendSpecial"),
    "holiday_hours": ("#HolidayHours", "#OpeningHours", "#HappyHolidays", "#TradingHours"),
    "order_online": ("#OrderOnline", "#OrderAhead", "#Takeaway", "#SkipTheQueue"),
}
_GENERAL_TAGS = ("#SupportLocal", "#EatLocal", "#LocalEats", "#Foodie", "#GoodFood")
_FESTIVE_TAGS = ("#Celebrate", "#TreatYourself", "#GoodTimes")
_SUBURB_SUFFIXES = ("Eats", "Food", "Foodie")
_MAX_TAG_LENGTH = 50


# --- building blocks ------------------------------------------------------------------


def format_price(cents: int) -> str:
    """1850 -> "$18.50", 1800 -> "$18". Money stays integer cents; this is display only."""
    dollars, rest = divmod(cents, 100)
    return f"${dollars:,}" if rest == 0 else f"${dollars:,}.{rest:02d}"


def hashtag(words: str) -> str | None:
    """"Madras Curry House" -> "#MadrasCurryHouse". Capital letters mark the words, which
    is easier to read (and for a screen reader to say). None when nothing usable is left:
    a hashtag needs a letter, and a very long one is noise."""
    parts: list[str] = []
    current = ""
    for ch in words.replace("'", "").replace("’", ""):
        # Combining marks belong to the letter before them (Tamil, Hindi, accents).
        if ch.isalnum() or unicodedata.category(ch).startswith("M"):
            current += ch
        elif current:
            parts.append(current)
            current = ""
    if current:
        parts.append(current)
    tag = "".join(part[0].upper() + part[1:] for part in parts)
    if not tag or len(tag) > _MAX_TAG_LENGTH or not any(ch.isalpha() for ch in tag):
        return None
    return f"#{tag}"


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


def _fields(brief: CaptionBrief) -> dict[str, str]:
    price = (
        format_price(brief.dish_price_cents)
        if brief.dish_price_cents is not None and brief.dish_price_cents > 0
        else ""
    )
    suburb = _clean(brief.suburb)
    return {
        "dish": _clean(brief.dish_name),
        "price_for": f" for {price}" if price else "",
        "price_sentence": f" Yours for {price}." if price else "",
        "venue": _clean(brief.venue_name),
        "in_suburb": f" in {suburb}" if suburb else "",
        # The owner's words as typed, without a full stop of their own.
        "details": _clean(brief.details).rstrip(".!").rstrip(),
        "link": _clean(brief.link),
    }


def _check(brief: CaptionBrief) -> None:
    if not _clean(brief.venue_name):
        raise InvalidRequest("the venue needs a name", code="invalid_caption_request")
    if brief.theme not in THEMES:
        raise InvalidRequest(
            f"the theme must be one of {', '.join(THEMES)}", code="invalid_caption_request"
        )
    if brief.tone not in TONES:
        raise InvalidRequest(
            f"the tone must be one of {', '.join(TONES)}", code="invalid_caption_request"
        )
    if brief.theme in DISH_REQUIRED and not _clean(brief.dish_name):
        raise InvalidRequest("pick a dish from the menu first", code="invalid_caption_request")
    if brief.theme in DETAILS_REQUIRED and not _clean(brief.details).rstrip(".!").strip():
        what = "what the offer is" if brief.theme == "weekend_offer" else "the days and hours"
        raise InvalidRequest(f"say {what} first", code="invalid_caption_request")
    if brief.theme in LINK_REQUIRED and not _clean(brief.link):
        raise InvalidRequest(
            "add the web address of your online ordering page first",
            code="invalid_caption_request",
        )


def _hashtags(brief: CaptionBrief, rng: random.Random) -> tuple[str, ...]:
    """The venue, the dish, the suburb, then a few for the theme and the mood. Short and
    punchy gets fewer."""
    punchy = brief.tone == "punchy"
    tags: list[str | None] = [hashtag(brief.venue_name)]
    if brief.dish_name:
        tags.append(hashtag(brief.dish_name))
    suburb = _clean(brief.suburb)
    if suburb:
        tags.append(hashtag(suburb))
        tags.append(hashtag(f"{suburb} {rng.choice(_SUBURB_SUFFIXES)}"))
    tags.extend(rng.sample(_THEME_TAGS[brief.theme], 1 if punchy else 2))
    general = _GENERAL_TAGS + (_FESTIVE_TAGS if brief.tone == "festive" else ())
    tags.extend(rng.sample(general, 1 if punchy else 2))
    seen: set[str] = set()
    unique: list[str] = []
    for tag in tags:
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            unique.append(tag)
    return tuple(unique[:INSTAGRAM_HASHTAG_MAX])


def _assemble(body: str, sign_off: str, tags: tuple[str, ...]) -> str:
    return "\n\n".join(part for part in (body, sign_off, " ".join(tags)) if part)


def _compose(brief: CaptionBrief, rng: random.Random, opener: str) -> Caption:
    fields = _fields(brief)
    parts = [opener, rng.choice(_MIDDLES[brief.theme][brief.tone])]
    if brief.theme in DISH_OPTIONAL and fields["dish"]:
        parts.append(rng.choice(_DISH_EXTRAS[brief.tone]))
    body = " ".join(part.format(**fields).strip() for part in parts)
    sign_off = rng.choice(_SIGN_OFFS[_SIGN_OFF_FOR[brief.theme]][brief.tone]).format(**fields)
    tags = _hashtags(brief, rng)
    # Hashtags are the part to give up when the owner's own words run long.
    while tags and len(_assemble(body, sign_off, tags)) > INSTAGRAM_CAPTION_MAX:
        tags = tags[:-1]
    text = _assemble(body, sign_off, tags)
    if len(text) > INSTAGRAM_CAPTION_MAX:
        raise InvalidRequest(
            f"that is too long for a caption (at most {INSTAGRAM_CAPTION_MAX} characters); "
            "shorten the details",
            code="invalid_caption_request",
        )
    return Caption(text=text, hashtags=tags)


def generate_captions(brief: CaptionBrief, *, count: int = 3, seed: int = 0) -> list[Caption]:
    """``count`` different captions for ``brief``. The same brief and seed give the same
    captions; another seed gives other wording. Each one starts with a different opening
    line for as long as there are openings left."""
    _check(brief)
    count = max(1, min(count, MAX_OPTIONS))
    rng = random.Random(seed)
    openers = list(_OPENERS[brief.theme][brief.tone])
    rng.shuffle(openers)
    captions: list[Caption] = []
    seen: set[str] = set()
    attempt = 0
    while len(captions) < count and attempt < count * 20:
        caption = _compose(brief, rng, openers[attempt % len(openers)])
        attempt += 1
        if caption.text not in seen:
            seen.add(caption.text)
            captions.append(caption)
    return captions
