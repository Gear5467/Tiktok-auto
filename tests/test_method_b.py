"""Method B flow against a scripted fake phone.

The fake screens are synthetic XML dumps. selectors.json is produced by running the real
recon.analyze on those same screens, so recon and bot are tested together end to end.
"""
import json
import threading

import pytest

from method_b_u2.device import Elem, filter_elems
from method_b_u2.flow import Sniper
from method_b_u2.killswitch import is_volume_down
from method_b_u2.selectors import SelectorError, parse_selectors
from recon.analyze import analyze, load_known, parse_xml, resolve, selectors_json
from shared.config import Config
from shared.logger import EventLogger, read_events
from tests.test_recon_analyze import PKG, dump, node

KNOWN = load_known()
ID = lambda s: f"{PKG}:id/{s}"  # noqa: E731
LIVE_ACT, DETAIL_ACT, CO_ACT = ".LiveActivity", ".ProductDetailActivity", "x.OrderSubmitActivity"

BG = node(cls="android.widget.FrameLayout", b=(0, 0, 1260, 2800))
J8Y = node(rid=ID("j8y"), cls="android.widget.FrameLayout", b=(0, 2224, 1224, 2506))
CHAT = node(rid=ID("pwo"), b=(0, 1700, 900, 2200), kids=node(rid=ID("text"), text="ไอแพดยังมีไหม", b=(20, 1800, 880, 1850)))
TOOLBAR = node(rid=ID("ttlive_toolbar_default"), b=(0, 2506, 1260, 2674),
               kids=node(rid=ID("is7"), click=True, b=(20, 2520, 400, 2660)))


SHOP = "iPadOfficial"   # shop name that contains the keyword by coincidence (real case: KarlynOfficial)


def detail_nodes(title, shop=SHOP):
    """Real structure: title TextView without rid inside id/ga3 ([0,722][1260,2674]); shop name in id/wnz."""
    sheet = (node(text="฿", b=(40, 2200, 70, 2260)) + node(text="318", b=(70, 2200, 160, 2260)) +
             node(text=".36", b=(160, 2200, 220, 2260)) + node(text="฿699.00", b=(240, 2210, 420, 2260)) +
             node(text=title, b=(48, 2312, 1125, 2377)) +
             node(text=shop, rid=ID("wnz"), b=(48, 2400, 600, 2450)))
    return [node(text="รีวิวจากผู้ซื้อ iPad", b=(40, 300, 900, 360)),          # outside ga3: ignored
            node(rid=ID("ga3"), cls="android.widget.FrameLayout", b=(0, 722, 1260, 2674), kids=sheet),
            node(click=True, rid=ID("buy"), b=(640, 2680, 1240, 2790), kids=node(text="ซื้อเลย", b=(800, 2700, 1000, 2760)))]


def sheet_nodes(chips, selected=None):
    out = []
    for i, (label, en) in enumerate(chips):
        x = 40 + i * 220
        sel = "true" if selected == i else "false"
        out.append(node(click=True, rid=ID("chip"), b=(x, 1780, x + 200, 1860),
                        extra=f'enabled="{str(en).lower()}" selected="{sel}"',
                        kids=node(text=label, b=(x + 10, 1790, x + 190, 1850))))
    out.append(node(click=True, rid=ID("sheet_confirm"), b=(40, 2650, 1220, 2780),
                    kids=node(text="ยืนยัน", b=(500, 2690, 760, 2740))))
    return out


def checkout_nodes(total="฿9", title="Apple iPad 10.9 Wi-Fi", label="ยอดรวม (1 รายการ)"):
    return [node(text="สรุปคำสั่งซื้อ", b=(40, 120, 500, 180)),
            node(text=SHOP, rid=ID("wnz"), b=(40, 220, 600, 270)),
            node(text=title, rid=ID("taj"), b=(200, 300, 900, 360)),
            node(text="ยอดรวมค่าสินค้า", rid=ID("desc"), b=(40, 1500, 500, 1550)), node(text="฿699", b=(800, 1500, 1040, 1550)),
            node(text=label, rid=ID("total_title"), b=(40, 2600, 500, 2660)),
            node(text=total, rid=ID("total_price"), b=(600, 2605, 880, 2655)),
            node(click=True, rid=ID("wu8"), b=(900, 2580, 1240, 2700), kids=node(text="สั่งซื้อ", b=(920, 2600, 1040, 2660)))]


# ---------------------------------------------------------------- selectors from the real analyzer

@pytest.fixture(scope="module")
def selectors(tmp_path_factory):
    cap = tmp_path_factory.mktemp("cap")
    meta = lambda act: json.dumps({"package": PKG, "activity": act, "display": {"width": 1260, "height": 2800}})  # noqa: E731
    files = {
        "02_card": ([BG, J8Y, CHAT, TOOLBAR], LIVE_ACT),
        "02b_no_card": ([BG, CHAT, TOOLBAR], LIVE_ACT),
        "03_detail": (detail_nodes("� 【Karlyn】 Recon Product iPad Air…"), DETAIL_ACT),
        "03b_variant": (detail_nodes("� 【Karlyn】 Recon Product iPad Air…") +
                        sheet_nodes([("Blue", True), ("Silver", True)]), DETAIL_ACT),
        "04_checkout": (checkout_nodes(title="Recon Product iPad Air"), CO_ACT),
    }
    for name, (parts, act) in files.items():
        (cap / f"{name}.xml").write_text(dump(*parts), encoding="utf-8")
        (cap / f"{name}.json").write_text(meta(act), encoding="utf-8")
    raw = selectors_json(analyze(cap, ["iPad"], known=KNOWN))
    return raw


@pytest.fixture
def sel(selectors):
    return parse_selectors(selectors)


# ---------------------------------------------------------------- fake phone

class PlaceOrderTapped(AssertionError):
    pass


class FakePhone:
    def __init__(self, title="Apple iPad 10.9 Wi-Fi", total="฿9", co_title=None, label="ยอดรวม (1 รายการ)",
                 chips=(("Blue", True), ("Silver", True)), preselected=None, variant=True,
                 card_after=3, card_until=None, screen=(1260, 2800), on_tap=None):
        self.title, self.total, self.label = title, total, label
        self.co_title = co_title if co_title is not None else title
        self.chips, self.selected, self.variant = list(chips), preselected, variant
        self.card_after, self.card_until = card_after, card_until
        self.screen = screen
        self.on_tap = on_tap
        self.stack = ["live"]
        self.polls = 0
        self.taps, self.clicks, self.backs = [], [], 0
        self.within_queries: list[str] = []

    def __getattr__(self, name):
        raise AssertionError(f"bot called device.{name}() — not allowed")

    # what is on screen
    def card_visible(self):
        return self.polls >= self.card_after and (self.card_until is None or self.polls < self.card_until)

    def nodes(self):
        top = self.stack[-1]
        if top == "live":
            parts = [BG, CHAT, TOOLBAR] + ([J8Y] if self.card_visible() else [])
        elif top == "detail":
            parts = detail_nodes(self.title)
        elif top == "variant":
            parts = detail_nodes(self.title) + sheet_nodes(self.chips, self.selected)
        else:
            parts = checkout_nodes(self.total, self.co_title, self.label)
        return parse_xml(dump(*parts))

    # Device protocol
    def find(self, sel):
        if sel.get("value") == ID("j8y"):
            self.polls += 1
        nodes = self.nodes()
        if sel.get("within"):           # descendants of the given rid (approximated by bounds)
            boxes = [n.bounds for n in nodes if n.rid == sel["within"]]
            nodes = [n for n in nodes if n.rid != sel["within"] and any(
                b[0] <= n.bounds[0] and n.bounds[2] <= b[2] and b[1] <= n.bounds[1] and n.bounds[3] <= b[3]
                for b in boxes)]
            self.within_queries.append(sel["within"])
        ns = resolve({k: v for k, v in sel.items() if k not in ("within", "first")}, nodes)
        es = [Elem(text=n.text, bounds=n.bounds, rid=n.rid, enabled=n.enabled, selected=n.selected,
                   clickable=n.clickable) for n in ns]
        if sel.get("first"):
            es = es[:1]
        return filter_elems(sel, es)

    def tap(self, x, y):
        self.taps.append((x, y))
        if self.on_tap:
            self.on_tap(self)
        if self.stack[-1] == "live" and self.card_visible():
            self.stack.append("detail")

    def click(self, e):
        """Like a real tap: act on the innermost clickable node under the element's centre."""
        x, y = e.center
        hit = [n for n in self.nodes() if n.clickable and n.bounds[0] <= x < n.bounds[2] and n.bounds[1] <= y < n.bounds[3]]
        target = min(hit, key=lambda n: n.area) if hit else None
        rid = target.rid if target else ""
        self.clicks.append((self.stack[-1], rid, e.text))
        if rid == ID("wu8"):
            raise PlaceOrderTapped("bot tapped the place-order button")
        top = self.stack[-1]
        if top == "detail" and rid == ID("buy"):
            self.stack.append("variant" if self.variant else "checkout")
        elif top == "variant" and rid == ID("chip"):
            self.selected = next(i for i in range(len(self.chips)) if 40 + i * 220 == target.bounds[0])
        elif top == "variant" and rid == ID("sheet_confirm"):
            self.stack[-1] = "checkout"

    def back(self):
        self.backs += 1
        assert self.stack[-1] != "live", "pressed back on the live (would leave the live)"
        self.stack.pop()

    def activity(self):
        return {"live": LIVE_ACT, "detail": DETAIL_ACT, "variant": DETAIL_ACT, "checkout": CO_ACT}[self.stack[-1]]

    def screen_size(self):
        return self.screen

    def screenshot(self, path):
        open(path, "wb").write(b"png")


def cfg(**kw):
    base = dict(keywords=("iPad", "ไอแพด"), max_price=100, poll_interval_ms=1, step_timeout_ms=300,
                retap_cooldown_ms=30)
    base.update(kw)
    return Config(**base)


def run(tmp_path, sel, phone, kill=None, **kw):
    kw.setdefault("max_attempts", 5)   # a regression must fail, not hang the suite
    log = EventLogger("method_b", log_dir=tmp_path, run_id="t")
    result = Sniper(cfg(**kw.pop("cfg", {})), sel, phone, log, kill or threading.Event(), **kw).run()
    log.close()
    evs = read_events(log.path)
    return result, evs, [e["event"] for e in evs]


# ---------------------------------------------------------------- tests

def test_selectors_from_recon_are_complete(selectors):
    s = parse_selectors(selectors)
    assert s.card.detector["value"] == ID("j8y") and (s.card.tap_x, s.card.tap_y) == (180, 2360)
    assert s.detail_title["by"] == "keyword_in_container" and s.detail_title["container"] == ID("ga3")
    assert ID("wnz") in s.detail_title["exclude_rids"]
    assert s.checkout_title == {"by": "resourceId", "value": ID("taj")}
    assert s.total.value == {"by": "resourceId", "value": ID("total_price")}
    assert s.variant is not None and s.variant.groups[0]["value"] == ID("chip")
    assert "place_order" not in s.__dataclass_fields__           # bot never even loads it


def test_happy_path_dry_run_stops_at_checkout(tmp_path, sel):
    phone = FakePhone()
    result, evs, names = run(tmp_path, sel, phone)
    assert result == "dry_run"
    assert names == ["run_start", "card_seen", "tap_card", "detail_seen", "tap_buy", "info", "info", "info",
                     "checkout_seen", "price_read", "screenshot", "aborted", "run_end"]
    assert phone.taps == [(180, 2360)]
    assert [c[1] for c in phone.clicks] == [ID("buy"), ID("chip"), ID("sheet_confirm")]
    price = next(e for e in evs if e["event"] == "price_read")["detail"]
    assert price["price"] == 9.0
    assert next(e for e in evs if e["event"] == "aborted")["detail"]["reason"] == "dry_run"
    assert evs[-1]["detail"]["orders_done"] == 0
    assert all(isinstance(e["ts_ms"], int) for e in evs)
    assert (tmp_path / "method_b_t" / "decision_001.png").exists()


def test_no_variant_sheet_goes_straight_to_checkout(tmp_path, sel):
    result, _, names = run(tmp_path, sel, FakePhone(variant=False))
    assert result == "dry_run" and "info" not in names[:-1]


def test_detail_keyword_mismatch_backs_and_keeps_watching(tmp_path, sel):
    phone = FakePhone(title="AirPods Pro 2", card_after=2, card_until=None)
    result, evs, names = run(tmp_path, sel, phone, max_attempts=2)
    assert result == "max_attempts"
    assert names.count("detail_rejected") == 2 and names.count("back") == 2
    assert "tap_buy" not in names and phone.stack == ["live"]
    assert next(e for e in evs if e["event"] == "detail_rejected")["detail"]["reason"] == "keyword_mismatch"


def test_rejected_card_not_retapped_before_cooldown(tmp_path, sel):
    phone = FakePhone(title="AirPods Pro 2")
    _, evs, _ = run(tmp_path, sel, phone, max_attempts=2, cfg={"retap_cooldown_ms": 80})
    taps = [e["ts_ms"] for e in evs if e["event"] == "tap_card"]
    backs = [e["ts_ms"] for e in evs if e["event"] == "back"]
    assert len(taps) == 2 and taps[1] - backs[0] >= 80


def test_card_disappearing_rearms_immediately(tmp_path, sel):
    phone = FakePhone(title="AirPods Pro 2", card_after=2)
    seen = []

    def hide_then_show(p):           # after the first tap the card goes away, then a new one comes
        seen.append(p.polls)
        p.card_after, p.card_until = p.polls + 6, None
    phone.on_tap = hide_then_show
    result, _, names = run(tmp_path, sel, phone, max_attempts=2, cfg={"retap_cooldown_ms": 100000})
    assert result == "max_attempts" and names.count("tap_card") == 2


@pytest.mark.parametrize("total,reason", [
    ("฿35,900", "price_over_ceiling"),
    ("฿100.01", "price_over_ceiling"),
    ("฿35,900 ฿9", "price_unreadable"),
    ("9", "price_unreadable"),
    ("", "price_unreadable"),
])
def test_checkout_price_rejections_never_tap_order(tmp_path, sel, total, reason):
    phone = FakePhone(total=total)
    result, evs, names = run(tmp_path, sel, phone, max_attempts=1)
    ab = [e["detail"]["reason"] for e in evs if e["event"] == "aborted"]
    assert any(r.startswith(reason) for r in ab), ab
    assert result == "max_attempts" and phone.stack == ["live"]
    assert "screenshot" in names


def test_subtotal_label_in_total_title_is_unreadable(tmp_path, sel):
    phone = FakePhone(label="ยอดรวมค่าสินค้า")
    _, evs, _ = run(tmp_path, sel, phone, max_attempts=1)
    pr = next(e for e in evs if e["event"] == "price_read")["detail"]
    assert pr["price"] is None and pr["raw"].startswith("label_mismatch")


def test_checkout_title_mismatch_rejected(tmp_path, sel):
    phone = FakePhone(co_title="AirPods Pro 2")
    _, evs, _ = run(tmp_path, sel, phone, max_attempts=1)
    assert any(e["detail"].get("reason") == "keyword_mismatch" for e in evs if e["event"] == "aborted")


def test_variant_skips_disabled_and_out_of_stock(tmp_path, sel):
    phone = FakePhone(chips=(("Blue", False), ("Gold หมด", True), ("Silver", True)))
    result, evs, _ = run(tmp_path, sel, phone)
    assert result == "dry_run"
    opt = next(e for e in evs if e["detail"].get("what") == "variant_option")["detail"]
    assert opt["text"] == "Silver"
    assert phone.selected == 2


def test_variant_keeps_preselected_option(tmp_path, sel):
    phone = FakePhone(preselected=1)
    result, _, _ = run(tmp_path, sel, phone)
    assert result == "dry_run"
    assert [c[1] for c in phone.clicks] == [ID("buy"), ID("sheet_confirm")]   # no chip tapped
    assert phone.selected == 1


def test_variant_all_unavailable_backs_out(tmp_path, sel):
    phone = FakePhone(chips=(("Blue", False), ("Gold หมด", True)))
    result, evs, _ = run(tmp_path, sel, phone, max_attempts=1)
    assert any(e["detail"].get("reason", "").startswith("variant_group_0_unavailable") for e in evs)
    assert phone.stack == ["live"] and result == "max_attempts"


def test_kill_switch_mid_flow_stops_everything(tmp_path, sel):
    kill = threading.Event()
    phone = FakePhone(on_tap=lambda p: kill.set())
    result, evs, names = run(tmp_path, sel, phone, kill=kill)
    assert result == "kill_switch"
    assert phone.clicks == [] and "tap_buy" not in names
    assert any(e["event"] == "aborted" and e["detail"]["reason"] == "kill_switch" for e in evs)


def test_kill_while_watching(tmp_path, sel):
    kill = threading.Event()
    kill.set()
    result, _, _ = run(tmp_path, sel, FakePhone(card_after=10**9), kill=kill)
    assert result == "kill_switch"


def test_other_screen_resolution_refuses_before_any_tap(tmp_path, sel):
    phone = FakePhone(screen=(1080, 2400))
    result, evs, _ = run(tmp_path, sel, phone)
    assert result == "tap_point_refused" and phone.taps == []


def test_armed_config_is_refused(tmp_path, sel):
    log = EventLogger("method_b", log_dir=tmp_path)
    with pytest.raises(ValueError):
        Sniper(cfg().with_arm(True), sel, FakePhone(), log, threading.Event())
    log.close()


def test_bot_cli_refuses_arm():
    from method_b_u2.bot import main
    assert main(["--arm"]) == 2


def test_missing_selectors_refuse_start(selectors):
    for key in ("card_presence", "detail_title", "checkout_total", "checkout_title", "live_activity"):
        broken = {**selectors, key: None}
        with pytest.raises(SelectorError):
            parse_selectors(broken)
    with pytest.raises(SelectorError):
        parse_selectors({**selectors, "card_presence": {**selectors["card_presence"], "detector_tap": True}})
    with pytest.raises(SelectorError):
        parse_selectors({**selectors, "checkout_total": {**selectors["checkout_total"],
                                                          "selectors": [{"by": "resourceId", "value": ID("desc")}]}})


def test_volume_down_parser():
    assert is_volume_down("/dev/input/event3: EV_KEY       KEY_VOLUMEDOWN       DOWN")
    assert not is_volume_down("/dev/input/event3: EV_KEY       KEY_VOLUMEDOWN       UP")
    assert not is_volume_down("/dev/input/event3: EV_KEY       KEY_VOLUMEUP         DOWN")
    assert not is_volume_down("/dev/input/event1: EV_ABS       ABS_MT_POSITION_X    000002d0")


def test_flow_never_uses_dump_hierarchy():
    import pathlib
    for f in pathlib.Path(__file__).resolve().parent.parent.joinpath("method_b_u2").glob("*.py"):
        assert "dump_hierarchy" not in f.read_text(encoding="utf-8").split('"""', 2)[-1], f


class UiObjectNotFoundError(Exception):
    """Same class name as uiautomator2.exceptions.UiObjectNotFoundError (matched by name)."""


class MockRpc:
    def __init__(self, supported=True):
        self.cfg = {"actionAcknowledgmentTimeout": 500, "keyInjectionDelay": 0, "scrollAcknowledgmentTimeout": 200,
                    "waitForIdleTimeout": 10000, "waitForSelectorTimeout": 10000}
        self.supported, self.sets = supported, []

    def getConfigurator(self):
        if not self.supported:
            raise RuntimeError("method not found")
        return dict(self.cfg)

    def setConfigurator(self, c):
        self.sets.append(dict(c))
        self.cfg = dict(c)
        return c


class MockU2:
    """Stand-in for uiautomator2 3.11.1 Device: d(**kw) -> UiObject with info_list() (method),
    info / exists / count (properties), child(**kw); d.jsonrpc get/setConfigurator."""

    def __init__(self, infos, rpc=None, child_error=None):
        self.infos, self.queries, self.clicks, self.pressed, self.shots = infos, [], [], [], []
        self.settings = {}
        self.jsonrpc = rpc or MockRpc()
        self.child_error = child_error
        self.calls: list[str] = []

    def _q(self, key, label):
        mock = self

        class Q:
            def info_list(self):          # a METHOD in uiautomator2 3.11.1 (not a property)
                mock.calls.append(f"info_list:{label}")
                if label.startswith("child") and mock.child_error:
                    raise mock.child_error
                return mock.infos.get(key, [])

            @property
            def info(self):
                mock.calls.append(f"info:{label}")
                found = [i for i in mock.infos.get(key, []) if i is not None]
                if not found:
                    raise UiObjectNotFoundError({"code": -32002})
                return found[0]

            @property
            def count(self):
                return len(mock.infos.get(key, []))

            @property
            def exists(self):
                return bool(mock.infos.get(key))

            def child(self, **ckw):
                return mock._q(("child", key, tuple(ckw.items())[0]), "child")
        return Q()

    def __call__(self, **kw):
        self.queries.append(kw)
        key = tuple(kw.items())[0]
        return self._q(key, key[0])

    def click(self, x, y):
        self.clicks.append((x, y))

    def press(self, key):
        self.pressed.append(key)

    def app_current(self):
        return {"package": PKG, "activity": LIVE_ACT}

    def window_size(self):
        return (1260, 2800)

    def screenshot(self, filename=None, quality=80, **kw):
        if filename:
            import pathlib
            pathlib.Path(filename).write_bytes(b"png")
            self.shots.append(filename)
            return None
        from PIL import Image
        return Image.new("RGB", (1260, 2800))


def _info(rid, b, text="", **kw):
    return {"resourceName": rid, "text": text, "bounds": dict(zip(("left", "top", "right", "bottom"), b)),
            "enabled": kw.get("enabled", True), "selected": kw.get("selected", False), "clickable": kw.get("clickable", False)}


def test_u2_adapter_translation():
    from method_b_u2.device import U2Device
    j8y = ID("j8y")
    m = MockU2({("resourceId", j8y): [_info(j8y, (0, 2224, 1224, 2506)), _info(j8y, (0, 2510, 1224, 2600))],
                ("textStartsWith", "สั่งซื้อ"): [_info("", (0, 0, 10, 10), "สั่งซื้อ")]})
    dev = U2Device(m)
    assert m.settings["operation_delay"] == (0, 0)
    sel = {"by": "resourceId_in_zone", "value": j8y, "zone": [2220, 2500], "min_area": 1, "toolbar_y_min": 2506}
    found = dev.find(sel)
    assert [e.bounds for e in found] == [(0, 2224, 1224, 2506)]           # toolbar copy filtered out
    assert dev.find({"by": "text_startswith", "value": "สั่งซื้อ", "not": ["สั่งซื้ออีก"]})[0].text == "สั่งซื้อ"
    dev.click(found[0])
    dev.tap(180, 2360)
    dev.back()
    assert m.clicks == [(612, 2365), (180, 2360)] and m.pressed == ["back"]
    assert dev.activity() == LIVE_ACT and dev.screen_size() == (1260, 2800)


# ---------------------------------------------------------------- titles: ga3 container + taj vs shop name

def test_detail_shop_name_with_keyword_does_not_pass(tmp_path, sel):
    # product is not the target, but the shop name (wnz) and a review outside ga3 contain "iPad"
    phone = FakePhone(title="AirPods Pro 2")
    _, evs, names = run(tmp_path, sel, phone, max_attempts=1)
    rej = next(e for e in evs if e["event"] == "detail_rejected")["detail"]
    assert rej["reason"] == "keyword_mismatch" and "tap_buy" not in names
    seen = next(e for e in evs if e["event"] == "detail_seen")["detail"]
    assert SHOP not in seen["texts_in_container"]            # wnz excluded even inside ga3


def test_detail_truncated_title_in_ga3_passes(tmp_path, sel):
    phone = FakePhone(title="� 【Karlyn】 Apple iPad 10.9 Wi-Fi 64GB สีฟ้า ประกันศูนย์…", co_title="Apple iPad 10.9")
    result, evs, _ = run(tmp_path, sel, phone)
    assert result == "dry_run"
    assert next(e for e in evs if e["event"] == "detail_seen")["detail"]["title"].startswith("� 【Karlyn】")


def test_checkout_shop_name_with_keyword_does_not_pass(tmp_path, sel):
    # checkout product title (taj) lacks the keyword; shop name (wnz) has it -> must be rejected
    phone = FakePhone(co_title="AirPods Pro 2")
    _, evs, _ = run(tmp_path, sel, phone, max_attempts=1)
    ab = next(e for e in evs if e["event"] == "aborted" and e["detail"].get("step") == "checkout")["detail"]
    assert ab["reason"] == "keyword_mismatch" and ab["title"] == "AirPods Pro 2"


def test_selectors_refuse_shop_name_as_title(selectors):
    with pytest.raises(SelectorError):
        parse_selectors({**selectors, "checkout_title": {"by": "resourceId", "value": ID("wnz")}})
    with pytest.raises(SelectorError):
        parse_selectors({**selectors, "checkout_title": {"by": "keyword_in_container", "container": ID("ga3"),
                                                         "class": "android.widget.TextView"}})


# ---------------------------------------------------------------- uiautomator2 3.11.1 API (real library)

def test_installed_u2_info_list_is_a_method():
    """Regression: the bot crashed on the vivo with "'method' object is not iterable"."""
    import inspect
    u2sel = pytest.importorskip("uiautomator2._selector")
    attr = inspect.getattr_static(u2sel.UiObject, "info_list")
    assert inspect.isfunction(attr)                        # called as q.info_list()


def test_info_list_property_style_and_errors():
    from method_b_u2.device import _info_list

    class Prop:
        info_list = [{"text": "a"}]

    class Meth:
        def info_list(self):
            return [{"text": "b"}]

    class UiObjectNotFoundError(Exception):
        pass

    class NotFound:
        def info_list(self):
            raise UiObjectNotFoundError()

    class Broken:
        def info_list(self):
            raise ConnectionError("rpc down")

    assert _info_list(Prop()) == [{"text": "a"}] and _info_list(Meth()) == [{"text": "b"}]
    assert _info_list(NotFound()) == []
    with pytest.raises(ConnectionError):       # a dead RPC must not look like "no card"
        _info_list(Broken())


# ---------------------------------------------------------------- selfcheck (read-only)

def test_selfcheck_is_read_only(tmp_path, selectors):
    from method_b_u2.selfcheck import run_checks
    j8y = ID("j8y")
    m = MockU2({("resourceId", j8y): [_info(j8y, (0, 2224, 1224, 2506))]})
    res = run_checks(m, selectors, repeat=2, shot_dir=tmp_path)
    assert m.clicks == [] and m.pressed == []                     # never touched the phone
    by = {r.name: r for r in res}
    assert {n for n, r in by.items() if r.status == "SKIP"} == {"click()", "tap()", "back()"}
    assert not [r for r in res if r.status == "FAIL"], [r.line() for r in res if r.status == "FAIL"]
    assert by["find card_presence (j8y, ตรวจเท่านั้น)"].info.startswith("1 match")
    assert by["parse_selectors(selectors.json)"].status == "PASS"
    assert len(by["activity()"].ms) == 2 and m.shots


def test_selfcheck_reports_failures_and_continues(selectors):
    from method_b_u2.selfcheck import run_checks

    class Broken(MockU2):
        def app_current(self):
            raise RuntimeError("adb gone")
    res = run_checks(Broken({}), selectors, repeat=1, shot_dir=None)
    by = {r.name: r for r in res}
    assert by["activity()"].status == "FAIL" and "adb gone" in by["activity()"].info
    assert by["screen_size()"].status == "PASS"


def test_selfcheck_readonly_wrapper_refuses_actions():
    from method_b_u2.device import U2Device
    from method_b_u2.selfcheck import ReadOnlyDevice, ReadOnlyViolation
    m = MockU2({})
    dev = ReadOnlyDevice(U2Device(m))
    for name in ("click", "tap", "back"):
        with pytest.raises(ReadOnlyViolation):
            getattr(dev, name)
    assert m.clicks == [] and m.pressed == []


def test_selfcheck_source_has_no_input_calls():
    import pathlib
    import re
    src = pathlib.Path(__file__).resolve().parent.parent.joinpath("method_b_u2", "selfcheck.py").read_text(encoding="utf-8")
    code = re.sub(r'""".*?"""', "", src, flags=re.S)
    for pat in (r"\.click\(", r"\.tap\(", r"\.back\(", r"\.press\(", r"swipe", r"input ", r"\.shell\(",
                r"send_keys", r"long_click", r"dump_hierarchy"):
        assert not re.search(pat, code), pat


# ---------------------------------------------------------------- vivo run 2: None entries, ga3 absent, speed

def test_info_list_null_entries_are_skipped():
    """A chat node that scrolls away between the server's count and fetch comes back as null:
    'NoneType' object has no attribute 'get' on the vivo."""
    from method_b_u2.device import U2Device
    tv = ("className", "android.widget.TextView")
    m = MockU2({tv: [_info("", (0, 100, 500, 150), "a"), None, _info("", (0, 200, 500, 250), "b"), None]})
    assert [e.text for e in U2Device(m).find({"by": "className", "value": tv[1]})] == ["a", "b"]


def test_detail_title_without_ga3_is_empty_not_crash():
    from method_b_u2.device import U2Device
    ga3 = ID("ga3")
    m = MockU2({})                                 # live screen: no ga3, no TextView inside it
    dev = U2Device(m)
    assert dev.find({"by": "resourceId", "value": ga3}) == []
    assert dev.find({"by": "className", "value": "android.widget.TextView", "within": ga3}) == []


def test_detail_never_loads_goes_back(tmp_path, sel):
    # tap opens a screen without ga3 (e.g. a different sheet) -> detail_timeout + back, no crash
    phone = FakePhone(on_tap=lambda p: setattr(p, "title", None))
    phone_nodes = phone.nodes
    phone.nodes = lambda: [n for n in phone_nodes() if n.rid != ID("ga3")] if phone.stack[-1] == "detail" else phone_nodes()
    _, evs, names = run(tmp_path, sel, phone, max_attempts=1)
    ab = next(e for e in evs if e["event"] == "aborted")["detail"]
    assert ab["reason"] == "detail_timeout" and "back" in names and "tap_buy" not in names


def test_fast_config_sets_idle_and_selector_wait_to_zero():
    from method_b_u2.device import U2Device
    m = MockU2({})
    dev = U2Device(m)
    assert m.jsonrpc.cfg["waitForIdleTimeout"] == 0 and m.jsonrpc.cfg["waitForSelectorTimeout"] == 0
    assert m.jsonrpc.cfg["actionAcknowledgmentTimeout"] == 500              # other keys preserved
    assert dev.config_before["waitForIdleTimeout"] == 10000 and dev.config_error == ""
    m2 = MockU2({}, rpc=MockRpc(supported=False))
    assert U2Device(m2).config_error.startswith("RuntimeError")             # old server: report, keep going
    m3 = MockU2({})
    U2Device(m3, fast=False)
    assert m3.jsonrpc.sets == []


def test_card_watch_uses_single_objinfo():
    from method_b_u2.device import U2Device
    j8y = ID("j8y")
    m = MockU2({("resourceId", j8y): [_info(j8y, (0, 2224, 1224, 2506))]})
    dev = U2Device(m)
    zone = {"by": "resourceId_in_zone", "value": j8y, "zone": [2220, 2500], "min_area": 1, "toolbar_y_min": 2506}
    assert len(dev.find({**zone, "first": True})) == 1 and m.calls == [f"info:resourceId"]
    assert dev.find({**zone, "value": ID("nope"), "first": True}) == []     # not found -> no card
    m2 = MockU2({("resourceId", j8y): [_info(j8y, (0, 2510, 1224, 2600))]})  # only the toolbar copy
    assert U2Device(m2).find({**zone, "first": True}) == []


def test_bot_card_loop_uses_first(tmp_path, sel):
    phone = FakePhone()
    seen = []
    orig = phone.find
    phone.find = lambda s: (seen.append(dict(s)), orig(s))[1]
    run(tmp_path, sel, phone)
    card = [s for s in seen if s.get("value") == ID("j8y")]
    assert card and all(s.get("first") is True for s in card)


def test_within_queries_descendants_and_falls_back():
    from method_b_u2.device import U2Device
    ga3, tv = ID("ga3"), "android.widget.TextView"
    key = ("child", ("resourceId", ga3), ("className", tv))
    m = MockU2({key: [_info("", (48, 2312, 1125, 2377), "【Karlyn】 iPad…")],
                ("className", tv): [_info("", (48, 2312, 1125, 2377), "【Karlyn】 iPad…"), _info(ID("text"), (0, 1500, 900, 1550), "chat")]})
    dev = U2Device(m)
    assert [e.text for e in dev.find({"by": "className", "value": tv, "within": ga3})] == ["【Karlyn】 iPad…"]
    m2 = MockU2(m.infos, child_error=RuntimeError("child chain not supported"))
    dev2 = U2Device(m2)
    got = dev2.find({"by": "className", "value": tv, "within": ga3})
    assert dev2.within_ok is False and len(got) == 2    # whole screen; callers filter by bounds


def test_variant_labels_only_from_option_descendants(tmp_path, sel):
    phone = FakePhone(chips=(("Blue หมด", True), ("Silver", True)))
    result, evs, _ = run(tmp_path, sel, phone)
    assert ID("chip") in phone.within_queries
    opt = next(e for e in evs if e["detail"].get("what") == "variant_option")["detail"]
    assert opt["text"] == "Silver"


def test_selfcheck_bench_is_read_only_and_restores_config(selectors):
    from method_b_u2.selfcheck import run_bench
    j8y = ID("j8y")
    m = MockU2({("resourceId", j8y): [_info(j8y, (0, 2224, 1224, 2506))],
                ("className", "android.widget.TextView"): [_info("", (0, 0, 9, 9), "x"), None]})
    rows, notes = run_bench(m, selectors, repeat=3, budget_s=5, adb=False)
    assert m.clicks == [] and m.pressed == []
    assert not [r for r in rows if r.error], [r.line() for r in rows if r.error]
    assert {r.config for r in rows} >= {"fast", "default"}
    assert m.jsonrpc.cfg["waitForIdleTimeout"] == 10000                    # restored
    assert any("null" in r.result for r in rows if r.name.startswith("TextView ทั้งจอ"))
    assert any("ใช้ u2 ต่อได้" in n for n in notes)
