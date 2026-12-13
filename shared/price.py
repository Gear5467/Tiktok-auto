"""Price parsing for Thai TikTok Shop text.

Handles: "฿9", "฿1,290", "1,290.50 บาท", "THB 99.00", "฿ 9.-", Thai digits.
Design rule: when in doubt return None — callers must treat None as "abort".
"""
from __future__ import annotations

import re
import unicodedata

_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

# A number: 1-3 digits then groups of ",ddd", or plain digits; optional .dd decimals.
_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_PRICE_RE = re.compile(rf"(?<![\d.,])({_NUM})(?![\d,]|\.\d)")
_CURRENCY_RE = re.compile(r"฿|บาท|thb|baht", re.IGNORECASE)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_THAI_DIGITS)
    # Collapse spaces inside numbers that OCR sometimes inserts: "1, 290" -> "1,290"
    text = re.sub(r"(?<=\d)\s*([,.])\s*(?=\d)", r"\1", text)
    return text


def parse_prices(text: str | None) -> list[float]:
    """All prices found in text, in order of appearance."""
    if not text:
        return []
    t = _normalize(text)
    return [float(m.group(1).replace(",", "")) for m in _PRICE_RE.finditer(t)]


def parse_price(text: str | None) -> float | None:
    """Parse exactly one price from text.

    Returns None if there is no price, or if the text holds several *different*
    numbers (e.g. sale price + crossed-out price) — ambiguous means abort.
    Read the price from a node/zone that holds only the total.
    """
    prices = parse_prices(text)
    if not prices:
        return None
    if len(set(prices)) != 1:
        return None
    p = prices[0]
    if p < 0:
        return None
    return p


def has_currency(text: str | None) -> bool:
    return bool(text) and bool(_CURRENCY_RE.search(text))
