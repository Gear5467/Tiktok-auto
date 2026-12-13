"""The 5 safety rules as pure functions, so every method shares one tested gate.

Flow (user decision 2026-12-13):
  tap card (no keyword check: card has no text)  ->  detail page: check_detail()
  -> tap "ซื้อเลย"  ->  checkout: check_order()  ->  place order only if ok.
Every method MUST call these right before the corresponding tap and tap only
when the result is Decision(ok=True); otherwise go back to the live and watch.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable

from .config import Config


@dataclass(frozen=True)
class Decision:
    ok: bool
    reason: str


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s).casefold()


def keyword_match(title: str | None, keywords: Iterable[str]) -> str | None:
    """Rule 4: return the first keyword found in title (case-insensitive), else None."""
    if not title:
        return None
    t = _fold(title)
    for kw in keywords:
        if kw and _fold(kw) in t:
            return kw
    return None


def check_detail(
    cfg: Config,
    *,
    title: str | None,
    orders_done: int,
    killed: bool = False,
) -> Decision:
    """Gate for tapping "ซื้อเลย" on the product detail page: kill switch, max orders, keyword.

    The pinned card has no text in the UI tree, so the card is tapped without a
    keyword check (user decision 2026-12-13); this is where rule 4 is enforced.
    Price is deliberately NOT checked here (user decision 2026-12-13): the detail
    page splits the sale price into "฿" "318" ".36" nodes while the crossed-out
    full price "฿699.00" is one node, so reading it gives the wrong price.
    Rule 2 is enforced only at checkout by check_order() with id/total_price.
    `armed` is not checked either — "ซื้อเลย" only opens checkout.
    Not passing means: press back to the live and keep watching.
    """
    if killed:
        return Decision(False, "kill_switch")
    if orders_done >= cfg.max_orders:
        return Decision(False, f"max_orders_reached ({orders_done}/{cfg.max_orders})")
    if keyword_match(title, cfg.keywords) is None:
        return Decision(False, "keyword_mismatch")
    return Decision(True, "detail_ok")


def check_tap_point(
    x: int,
    y: int,
    *,
    screen: tuple[int, int],
    expected_screen: tuple[int, int],
    zone_y: tuple[int, int],
    no_tap_rects: Iterable[tuple[int, int, int, int]] = (),
) -> Decision:
    """Gate for a coordinate tap on the card (the card has no clickable node).

    Refuses if the screen size differs from the recon screen (coordinates would be
    off), if the point is outside the card zone, or inside a no-tap rect such as
    the card's X close button (left/top inclusive, right/bottom exclusive).
    """
    if tuple(screen) != tuple(expected_screen):
        return Decision(False, f"screen_mismatch ({tuple(screen)} != {tuple(expected_screen)})")
    w, h = expected_screen
    if not (0 <= x < w and 0 <= y < h):
        return Decision(False, "off_screen")
    if not (zone_y[0] <= y < zone_y[1]):
        return Decision(False, "outside_card_zone")
    for l, t, r, b in no_tap_rects:
        if l <= x < r and t <= y < b:
            return Decision(False, "no_tap_zone")
    return Decision(True, "tap_ok")


def check_order(
    cfg: Config,
    *,
    price: float | None,
    title: str | None,
    orders_done: int,
    killed: bool = False,
) -> Decision:
    """Gate for the final "place order" tap. Order of checks matters: cheapest/most
    critical first, and every unknown is a refusal."""
    if killed:
        return Decision(False, "kill_switch")
    if orders_done >= cfg.max_orders:
        return Decision(False, f"max_orders_reached ({orders_done}/{cfg.max_orders})")
    if keyword_match(title, cfg.keywords) is None:
        return Decision(False, "keyword_mismatch")
    if price is None:
        return Decision(False, "price_unreadable")
    if price < 0 or price != price:  # negative or NaN
        return Decision(False, "price_invalid")
    if price > cfg.max_price:
        return Decision(False, f"price_over_ceiling ({price} > {cfg.max_price})")
    if not cfg.armed:
        return Decision(False, "dry_run")
    return Decision(True, "armed_and_safe")
