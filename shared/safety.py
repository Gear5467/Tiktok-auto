"""The 5 safety rules as pure functions, so every method shares one tested gate.

Every method MUST call `check_order(...)` right before the final order tap and
tap only when it returns Decision(ok=True).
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
