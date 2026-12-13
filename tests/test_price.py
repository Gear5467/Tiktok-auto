import pytest

from shared.price import has_currency, parse_price, parse_prices


@pytest.mark.parametrize("text,expected", [
    ("฿9", 9.0),
    ("฿ 9", 9.0),
    ("฿9.-", 9.0),
    ("฿1,290", 1290.0),
    ("฿35,900.00", 35900.0),
    ("1,290.50 บาท", 1290.50),
    ("THB 99.00", 99.0),
    ("รวม ฿19", 19.0),
    ("ยอดชำระทั้งหมด ฿10.00", 10.0),
    ("฿๙๙", 99.0),                 # Thai digits
    ("฿1, 290", 1290.0),           # OCR-inserted space
    ("฿ 1 . 50", 1.5),
    ("฿9 x2 ... ฿9", None),        # 9 and 2 differ -> ambiguous
    ("฿9  ฿9", 9.0),               # same price repeated is fine
    ("0", 0.0),
])
def test_parse_price(text, expected):
    assert parse_price(text) == expected


@pytest.mark.parametrize("text", [None, "", "฿", "ซื้อเลย", "Buy now", "฿--", "12,34"])
def test_parse_price_unreadable_returns_none(text):
    assert parse_price(text) is None


def test_ambiguous_sale_and_original_price_returns_none():
    # Sale price next to crossed-out full price: must NOT pick one silently.
    assert parse_price("฿9 ฿35,900") is None
    assert parse_prices("฿9 ฿35,900") == [9.0, 35900.0]


def test_has_currency():
    assert has_currency("฿9")
    assert has_currency("9 บาท")
    assert has_currency("THB 9")
    assert not has_currency("9")
    assert not has_currency(None)
