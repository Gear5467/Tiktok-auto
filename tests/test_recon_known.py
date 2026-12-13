"""Task 2.5: hand-confirmed selectors from the real dump (recon/known_selectors.json).
Fixtures are synthetic but use the real resource-ids / texts reported from 20261213-203243."""
import json

import pytest

from recon.analyze import (analyze, buy_buttons, card_zone_report, find_checkout_total, find_place_order,
                           load_known, parse_xml, render_md, resolve, selectors_json)
from tests.test_recon_analyze import PKG, dump, node

KNOWN = load_known()
ID = lambda s: f"{PKG}:id/{s}"  # noqa: E731

HEADER = node(text="สรุปคำสั่งซื้อ", b=(40, 120, 500, 180))
ITEM = [node(text="Apple iPad 10.9 Wi-Fi", b=(200, 300, 900, 360)),
        node(text="฿35,900", b=(600, 380, 780, 420)),
        node(text="฿9", b=(800, 380, 900, 420))]
SUBTOTAL = [node(text="ยอดรวมค่าสินค้า", rid=ID("desc"), b=(40, 1500, 500, 1550)),
            node(text="฿9", b=(800, 1500, 1040, 1550))]
SHIPPING = [node(text="ค่าจัดส่ง", b=(40, 1570, 400, 1620)), node(text="฿40", b=(800, 1570, 1040, 1620))]
TOTAL = [node(text="ยอดรวม (1 รายการ)", rid=ID("total_title"), b=(40, 2200, 500, 2260)),
         node(text="฿49", rid=ID("total_price"), b=(600, 2205, 880, 2255))]
ORDER_BTN = node(click=True, rid=ID("wu8"), cls="android.widget.FrameLayout", b=(900, 2180, 1060, 2280),
                 kids=node(text="สั่งซื้อ", b=(920, 2200, 1040, 2260)))


def checkout(*parts):
    return parse_xml(dump(*parts))


REAL = lambda: checkout(HEADER, *ITEM, *SUBTOTAL, *SHIPPING, *TOTAL, ORDER_BTN)  # noqa: E731


def test_known_file_has_real_ids():
    assert KNOWN["checkout_total"]["value_rid"] == ID("total_price")
    assert KNOWN["checkout_total"]["label_rid"] == ID("total_title")
    assert ID("desc") in KNOWN["forbidden_total"]["rids"]
    assert KNOWN["place_order"]["rid"] == ID("wu8")
    assert KNOWN["checkout_activity"] == "OrderSubmitActivity"
    assert KNOWN["card_zone"]["y"] == [2220, 2510]
    assert KNOWN["card_zone"]["screen"] == [1260, 2800]
    assert {ID("text"), ID("fbx"), ID("pwo")} <= set(KNOWN["card_zone"]["exclude_rids"])
    assert KNOWN["card_tap_policy"]["tap_card_without_keyword"] is True


# ------------------------------------------------ total_price vs desc

def test_total_price_is_primary_not_desc():
    r = find_checkout_total(REAL(), KNOWN)
    assert r["status"] == "FOUND"
    p = r["primary"]
    assert p["source"] == "known"
    assert p["value"] == 49.0                      # amount to pay, not the ฿9 merchandise subtotal
    assert p["selectors"] == [{"by": "resourceId", "value": ID("total_price")}]
    assert p["require_label"]["value"] == ID("total_title")
    assert "ยอดรวมค่าสินค้า" in p["require_label"]["not_startswith"]


def test_no_selector_ever_points_at_desc():
    nodes = REAL()
    r = find_checkout_total(nodes, KNOWN)
    desc_idx = {n.idx for n in nodes if n.rid == ID("desc")}
    for f in [r["primary"], *r["cross_checks"]]:
        assert f["node"]["rid"] != ID("desc")
        for s in f["selectors"]:
            assert not {n.idx for n in resolve(s, nodes)} & desc_idx
    assert ID("desc") in r["forbidden_rids"]


def test_missing_total_price_does_not_fall_back_to_desc():
    r = find_checkout_total(checkout(HEADER, *ITEM, *SUBTOTAL, *SHIPPING, TOTAL[0], ORDER_BTN), KNOWN)
    assert r["status"] == "NOT_FOUND" and r["primary"] is None
    assert "total_price" in r["reason"]


def test_desc_configured_as_value_is_rejected():
    bad = json.loads(json.dumps(KNOWN))
    bad["checkout_total"]["value_rid"] = ID("desc")
    assert find_checkout_total(REAL(), bad)["status"] == "NOT_FOUND"


def test_label_swapped_to_subtotal_text_is_rejected():
    swapped = [node(text="ยอดรวมค่าสินค้า", rid=ID("total_title"), b=(40, 2200, 500, 2260)), TOTAL[1]]
    r = find_checkout_total(checkout(*ITEM, *swapped), KNOWN)
    assert r["status"] == "NOT_FOUND"
    assert "total_title" in r["reason"]


def test_total_price_with_two_prices_is_rejected():
    two = [TOTAL[0], node(text="฿35,900 ฿49", rid=ID("total_price"), b=(600, 2205, 880, 2255))]
    assert find_checkout_total(checkout(*two), KNOWN)["status"] == "NOT_FOUND"


def test_total_price_without_currency_is_rejected():
    nocur = [TOTAL[0], node(text="49", rid=ID("total_price"), b=(600, 2205, 880, 2255))]
    assert find_checkout_total(checkout(*nocur), KNOWN)["status"] == "NOT_FOUND"


def test_duplicate_total_price_is_rejected():
    dup = node(text="฿49", rid=ID("total_price"), b=(600, 1205, 880, 1255))
    assert find_checkout_total(checkout(*TOTAL, dup), KNOWN)["status"] == "NOT_FOUND"


def test_conflicting_heuristic_label_blocks():
    bar = [node(text="ยอดชำระทั้งหมด", b=(40, 2300, 400, 2350)), node(text="฿9", b=(600, 2300, 880, 2350))]
    r = find_checkout_total(checkout(*SUBTOTAL, *TOTAL, *bar), KNOWN)
    assert r["status"] == "NOT_FOUND" and "ไม่ตรงกัน" in r["reason"]


def test_heuristic_alone_skips_subtotal_label():
    r = find_checkout_total(checkout(*SUBTOTAL, *SHIPPING, *TOTAL), known=None)
    assert r["status"] == "FOUND" and r["primary"]["value"] == 49.0


def test_heuristic_alone_respects_forbidden_rid():
    # a subtotal-ish node carrying the forbidden rid must never be the value, even with a "total" label
    trap = [node(text="ยอดชำระ", b=(40, 900, 300, 950)), node(text="฿9", rid=ID("desc"), b=(600, 900, 880, 950))]
    r = find_checkout_total(checkout(*trap), {"forbidden_total": KNOWN["forbidden_total"]})
    assert r["status"] == "NOT_FOUND"


# ------------------------------------------------ place order

def test_place_order_found_by_rid_and_text():
    r = find_place_order(REAL(), KNOWN)
    assert r["status"] == "FOUND"
    assert {s["by"] for s in r["selectors"]} == {"resourceId", "text_startswith"}
    assert r["target"]["rid"] == ID("wu8")
    assert [e["text"] for e in r["excluded"]] == ["สรุปคำสั่งซื้อ"]


def test_summary_heading_is_not_a_button():
    labels = [n.label for n, _ in buy_buttons(REAL())]
    assert "สรุปคำสั่งซื้อ" not in labels
    assert "สั่งซื้อ" in labels
    sel = {"by": "text_startswith", "value": "สั่งซื้อ", "not": ["สรุปคำสั่งซื้อ"]}
    assert [n.text for n in resolve(sel, REAL())] == ["สั่งซื้อ"]


def test_place_order_text_only_when_rid_changed():
    btn = node(click=True, rid=ID("xz1"), b=(900, 2180, 1060, 2280), kids=node(text="สั่งซื้อ", b=(920, 2200, 1040, 2260)))
    r = find_place_order(checkout(HEADER, *TOTAL, btn), KNOWN)
    assert r["status"] == "FOUND"
    assert [s["by"] for s in r["selectors"]] == ["text_startswith"]


def test_place_order_rid_and_text_disagree():
    other = node(click=True, rid=ID("wu8"), b=(40, 600, 300, 680), kids=node(text="ใช้โค้ด", b=(50, 610, 290, 670)))
    btn = node(click=True, b=(900, 2180, 1060, 2280), kids=node(text="สั่งซื้อ", b=(920, 2200, 1040, 2260)))
    r = find_place_order(checkout(other, btn), KNOWN)
    assert r["status"] == "NOT_FOUND" and r["selectors"] == []


def test_place_order_ambiguous_text_without_rid():
    a = node(click=True, b=(0, 100, 200, 150), kids=node(text="สั่งซื้ออีกครั้ง", b=(0, 100, 200, 150)))
    b = node(click=True, b=(0, 200, 200, 250), kids=node(text="สั่งซื้อ", b=(0, 200, 200, 250)))
    r = find_place_order(checkout(a, b), {"place_order": {"rid": None, "text_startswith": "สั่งซื้อ"}})
    assert r["status"] == "NOT_FOUND"


# ------------------------------------------------ card zone

CHAT_RIDS = [ID("text"), ID("fbx"), ID("pwo")]
CHAT = node(rid=ID("pwo"), cls="androidx.recyclerview.widget.RecyclerView", b=(0, 1700, 900, 2400), kids=(
    node(rid=ID("fbx"), cls="android.widget.LinearLayout", click=True, b=(0, 2230, 900, 2300),
         kids=node(text="ไอแพดยังมีไหมคะ", rid=ID("text"), b=(20, 2235, 880, 2295)))))
CARD_EMPTY = [
    node(cls="android.widget.FrameLayout", b=(0, 0, 1260, 2800)),                     # full-screen container
    node(cls="android.widget.FrameLayout", click=True, b=(28, 2225, 1232, 2505),
         kids=node(cls="android.widget.ImageView", b=(46, 2245, 280, 2490))),
    node(cls="android.view.View", b=(0, 2100, 1260, 2300)),                             # partly overlaps
    node(text="สวัสดีค่ะ", b=(40, 1500, 600, 1550)),                                    # outside zone
    CHAT,
]


def test_card_zone_lists_textless_nodes_and_plans_hybrid():
    z = card_zone_report(parse_xml(dump(*CARD_EMPTY)), 2220, 2510, 2800, CHAT_RIDS)
    assert z["labeled"] == 0 and z["with_rid"] == 0 and z["clickable"] == 1
    assert z["plan"] == "hybrid"
    assert len(z["nodes"]) == 3                               # card, image, partial view — no chat, no outside line
    assert any(not r["inside"] for r in z["nodes"])
    assert len(z["containers"]) == 2                          # root + full-screen frame


def test_chat_comment_is_never_card_text():
    nodes = parse_xml(dump(*CARD_EMPTY))
    z = card_zone_report(nodes, 2220, 2510, 2800, CHAT_RIDS)
    assert z["labeled"] == 0
    assert {r["rid"] for r in z["chat"]} == set(CHAT_RIDS)    # pwo list, fbx row, text node — all filtered
    assert "ไอแพดยังมีไหมคะ" not in [r["text"] for r in z["nodes"]]
    # without the filter the chat text would wrongly look like card text containing a keyword
    assert card_zone_report(nodes, 2220, 2510, 2800)["labeled"] == 1


def test_chat_filter_covers_descendants_without_rid():
    chat = node(rid=ID("fbx"), b=(0, 2230, 900, 2300), kids=node(text="iPad ฿9 ด่วน", b=(20, 2235, 880, 2295)))
    z = card_zone_report(parse_xml(dump(chat)), 2220, 2510, 2800, CHAT_RIDS)
    assert z["labeled"] == 0 and len(z["chat"]) == 2


def test_card_zone_nothing_at_all():
    z = card_zone_report(parse_xml(dump(node(text="chat", b=(0, 100, 10, 110)))), 2220, 2510, 2800, CHAT_RIDS)
    assert z["nodes"] == [] and z["plan"] == "hybrid"


def test_card_zone_with_text_is_plan_b():
    z = card_zone_report(parse_xml(dump(node(text="iPad ฿9", click=True, b=(28, 2225, 1232, 2505)))), 2220, 2510, 2800)
    assert z["plan"] == "B"


# ------------------------------------------------ end to end with known

def test_end_to_end_with_known(tmp_path):
    cap = tmp_path / "20261213-203243"
    cap.mkdir()
    (cap / "02_card.xml").write_text(dump(*CARD_EMPTY), encoding="utf-8")
    (cap / "02_card.json").write_text(json.dumps({"package": PKG, "activity": ".LiveActivity",
                                                  "display": {"width": 1260, "height": 2800}}), encoding="utf-8")
    (cap / "04_order.xml").write_text(dump(HEADER, *ITEM, *SUBTOTAL, *SHIPPING, *TOTAL, ORDER_BTN), encoding="utf-8")
    (cap / "04_order.json").write_text(json.dumps({"package": PKG, "activity":
                                                   "com.bytedance.android.shop.OrderSubmitActivity"}), encoding="utf-8")
    res = analyze(cap, [], known=KNOWN)
    assert res["checkout_step"] == "04_order"                 # found via activity, not by name
    assert res["checkout_activity"]["ok"] is True
    md = render_md(res, tmp_path / "flow.md")
    assert "กดการ์ดก่อน" in md and "check_detail()" in md and "total_price" in md and "**FOUND**" in md
    assert "node แชทที่ถูกกรองออก (3)" in md and "คำถามที่ต้องตัดสินใจ" not in md
    sel = selectors_json(res)
    assert sel["checkout_total"]["selectors"] == [{"by": "resourceId", "value": ID("total_price")}]
    assert sel["checkout_total"]["value"] == 49.0
    assert sel["checkout_activity"] == {"contains": "OrderSubmitActivity", "verified": True}
    assert sel["place_order"]["target"]["rid"] == ID("wu8")
    assert sel["card_zone"]["plan"] == "hybrid"
    assert sel["card_zone"]["y"] == [2220, 2510] and sel["card_zone"]["chat_excluded"] == 3
    assert sel["card_tap_policy"]["on_reject"] == "back_to_live"
    assert "สรุปคำสั่งซื้อ" not in [b["label"] for b in sel["buy_buttons"]["04_order"]]


def test_wrong_activity_is_flagged(tmp_path):
    cap = tmp_path / "c"
    cap.mkdir()
    (cap / "04_checkout.xml").write_text(dump(*TOTAL), encoding="utf-8")
    (cap / "04_checkout.json").write_text(json.dumps({"activity": ".ProductDetailActivity"}), encoding="utf-8")
    res = analyze(cap, [], known=KNOWN)
    assert res["checkout_activity"]["ok"] is False
    assert "✗" in render_md(res, tmp_path / "flow.md")
