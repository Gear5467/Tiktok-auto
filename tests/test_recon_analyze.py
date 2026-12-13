"""recon/analyze.py on synthetic dumps. These are NOT real TikTok dumps — they model
the cases we must handle (strikethrough + sale price, empty tree, conflicting labels)."""
import json
import re
from pathlib import Path

from recon.analyze import analyze, find_checkout_total, parse_xml, readability, render_md, resolve, selectors_json

PKG = "com.ss.android.ugc.trill"


def node(text="", desc="", rid="", b=(0, 0, 10, 10), cls="android.widget.TextView", click=False, kids="", extra=""):
    return (f'<node text="{text}" content-desc="{desc}" resource-id="{rid}" class="{cls}" package="{PKG}" '
            f'clickable="{str(click).lower()}" bounds="[{b[0]},{b[1]}][{b[2]},{b[3]}]" {extra}>{kids}</node>')


def dump(*kids):
    return f'<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">' \
           f'{node(cls="android.widget.FrameLayout", b=(0, 0, 1080, 2400), kids="".join(kids))}</hierarchy>'


ITEM_ROW = [  # item price row: crossed-out full price next to sale price
    node(text="Apple iPad 10.9 Wi-Fi", b=(200, 300, 900, 360)),
    node(text="฿35,900", rid="item_orig", b=(600, 380, 780, 420)),
    node(text="฿9", rid="item_price", b=(800, 380, 900, 420)),
]


def test_found_by_resource_id_and_label_row():
    nodes = parse_xml(dump(*ITEM_ROW,
                           node(text="ยอดชำระทั้งหมด", b=(40, 2200, 400, 2260)),
                           node(text="฿9", rid="total_amount", b=(700, 2205, 900, 2255)),
                           node(text="สั่งซื้อ", rid="place_order", b=(920, 2180, 1060, 2280), click=True)))
    r = find_checkout_total(nodes)
    assert r["status"] == "FOUND"
    p = r["primary"]
    assert p["value"] == 9.0
    assert p["selectors"][0] == {"by": "resourceId", "value": "total_amount"}
    assert {"by": "label_row", "label": {"attr": "text", "startswith": "ยอดชำระทั้งหมด"}} in p["selectors"]
    for s in p["selectors"]:
        assert [n.text for n in resolve(s, nodes)] == ["฿9"]


def test_strikethrough_on_total_row_is_not_found():
    nodes = parse_xml(dump(node(text="ยอดชำระทั้งหมด", b=(40, 2200, 400, 2260)),
                           node(text="฿35,900", b=(450, 2205, 650, 2255)),
                           node(text="฿9", b=(700, 2205, 900, 2255))))
    r = find_checkout_total(nodes)
    assert r["status"] == "NOT_FOUND"
    assert r["primary"] is None
    assert "ambiguous" in r["evidence"][0]["result"]


def test_two_prices_in_one_node_is_not_found():
    nodes = parse_xml(dump(node(text="ยอดชำระทั้งหมด", b=(40, 2200, 400, 2260)),
                           node(text="฿35,900 ฿9", b=(450, 2205, 900, 2255))))
    assert find_checkout_total(nodes)["status"] == "NOT_FOUND"


def test_inline_label_in_content_desc():
    nodes = parse_xml(dump(*ITEM_ROW, node(desc="ยอดชำระทั้งหมด ฿9.00", b=(40, 2200, 900, 2260))))
    r = find_checkout_total(nodes)
    assert r["status"] == "FOUND"
    assert r["primary"]["value"] == 9.0
    assert r["primary"]["selectors"] == [{"by": "label_inline", "attr": "description", "startswith": "ยอดชำระทั้งหมด"}]


def test_conflicting_labels_not_found():
    nodes = parse_xml(dump(node(text="ยอดชำระทั้งหมด", b=(40, 1500, 400, 1560)),
                           node(text="฿9", b=(700, 1505, 900, 1555)),
                           node(text="รวมทั้งหมด", b=(40, 2200, 400, 2260)),
                           node(text="฿99", b=(700, 2205, 900, 2255))))
    r = find_checkout_total(nodes)
    assert r["status"] == "NOT_FOUND"
    assert "ไม่ตรงกัน" in r["reason"]


def test_agreeing_labels_give_cross_check():
    nodes = parse_xml(dump(node(text="ยอดชำระทั้งหมด", b=(40, 1500, 400, 1560)),
                           node(text="฿9", b=(700, 1505, 900, 1555)),
                           node(text="รวมทั้งหมด", b=(40, 2200, 400, 2260)),
                           node(text="฿9", b=(700, 2205, 900, 2255))))
    r = find_checkout_total(nodes)
    assert r["status"] == "FOUND" and r["primary"]["label"] == "ยอดชำระทั้งหมด"
    assert len(r["cross_checks"]) == 1


def test_non_unique_resource_id_falls_back_to_label_row():
    nodes = parse_xml(dump(node(text="฿9", rid="price", b=(800, 380, 900, 420)),
                           node(text="ยอดชำระทั้งหมด", b=(40, 2200, 400, 2260)),
                           node(text="฿9", rid="price", b=(700, 2205, 900, 2255))))
    r = find_checkout_total(nodes)
    assert r["status"] == "FOUND"
    assert [s["by"] for s in r["primary"]["selectors"]] == ["label_row"]


def test_no_label_not_found():
    nodes = parse_xml(dump(*ITEM_ROW))
    r = find_checkout_total(nodes)
    assert r["status"] == "NOT_FOUND" and not r["evidence"]


def test_empty_tree_readability():
    nodes = parse_xml(dump(*[node(b=(0, i * 10, 10, i * 10 + 10)) for i in range(20)]))
    assert readability(nodes, PKG)["level"] == "none"
    assert find_checkout_total(nodes)["status"] == "NOT_FOUND"


def test_other_package_readability():
    nodes = parse_xml(dump().replace(PKG, "com.android.systemui"))
    assert readability(nodes, None)["level"] == "none"


def test_end_to_end_report(tmp_path):
    cap = tmp_path / "cap"
    cap.mkdir()
    (cap / "02_card.xml").write_text(dump(node(text="Apple iPad 10.9 ฿9", b=(40, 1800, 700, 1900)),
                                          node(text="ซื้อ", b=(800, 1800, 1000, 1900), click=True)), encoding="utf-8")
    (cap / "04_checkout.xml").write_text(dump(*ITEM_ROW,
                                              node(text="ยอดชำระทั้งหมด", b=(40, 2200, 400, 2260)),
                                              node(text="฿9", rid="total_amount", b=(700, 2205, 900, 2255))),
                                         encoding="utf-8")
    (cap / "04_checkout.json").write_text(json.dumps({"package": PKG, "activity": ".CheckoutActivity"}), encoding="utf-8")
    res = analyze(cap, ["iPad"])
    md = render_md(res, tmp_path / "flow.md")
    assert "**FOUND**" in md and "total_amount" in md and ".CheckoutActivity" in md
    sel = selectors_json(res)
    assert sel["checkout_total"]["selectors"][0]["value"] == "total_amount"
    assert sel["buy_buttons"]["02_card"][0]["label"] == "ซื้อ"
    json.dumps(sel, ensure_ascii=False)


def test_recon_scripts_never_tap():
    """Recon is read-only: no click/tap/swipe/press/input calls anywhere in recon/."""
    banned = re.compile(r"\.(click|long_click|double_click|swipe|drag|press|send_keys|set_text|clear_text)\s*\(|"
                        r"input\s+(tap|swipe|keyevent|text)|\.shell\s*\(")
    for f in (Path(__file__).resolve().parent.parent / "recon").glob("*.py"):
        hits = banned.findall(f.read_text(encoding="utf-8"))
        assert not hits, f"{f} contains device-action calls: {hits}"


class FakeDevice:
    """Records every attribute access; only read-only calls are provided."""
    ALLOWED = {"dump_hierarchy", "screenshot", "app_current", "info"}

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        raise AssertionError(f"capture touched device.{name} — recon must be read-only")

    def dump_hierarchy(self, **kw):
        self.calls.append("dump_hierarchy")
        return dump(node(text="ยอดชำระทั้งหมด"))

    def screenshot(self, path):
        self.calls.append("screenshot")
        Path(path).write_bytes(b"png")

    def app_current(self):
        self.calls.append("app_current")
        return {"package": PKG, "activity": ".X"}

    @property
    def info(self):
        return {"displayWidth": 1080, "displayHeight": 2400, "displayRotation": 0}


def test_capture_step_is_read_only(tmp_path):
    from recon.capture import capture_step
    d = FakeDevice()
    meta = capture_step(d, tmp_path, "04_checkout")
    assert set(d.calls) <= FakeDevice.ALLOWED
    assert {p.name for p in tmp_path.iterdir()} == {"04_checkout.xml", "04_checkout.png", "04_checkout.json"}
    assert meta["activity"] == ".X"
