import pytest

from shared.config import Config
from shared.safety import check_order, keyword_match

SAFE = dict(price=9.0, title="iPad Gen 10 ราคาพิเศษ", orders_done=0)


def armed():
    return Config(keywords=("iPad", "ไอแพด"), max_price=100).with_arm(True)


def test_armed_and_safe_passes():
    d = check_order(armed(), **SAFE)
    assert d.ok and d.reason == "armed_and_safe"


def test_dry_run_is_default_and_never_ok():
    d = check_order(Config(), **SAFE)
    assert not d.ok and d.reason == "dry_run"


@pytest.mark.parametrize("override,reason", [
    ({"price": None}, "price_unreadable"),
    ({"price": 100.01}, "price_over_ceiling"),
    ({"price": 35900.0}, "price_over_ceiling"),
    ({"price": -1.0}, "price_invalid"),
    ({"price": float("nan")}, "price_invalid"),
    ({"title": "AirPods Pro"}, "keyword_mismatch"),
    ({"title": None}, "keyword_mismatch"),
    ({"orders_done": 1}, "max_orders_reached"),
    ({"killed": True}, "kill_switch"),
])
def test_each_rule_blocks_even_when_armed(override, reason):
    d = check_order(armed(), **{**SAFE, **override})
    assert not d.ok
    assert d.reason.startswith(reason)


def test_price_equal_to_ceiling_is_allowed():
    assert check_order(armed(), **{**SAFE, "price": 100.0}).ok


def test_keyword_match_case_and_thai():
    assert keyword_match("ipad air", ["iPad"]) == "iPad"
    assert keyword_match("ไอแพด 9 บาท", ["iPad", "ไอแพด"]) == "ไอแพด"
    assert keyword_match("ＩＰＡＤ", ["iPad"]) == "iPad"  # full-width
    assert keyword_match("Galaxy Tab", ["iPad"]) is None
