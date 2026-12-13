"""03_detail / 03b_variant analysis. Synthetic dumps; rids are made up (real ones come from recon)."""
import json

from recon.analyze import analyze, find_button, find_title, find_variant, load_known, parse_xml, render_md, selectors_json
from tests.test_recon_analyze import PKG, dump, node

KNOWN = load_known()
ID = lambda s: f"{PKG}:id/{s}"  # noqa: E731

DETAIL = [
    node(text="Apple iPad 10.9 Wi-Fi 64GB", rid=ID("title"), b=(40, 900, 1220, 1000)),
    node(text="฿", b=(40, 800, 70, 860)), node(text="318", b=(70, 800, 160, 860)), node(text=".36", b=(160, 800, 220, 860)),
    node(text="฿699.00", b=(240, 810, 420, 860)),
    node(text="iPad case แนะนำ", b=(40, 1800, 600, 1850)),                          # recommendation, no rid
    node(click=True, rid=ID("buy"), b=(640, 2650, 1240, 2780), kids=node(text="ซื้อเลย", b=(800, 2690, 1000, 2740))),
]


def sheet(*chips, confirm="ยืนยัน", confirm_rid="sheet_confirm"):
    body = "".join(chips)
    return node(rid=ID("sheet"), cls="android.widget.FrameLayout", b=(0, 1500, 1260, 2800), kids=(
        node(text="สี", b=(40, 1700, 200, 1750)) + body +
        node(text="฿318.36", b=(40, 1550, 400, 1620)) +
        node(text="+", click=True, rid=ID("plus"), b=(1100, 2400, 1180, 2480)) +
        node(click=True, rid=ID(confirm_rid), b=(40, 2650, 1220, 2780), kids=node(text=confirm, b=(500, 2690, 760, 2740)))))


def place(chips_spec):
    """chips_spec: list of (label, enabled, selected); laid out on one row y=1780-1860."""
    out = []
    for i, (label, en, sel) in enumerate(chips_spec):
        x = 40 + i * 220
        extra = f'enabled="{str(en).lower()}" selected="{str(sel).lower()}"'
        out.append(node(click=True, rid=ID("chip"), b=(x, 1780, x + 200, 1860), extra=extra,
                        kids=node(text=label, b=(x + 10, 1790, x + 190, 1850))))
    return out


def variant_dump(chips_spec, **kw):
    return parse_xml(dump(*DETAIL, sheet(*place(chips_spec), **kw)))


D = parse_xml(dump(*DETAIL))


def test_first_selectable_option_and_confirm():
    v = find_variant(D, variant_dump([("Blue", True, False), ("Silver", True, False)]))
    assert v["status"] == "FOUND", v["reason"]
    g = v["groups"][0]
    assert g["option"] == {"by": "resourceId", "value": ID("chip")}
    assert g["first_selectable"] == "Blue" and g["already_selected"] is None
    assert {"by": "resourceId", "value": ID("sheet_confirm")} in v["confirm"]["selectors"]
    assert v["marker"] == {"by": "resourceId", "value": ID("chip")}


def test_disabled_and_out_of_stock_are_skipped():
    v = find_variant(D, variant_dump([("Blue", False, False), ("Gold (หมด)", True, False), ("Silver", True, False)]))
    assert v["groups"][0]["first_selectable"] == "Silver"


def test_already_selected_reported():
    v = find_variant(D, variant_dump([("Blue", True, True), ("Silver", True, False)]))
    assert v["groups"][0]["already_selected"] == "Blue"


def test_quantity_price_and_header_are_not_options():
    v = find_variant(D, variant_dump([("Blue", True, False)]))
    labels = [c["label"] for g in v["groups"] for c in g["options"]]
    assert labels == ["Blue"]


def test_confirm_labelled_like_detail_buy_button_uses_rid():
    # sheet confirm also says ซื้อเลย while the detail page's ซื้อเลย is still in the dump
    v = find_variant(D, variant_dump([("Blue", True, False)], confirm="ซื้อเลย"))
    assert v["status"] == "FOUND"
    assert v["confirm"]["selectors"] == [{"by": "resourceId", "value": ID("sheet_confirm")}]


def test_all_options_unavailable_is_not_found():
    v = find_variant(D, variant_dump([("Blue", False, False), ("Gold หมด", True, False)]))
    assert v["status"] == "NOT_FOUND" and "เลือกได้" in v["reason"]


def test_no_confirm_is_not_found():
    vd = parse_xml(dump(*DETAIL, node(rid=ID("sheet"), b=(0, 1500, 1260, 2800), kids="".join(place([("Blue", True, False)])))))
    assert find_variant(D, vd)["status"] == "NOT_FOUND"


def test_detail_title_and_buy_button():
    t = find_title(D, ["iPad"])
    assert t["status"] == "FOUND" and t["selector"] == {"by": "resourceId", "value": ID("title")}
    b = find_button(D, {"rid": None, "text_startswith": "ซื้อเลย"})
    assert b["status"] == "FOUND" and b["target"]["rid"] == ID("buy")


def test_detail_title_needs_keyword_and_unique_rid():
    assert find_title(D, [])["status"] == "NOT_FOUND"
    two = parse_xml(dump(*DETAIL, node(text="iPad 10.9 สเปก", rid=ID("spec"), b=(40, 1100, 900, 1150))))
    assert find_title(two, ["iPad"])["status"] == "NOT_FOUND"
    assert find_title(two, ["iPad"], known_rid=ID("title"))["status"] == "FOUND"


def test_end_to_end_detail_and_variant(tmp_path):
    cap = tmp_path / "run"
    cap.mkdir()
    (cap / "03_detail.xml").write_text(dump(*DETAIL), encoding="utf-8")
    (cap / "03_detail.json").write_text(json.dumps({"activity": "x.ProductDetailActivity"}), encoding="utf-8")
    (cap / "03b_variant.xml").write_text(dump(*DETAIL, sheet(*place([("Blue", True, False)]))), encoding="utf-8")
    # generic rid path (screen without ga3): drop the real-app container rule
    known = {k: v for k, v in KNOWN.items() if k != "detail"}
    res = analyze(cap, ["iPad"], known=known)
    sel = selectors_json(res)
    assert sel["detail_title"] == {"by": "resourceId", "value": ID("title")}
    assert sel["detail_activity"] == "x.ProductDetailActivity"
    assert sel["detail_buy"]["target"]["rid"] == ID("buy")
    assert sel["variant"]["groups"] == [{"option": {"by": "resourceId", "value": ID("chip")}}]
    md = render_md(res, tmp_path / "flow.md")
    assert "หน้าเลือกตัวเลือก" in md and "เลือก **Blue**" in md and "ไม่อ่าน" in md
