"""Cases live in tests/cases/safety_cases.json (shared with the JS port)."""
import inspect

import pytest

from shared.config import Config
from shared.safety import check_detail, check_order, check_tap_point, keyword_match
from tests.cases import load

C = load("safety_cases.json")


def _cfg(armed: bool) -> Config:
    c = C["config"]
    return Config(keywords=tuple(c["keywords"]), max_price=c["max_price"], max_orders=c["max_orders"]).with_arm(armed)


@pytest.mark.parametrize("case", C["check_order"], ids=lambda c: c["name"])
def test_check_order(case):
    args = {**C["base"], **case["override"]}
    if args["price"] == "NaN":
        args["price"] = float("nan")
    d = check_order(_cfg(case["armed"]), **args)
    assert d.ok is case["ok"]
    assert d.reason.startswith(case["reason"])


@pytest.mark.parametrize("case", C["check_detail"], ids=lambda c: c["name"])
def test_check_detail(case):
    d = check_detail(_cfg(case["armed"]), **{**C["detail_base"], **case["override"]})
    assert d.ok is case["ok"]
    assert d.reason.startswith(case["reason"])


def test_check_detail_takes_no_price():
    # user decision 2026-12-13: detail-page price is unreliable (split / crossed-out nodes) — never an input
    assert "price" not in inspect.signature(check_detail).parameters
    with pytest.raises(TypeError):
        check_detail(_cfg(True), price=9.0, **C["detail_base"])


def test_detail_pass_does_not_imply_order_pass():
    # passing the detail page never authorises the final order: checkout re-checks price + armed
    assert check_detail(_cfg(True), **C["detail_base"]).ok
    assert not check_order(_cfg(False), **C["base"]).ok
    assert not check_order(_cfg(True), **{**C["base"], "price": 699.0}).ok
    assert not check_order(_cfg(True), **{**C["base"], "price": None}).ok


@pytest.mark.parametrize("case", C["check_tap_point"], ids=lambda c: c["name"])
def test_check_tap_point(case):
    kw = {**C["tap_point_base"], **case["override"]}
    d = check_tap_point(case["x"], case["y"], screen=tuple(kw["screen"]), expected_screen=tuple(kw["expected_screen"]),
                        zone_y=tuple(kw["zone_y"]), no_tap_rects=[tuple(r) for r in kw["no_tap_rects"]])
    assert d.ok is case["ok"]
    assert d.reason.startswith(case["reason"])


@pytest.mark.parametrize("case", C["keyword_match"], ids=lambda c: c["title"])
def test_keyword_match(case):
    assert keyword_match(case["title"], case["keywords"]) == case["expected"]


def test_default_config_is_dry_run():
    assert check_order(Config(), **C["base"]).reason == "dry_run"
