"""Cases live in tests/cases/price_cases.json (shared with the JS port)."""
import pytest

from shared.price import has_currency, parse_price, parse_prices
from tests.cases import load

C = load("price_cases.json")


@pytest.mark.parametrize("case", C["parse_price"], ids=lambda c: repr(c["text"]))
def test_parse_price(case):
    assert parse_price(case["text"]) == case["expected"]


@pytest.mark.parametrize("case", C["parse_prices"], ids=lambda c: repr(c["text"]))
def test_parse_prices(case):
    assert parse_prices(case["text"]) == case["expected"]


@pytest.mark.parametrize("case", C["has_currency"], ids=lambda c: repr(c["text"]))
def test_has_currency(case):
    assert has_currency(case["text"]) is case["expected"]
