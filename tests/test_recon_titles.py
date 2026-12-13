"""Real title structure from recon 20261213-203243 (TikTok TH):
- checkout: product title = id/taj; shop name id/wnz ("KarlynOfficial") may contain the same word -> never use wnz
- detail: title TextView has no rid, lives inside id/ga3 ([0,722][1260,2674]) at about [48,2312][1125,2377],
  starts with "【Karlyn】" and is truncated with "…" -> keyword in >=1 TextView inside ga3 = pass
"""
import json

from recon.analyze import analyze, find_title, find_title_in_container, load_known, parse_xml, selectors_json
from tests.test_recon_analyze import PKG, dump, node

KNOWN = load_known()
ID = lambda s: f"{PKG}:id/{s}"  # noqa: E731
TITLE = "� 【Karlyn】 เคสไอแพด Karlyn สำหรับ iPad Air 5 กันกระแทก…"


def ga3(*kids):
    return node(rid=ID("ga3"), cls="android.widget.FrameLayout", b=(0, 722, 1260, 2674), kids="".join(kids))


def detail(title=TITLE, outside="", shop="KarlynOfficial"):
    return parse_xml(dump(
        node(text=outside, b=(40, 300, 900, 360)) if outside else "",
        ga3(node(text="฿", b=(40, 2200, 70, 2260)), node(text="318", b=(70, 2200, 160, 2260)),
            node(text=title, b=(48, 2312, 1125, 2377)),
            node(text=shop, rid=ID("wnz"), b=(48, 2400, 600, 2450)))))


def checkout(title="เคส iPad Air 5", shop="KarlynOfficial", with_taj=True):
    return parse_xml(dump(
        node(text=shop, rid=ID("wnz"), b=(40, 220, 600, 270)),
        node(text=title, rid=ID("taj"), b=(200, 300, 900, 360)) if with_taj else ""))


# ---------------------------------------------------------------- known_selectors.json

def test_known_has_title_rules():
    assert KNOWN["checkout_title"]["rid"] == ID("taj")
    assert ID("wnz") in KNOWN["checkout_title"]["forbidden_rids"]
    assert KNOWN["detail"]["title_container"] == ID("ga3")
    assert ID("wnz") in KNOWN["detail"]["exclude_rids"]


# ---------------------------------------------------------------- checkout title: taj, never wnz

def test_checkout_title_is_taj():
    r = find_title(checkout(), ["Karlyn"], known_rid=ID("taj"), forbidden_rids=[ID("wnz")])
    assert r["status"] == "FOUND" and r["selector"] == {"by": "resourceId", "value": ID("taj")}


def test_checkout_title_no_fallback_to_shop_name():
    # taj missing: shop name "KarlynOfficial" matches the keyword but must not be picked
    r = find_title(checkout(with_taj=False), ["Karlyn"], known_rid=ID("taj"), forbidden_rids=[ID("wnz")])
    assert r["status"] == "NOT_FOUND"
    r = find_title(checkout(with_taj=False), ["Karlyn"], forbidden_rids=[ID("wnz")])   # heuristic path too
    assert r["status"] == "NOT_FOUND"


def test_checkout_title_forbidden_known_rid_refused():
    r = find_title(checkout(), ["Karlyn"], known_rid=ID("wnz"), forbidden_rids=[ID("wnz")])
    assert r["status"] == "NOT_FOUND" and "forbidden" in r["reason"]


# ---------------------------------------------------------------- detail title: keyword inside ga3

def test_detail_title_keyword_in_ga3_truncated():
    r = find_title_in_container(detail(), ["iPad"], KNOWN["detail"])
    assert r["status"] == "FOUND" and r["text"] == TITLE
    assert r["selector"]["by"] == "keyword_in_container" and r["selector"]["container"] == ID("ga3")


def test_detail_title_keyword_only_outside_ga3():
    r = find_title_in_container(detail(title="เคสแท็บเล็ต กันกระแทก…", outside="รีวิว iPad"), ["iPad"], KNOWN["detail"])
    assert r["status"] == "NOT_FOUND"


def test_detail_title_shop_name_inside_ga3_excluded():
    # only wnz (shop name) carries the keyword -> not a title
    r = find_title_in_container(detail(title="เคสแท็บเล็ต กันกระแทก…"), ["Karlyn"], KNOWN["detail"])
    assert r["status"] == "NOT_FOUND"


def test_detail_title_needs_keyword_and_single_container():
    assert find_title_in_container(detail(), [], KNOWN["detail"])["status"] == "NOT_FOUND"
    two = parse_xml(dump(ga3(node(text=TITLE, b=(48, 2312, 1125, 2377))), ga3()))
    assert find_title_in_container(two, ["iPad"], KNOWN["detail"])["status"] == "NOT_FOUND"
    none = parse_xml(dump(node(text=TITLE, b=(48, 2312, 1125, 2377))))
    assert find_title_in_container(none, ["iPad"], KNOWN["detail"])["status"] == "NOT_FOUND"


def test_analyze_end_to_end_titles(tmp_path):
    cap = tmp_path / "run"
    cap.mkdir()
    (cap / "03_detail.xml").write_text(dump(
        ga3(node(text=TITLE, b=(48, 2312, 1125, 2377)), node(text="KarlynOfficial", rid=ID("wnz"), b=(48, 2400, 600, 2450))),
        node(click=True, rid=ID("buy"), b=(640, 2680, 1240, 2790), kids=node(text="ซื้อเลย", b=(800, 2700, 1000, 2760)))),
        encoding="utf-8")
    (cap / "03_detail.json").write_text(json.dumps({"activity": "x.ProductDetailActivity"}), encoding="utf-8")
    (cap / "04_checkout.xml").write_text(dump(
        node(text="KarlynOfficial", rid=ID("wnz"), b=(40, 220, 600, 270)),
        node(text="เคส Karlyn iPad Air 5", rid=ID("taj"), b=(200, 300, 900, 360))), encoding="utf-8")
    sel = selectors_json(analyze(cap, ["Karlyn"], known=KNOWN))
    assert sel["detail_title"]["by"] == "keyword_in_container" and sel["detail_title"]["container"] == ID("ga3")
    assert sel["checkout_title"] == {"by": "resourceId", "value": ID("taj")}
    assert ID("wnz") in sel["title_forbidden_rids"]
