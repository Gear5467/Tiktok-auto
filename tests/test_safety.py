"""Cases live in tests/cases/safety_cases.json (shared with the JS port)."""
import pytest

from shared.config import Config
from shared.safety import check_detail, check_order, keyword_match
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
    args = {**C["base"], **case["override"]}
    if args["price"] == "NaN":
        args["price"] = float("nan")
    d = check_detail(_cfg(case["armed"]), **args)
    assert d.ok is case["ok"]
    assert d.reason.startswith(case["reason"])


def test_detail_pass_does_not_imply_order_pass():
    # passing the detail page never authorises the final order: checkout re-checks with armed
    args = dict(C["base"])
    assert check_detail(_cfg(False), **args).ok
    assert not check_order(_cfg(False), **args).ok


@pytest.mark.parametrize("case", C["keyword_match"], ids=lambda c: c["title"])
def test_keyword_match(case):
    assert keyword_match(case["title"], case["keywords"]) == case["expected"]


def test_default_config_is_dry_run():
    assert check_order(Config(), **C["base"]).reason == "dry_run"
