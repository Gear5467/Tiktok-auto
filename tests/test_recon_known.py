"""Task 2.5: hand-confirmed selectors from the real dump (recon/known_selectors.json).
Fixtures are synthetic but use the real resource-ids / texts reported from 20261213-203243."""
import json

import pytest

from recon.analyze import (analyze, buy_buttons, card_zone_report, compare_card_presence, find_checkout_total, find_place_order,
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
    assert KNOWN["card_zone"]["y"] == [2220, 2500]
    assert KNOWN["card_zone"]["toolbar_y_min"] == 2506
    assert KNOWN["card_zone"]["detector"] == {**KNOWN["card_zone"]["detector"], "rid": ID("j8y"), "tap": False}
    assert (KNOWN["card_zone"]["tap_point"]["x"], KNOWN["card_zone"]["tap_point"]["y"]) == (180, 2360)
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


def test_card_zone_lists_textless_nodes():
    z = card_zone_report(parse_xml(dump(*CARD_EMPTY)), 2220, 2510, 2800, CHAT_RIDS)
    assert z["labeled"] == 0 and z["with_rid"] == 0 and z["clickable"] == 1
    assert z["plan"] == "tap_then_verify"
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
    assert z["nodes"] == [] and z["plan"] == "tap_then_verify"


def test_card_zone_with_text_is_plan_b():
    z = card_zone_report(parse_xml(dump(node(text="iPad ฿9", click=True, b=(28, 2225, 1232, 2505)))), 2220, 2510, 2800)
    assert z["plan"] == "B_text"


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
    assert sel["card_zone"]["plan"] == "tap_then_verify"
    assert sel["card_zone"]["y"] == [2220, 2500] and sel["card_zone"]["chat_excluded"] == 3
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


# ------------------------------------------------ card presence: 02_card vs 02b_no_card

Z = (2220, 2510, 2800)
LIVE_BG = node(cls="android.widget.FrameLayout", b=(0, 0, 1260, 2800))             # full-screen video
CARD = node(rid=ID("ecy"), cls="android.widget.FrameLayout", click=True, b=(28, 2225, 1232, 2505),
            kids=node(cls="android.widget.ImageView", b=(46, 2245, 280, 2490)) +
            node(rid=ID("close_x"), cls="android.widget.ImageView", click=True, b=(1170, 2230, 1226, 2286)))


def presence(card_parts, nocard_parts):
    return compare_card_presence(parse_xml(dump(*card_parts)), parse_xml(dump(*nocard_parts)), *Z, CHAT_RIDS)


def test_card_rid_gone_when_no_card():
    r = presence([LIVE_BG, CARD, CHAT], [LIVE_BG, CHAT])
    assert r["status"] == "FOUND"
    c = r["chosen"]
    assert c["rid"] == ID("ecy") and c["state"] == "gone"          # largest clickable wins over the X button
    assert c["selector"]["by"] == "resourceId_in_zone" and c["selector"]["zone"] == [2220, 2510]
    assert r["alternatives"] == []


def test_card_rid_present_but_collapsed_counts_as_hidden():
    collapsed = node(rid=ID("ecy"), cls="android.widget.FrameLayout", click=True, b=(28, 2800, 1232, 2800))
    r = presence([LIVE_BG, CARD], [LIVE_BG, collapsed])
    assert r["status"] == "FOUND" and r["chosen"]["state"] == "hidden"


def test_card_rid_moved_out_of_zone_counts_as_hidden():
    moved = node(rid=ID("ecy"), click=True, b=(28, 900, 1232, 1180))
    assert presence([CARD], [moved])["chosen"]["state"] == "hidden"


def test_card_rid_invisible_counts_as_hidden():
    inv = node(rid=ID("ecy"), click=True, b=(28, 2225, 1232, 2505), extra='visible-to-user="false"')
    assert presence([CARD], [inv])["chosen"]["state"] == "hidden"


def test_card_rid_still_there_is_not_found_with_alternatives():
    empty_slot = node(rid=ID("ecy"), cls="android.widget.FrameLayout", click=True, b=(28, 2225, 1232, 2505))
    r = presence([LIVE_BG, CARD], [LIVE_BG, empty_slot])
    assert r["status"] == "NOT_FOUND" and r["chosen"] is None
    ecy = next(c for c in r["candidates"] if c["rid"] == ID("ecy"))
    assert ecy["state"] == "still_visible" and not ecy["usable"]
    alts = "\n".join(r["alternatives"])
    assert "จำนวนลูก" in alts                       # 3 children with card vs 0 without
    assert "วิธี C" in alts                          # image fallback is always offered


def test_inner_rid_that_disappears_is_suggested():
    slot = lambda kids="": node(rid=ID("ecy"), click=True, b=(28, 2225, 1232, 2505), kids=kids)  # noqa: E731
    with_card = slot(node(rid=ID("card_img"), cls="android.widget.ImageView", b=(46, 2245, 280, 2490)))
    r = presence([with_card], [slot()])
    assert r["status"] == "NOT_FOUND"
    assert ID("card_img") in r["only_with_card_rids"]
    assert any("card_img" in a for a in r["alternatives"])


def test_chat_in_zone_never_becomes_card_detector():
    # only chat is clickable in the zone with a card: must not be picked
    r = presence([LIVE_BG, CHAT], [LIVE_BG])
    assert r["status"] == "NOT_FOUND"
    assert all(c["rid"] not in CHAT_RIDS for c in r["candidates"])


def test_card_rid_not_unique_is_not_usable():
    dup = node(rid=ID("ecy"), click=True, b=(28, 2230, 1232, 2500))     # second card-sized node, same rid
    r = presence([CARD, dup], [])
    assert r["status"] == "NOT_FOUND"


def test_small_same_rid_node_does_not_break_uniqueness():
    # min_area in the selector filters it out for the bot too, so the card stays unique
    small = node(rid=ID("ecy"), click=True, b=(28, 2300, 600, 2500))
    r = presence([CARD, small], [])
    assert r["status"] == "FOUND"
    assert len(resolve(r["chosen"]["selector"], parse_xml(dump(CARD, small)))) == 1


def test_resolve_resourceId_in_zone_matches_bot_semantics():
    sel = {"by": "resourceId_in_zone", "value": ID("ecy"), "zone": [2220, 2510], "min_area": 1, "exclude_rids": CHAT_RIDS}
    assert len(resolve(sel, parse_xml(dump(LIVE_BG, CARD)))) == 1
    assert resolve(sel, parse_xml(dump(LIVE_BG))) == []


def test_end_to_end_card_presence(tmp_path):
    cap = tmp_path / "run"
    cap.mkdir()
    meta = json.dumps({"package": PKG, "activity": ".LiveActivity", "display": {"width": 1260, "height": 2800}})
    (cap / "02_card.xml").write_text(dump(LIVE_BG, CARD, CHAT), encoding="utf-8")
    (cap / "02_card.json").write_text(meta, encoding="utf-8")
    (cap / "02b_no_card.xml").write_text(dump(LIVE_BG, CHAT), encoding="utf-8")
    (cap / "02b_no_card.json").write_text(meta, encoding="utf-8")
    res = analyze(cap, [], known=KNOWN)
    md = render_md(res, tmp_path / "flow.md")
    assert "ตรวจว่าการ์ดโผล่" in md
    sel = selectors_json(res)
    # known detector j8y is missing from this fixture -> NOT_FOUND, never falls back to the auto pick (ecy)
    assert res["card_presence"]["status"] == "FOUND"
    assert sel["card_presence"]["status"] == "NOT_FOUND" and sel["card_presence"]["selector"] is None


def test_missing_no_card_step_is_no_data(tmp_path):
    cap = tmp_path / "run"
    cap.mkdir()
    (cap / "02_card.xml").write_text(dump(LIVE_BG, CARD), encoding="utf-8")
    res = analyze(cap, [], known=KNOWN)
    assert res["card_presence"]["status"] == "NO_DATA" and "02b_no_card" in res["card_presence"]["reason"]
    assert selectors_json(res)["card_presence"]["selector"] is None


def test_close_button_is_never_the_card_detector():
    # X disappears together with the card, but tapping it would CLOSE the card
    r = presence([LIVE_BG, CARD], [LIVE_BG, node(rid=ID("ecy"), click=True, b=(28, 2225, 1232, 2505))])
    assert r["status"] == "NOT_FOUND"
    x = next(c for c in r["candidates"] if c["rid"] == ID("close_x"))
    assert x["state"] == "gone" and x["too_small"] and not x["usable"]
    assert any("close_x" in a and "ห้ามกด" in a for a in r["alternatives"])


def test_detector_min_area_rejects_small_node_with_same_rid():
    r = presence([LIVE_BG, CARD], [LIVE_BG])
    sel = r["chosen"]["selector"]
    tiny = node(rid=ID("ecy"), click=True, b=(28, 2225, 128, 2325))
    assert resolve(sel, parse_xml(dump(tiny))) == []


# ------------------------------------------------ known detector j8y + coordinate tap

J8Y = node(rid=ID("j8y"), cls="android.widget.FrameLayout", b=(20, 2230, 1240, 2495))
TOOLBAR = node(rid=ID("ttlive_toolbar_default"), cls="android.widget.LinearLayout", b=(0, 2506, 1260, 2674), kids=(
    node(rid=ID("is7"), cls="android.widget.ImageView", click=True, b=(20, 2520, 400, 2660)) +
    node(rid=ID("cs8"), cls="android.widget.ImageView", click=True, b=(420, 2520, 800, 2660))))
META = json.dumps({"package": PKG, "activity": ".LiveActivity", "display": {"width": 1260, "height": 2800}})


def run_detector(tmp_path, card_parts, nocard_parts, known=KNOWN, meta=META):
    cap = tmp_path / "run"
    cap.mkdir(exist_ok=True)
    for name, parts in (("02_card", card_parts), ("02b_no_card", nocard_parts)):
        (cap / f"{name}.xml").write_text(dump(*parts), encoding="utf-8")
        (cap / f"{name}.json").write_text(meta, encoding="utf-8")
    res = analyze(cap, [], known=known)
    return res, selectors_json(res), render_md(res, tmp_path / "flow.md")


def test_j8y_detector_found_and_never_tapped(tmp_path):
    res, sel, md = run_detector(tmp_path, [LIVE_BG, J8Y, CHAT, TOOLBAR], [LIVE_BG, CHAT, TOOLBAR])
    cd = res["card_detector"]
    assert cd["status"] == "FOUND", cd["reason"]
    assert cd["detector_in_card"][0]["bounds"] == "[20,2230][1240,2495]" and cd["detector_in_no_card"] == []
    cp = sel["card_presence"]
    assert cp["source"] == "known" and cp["selector"]["value"] == ID("j8y")
    assert cp["detector_tap"] is False
    assert cp["tap_point"] == {"x": 180, "y": 2360, "screen": [1260, 2800]}
    assert cp["no_tap_rects"] == [[900, 2220, 1260, 2330]]
    assert "ห้ามกดที่ node นี้" in md and "(180, 2360)" in md


def test_toolbar_is_always_excluded(tmp_path):
    res, sel, _ = run_detector(tmp_path, [LIVE_BG, J8Y, TOOLBAR], [LIVE_BG, TOOLBAR])
    toolbar_rids = {ID("is7"), ID("cs8"), ID("ttlive_toolbar_default")}
    assert not toolbar_rids & {c["rid"] for c in res["card_presence"]["candidates"]}
    assert not toolbar_rids & {r["rid"] for r in res["card_zone"]["nodes"]}
    # even with a zone overridden to overlap the toolbar
    z = card_zone_report(parse_xml(dump(TOOLBAR)), 2220, 2700, 2800, CHAT_RIDS, toolbar_y_min=2506)
    assert z["nodes"] == [] and z["toolbar_excluded"] == 3


def test_j8y_in_toolbar_is_rejected(tmp_path):
    low = node(rid=ID("j8y"), b=(20, 2510, 1240, 2600))
    res, sel, _ = run_detector(tmp_path, [low], [])
    assert res["card_detector"]["status"] == "NOT_FOUND"
    assert sel["card_presence"]["selector"] is None


def test_j8y_still_present_without_card_is_rejected(tmp_path):
    res, sel, _ = run_detector(tmp_path, [J8Y], [J8Y])
    assert res["card_detector"]["status"] == "NOT_FOUND" and "ยังอยู่" in res["card_detector"]["reason"]


def test_j8y_hidden_without_card_is_ok(tmp_path):
    hidden = node(rid=ID("j8y"), b=(20, 2230, 1240, 2495), extra='visible-to-user="false"')
    res, _, _ = run_detector(tmp_path, [J8Y], [hidden])
    assert res["card_detector"]["status"] == "FOUND"


def test_j8y_missing_with_card_is_rejected(tmp_path):
    res, _, _ = run_detector(tmp_path, [LIVE_BG], [LIVE_BG])
    assert res["card_detector"]["status"] == "NOT_FOUND"


def test_tap_point_in_close_button_is_rejected(tmp_path):
    bad = json.loads(json.dumps(KNOWN))
    bad["card_zone"]["tap_point"] = {"x": 1200, "y": 2260}
    res, sel, _ = run_detector(tmp_path, [J8Y], [], known=bad)
    assert res["card_detector"]["status"] == "NOT_FOUND" and "no_tap_zone" in res["card_detector"]["reason"]
    assert sel["card_presence"]["tap_point"] is None


def test_tap_point_rejected_on_other_resolution(tmp_path):
    meta = json.dumps({"package": PKG, "display": {"width": 1080, "height": 2400}})
    res, _, _ = run_detector(tmp_path, [J8Y], [], meta=meta)
    assert res["card_detector"]["status"] == "NOT_FOUND" and "screen_mismatch" in res["card_detector"]["reason"]


def test_chat_under_tap_point_is_warned(tmp_path):
    chat = node(rid=ID("pwo"), b=(0, 2300, 900, 2450), kids=node(rid=ID("text"), text="hi", b=(20, 2340, 880, 2400)))
    res, _, md = run_detector(tmp_path, [J8Y, chat], [chat])
    assert res["card_detector"]["tap"]["chat_under_point"] == 2
    assert "กดโดนคอมเมนต์" in md


def test_plan_text_has_no_detail_price_check(tmp_path):
    _, _, md = run_detector(tmp_path, [LIVE_BG, J8Y], [LIVE_BG])
    plan = md[md.index("แผนที่เลือกแล้ว"):md.index("## ", md.index("แผนที่เลือกแล้ว"))]
    detail = plan[plan.index("หน้ารายละเอียด"):plan.index("**checkout**")]
    assert "ไม่เช็กราคา" in detail and "max_price" not in detail
    assert "total_price" in plan[plan.index("**checkout**"):]
