"""Phase 0 recon analysis: read captures and write recon/flow.md + recon/selectors.json.

    python -m recon.analyze recon/captures/<run>            # writes recon/flow.md + recon/selectors.json
    python -m recon.analyze <dir> --keyword "ชื่อสินค้า"      # also locate product title nodes
    python -m recon.analyze <dir> --card-zone 2220 2500     # override the pinned-card zone (real px, y)

Rules (CLAUDE.md): never guess.
- Hand-confirmed selectors live in recon/known_selectors.json. Each is re-validated
  against the dump; one that fails validation is reported NOT_FOUND (no fallback guess).
- The heuristic total finder only serves as a cross-check; if it disagrees with the
  known selector the result is NOT_FOUND.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from shared.price import has_currency, parse_price, parse_prices  # noqa: E402
from shared.safety import check_tap_point  # noqa: E402

KNOWN_PATH = ROOT / "known_selectors.json"

TIKTOK_PACKAGES = {"com.ss.android.ugc.trill", "com.zhiliaoapp.musically", "com.ss.android.ugc.aweme"}

# Matched with startswith (not "contains"): "สรุปคำสั่งซื้อ" is a heading, not a button.
BUY_WORDS = ["ซื้อเลย", "ซื้อ", "สั่งซื้อ", "ชำระเงิน", "เพิ่มลงรถเข็น", "เพิ่มไปยังรถเข็น",
             "buy now", "buy", "place order", "checkout", "add to cart", "pay"]
NOT_BUTTONS = ["สรุปคำสั่งซื้อ"]

# Priority order: the first ones are the most specific "amount to pay" labels.
TOTAL_LABELS = ["ยอดชำระทั้งหมด", "ยอดชำระเงินทั้งหมด", "ยอดรวมทั้งหมด", "รวมทั้งหมด", "ยอดชำระ",
                "ยอดรวม", "total payment", "total"]
# Look like totals but are NOT the amount to pay.
EXCLUDED_TOTAL_LABELS = ["ยอดรวมค่าสินค้า", "ยอดรวมค่าจัดส่ง", "subtotal"]

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s).casefold().strip()


def load_known(path: Path | None = KNOWN_PATH) -> dict[str, Any] | None:
    if path is None or not Path(path).exists():
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


@dataclass
class Node:
    idx: int
    text: str
    desc: str
    rid: str
    cls: str
    pkg: str
    clickable: bool
    bounds: tuple[int, int, int, int]
    parent: int | None
    depth: int
    enabled: bool = True
    long_clickable: bool = False
    focusable: bool = False
    visible: bool = True
    selected: bool = False
    checked: bool = False
    children: list[int] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.text or self.desc

    @property
    def label_attr(self) -> str:
        return "text" if self.text else ("description" if self.desc else "")

    @property
    def cy(self) -> float:
        return (self.bounds[1] + self.bounds[3]) / 2

    @property
    def h(self) -> int:
        return self.bounds[3] - self.bounds[1]

    @property
    def area(self) -> int:
        return max(0, self.bounds[2] - self.bounds[0]) * max(0, self.h)

    def bounds_str(self) -> str:
        l, t, r, b = self.bounds
        return f"[{l},{t}][{r},{b}]"


def parse_xml(xml: str) -> list[Node]:
    root = ET.fromstring(xml)
    nodes: list[Node] = []

    def walk(el: ET.Element, parent: int | None, depth: int) -> None:
        idx = None
        if el.tag == "node":
            m = _BOUNDS.search(el.get("bounds", ""))
            b = tuple(int(x) for x in m.groups()) if m else (0, 0, 0, 0)
            idx = len(nodes)
            nodes.append(Node(
                idx=idx,
                text=(el.get("text") or "").strip(),
                desc=(el.get("content-desc") or "").strip(),
                rid=el.get("resource-id") or "",
                cls=el.get("class") or "",
                pkg=el.get("package") or "",
                clickable=el.get("clickable") == "true",
                bounds=b,  # type: ignore[arg-type]
                parent=parent,
                depth=depth,
                enabled=el.get("enabled", "true") == "true",
                long_clickable=el.get("long-clickable") == "true",
                focusable=el.get("focusable") == "true",
                visible=el.get("visible-to-user", "true") == "true",
                selected=el.get("selected") == "true",
                checked=el.get("checked") == "true",
            ))
            if parent is not None:
                nodes[parent].children.append(idx)
        for ch in el:
            walk(ch, idx if idx is not None else parent, depth + (1 if idx is not None else 0))

    walk(root, None, 0)
    return nodes


def ancestors(nodes: list[Node], n: Node):
    p = n.parent
    while p is not None:
        yield nodes[p]
        p = nodes[p].parent


def clickable_target(nodes: list[Node], n: Node) -> Node | None:
    if n.clickable:
        return n
    return next((a for a in ancestors(nodes, n) if a.clickable), None)


def screen_height(nodes: list[Node], meta: dict[str, Any] | None = None) -> int:
    h = ((meta or {}).get("display") or {}).get("height")
    return int(h) if h else max((n.bounds[3] for n in nodes), default=0)


# ---------------------------------------------------------------- readability

def readability(nodes: list[Node], package: str | None) -> dict[str, Any]:
    pkgs = TIKTOK_PACKAGES | ({package} if package else set())
    app = [n for n in nodes if n.pkg in pkgs]
    labeled = [n for n in app if n.label]
    only_desc = [n for n in labeled if not n.text]
    with_rid = [n for n in app if n.rid]
    webviews = [n for n in app if "webview" in n.cls.lower()]
    if not app:
        verdict = "ไม่มี node ของ TikTok (dump ผิดหน้าจอ หรือหน้านี้ถูกซ่อนจาก uiautomator)"
        level = "none"
    elif not labeled:
        verdict = "อ่านไม่ได้ — node ว่างทั้งหมด (ไม่มี text/content-desc)"
        level = "none"
    elif len(labeled) < 5:
        verdict = "อ่านได้น้อยมาก — มี text แค่ไม่กี่ node"
        level = "poor"
    else:
        verdict = "อ่านได้"
        level = "ok"
    return {
        "level": level,
        "verdict": verdict,
        "nodes_total": len(nodes),
        "nodes_app": len(app),
        "labeled": len(labeled),
        "labeled_only_in_content_desc": len(only_desc),
        "with_resource_id": len(with_rid),
        "webviews": len(webviews),
    }


# ---------------------------------------------------------------- finders

def price_nodes(nodes: list[Node]) -> list[Node]:
    return [n for n in nodes if n.label and has_currency(n.label) and parse_prices(n.label)]


def is_buy_label(label: str) -> bool:
    f = _fold(label)
    if any(f.startswith(_fold(x)) for x in NOT_BUTTONS):
        return False
    return any(f.startswith(w) for w in BUY_WORDS)


def buy_buttons(nodes: list[Node]) -> list[tuple[Node, Node | None]]:
    return [(n, clickable_target(nodes, n)) for n in nodes
            if n.label and len(n.label) <= 30 and is_buy_label(n.label)]


def keyword_nodes(nodes: list[Node], keywords: list[str]) -> list[Node]:
    ks = [_fold(k) for k in keywords if k.strip()]
    return [n for n in nodes if n.label and any(k in _fold(n.label) for k in ks)]


def _excluded_label(label: str, extra: list[str] = ()) -> bool:
    f = _fold(label)
    return any(f.startswith(_fold(x)) for x in [*EXCLUDED_TOTAL_LABELS, *extra])


def _total_label_of(n: Node, excluded: list[str] = ()) -> str | None:
    if not n.label or _excluded_label(n.label, excluded):
        return None
    f = _fold(n.label)
    for lab in TOTAL_LABELS:
        if f.startswith(_fold(lab)):
            return lab
    return None


def _same_row(a: Node, b: Node) -> bool:
    tol = max(a.h, 1) * 0.5
    return a.bounds[1] - tol <= b.cy <= a.bounds[3] + tol


def _is_ancestor(nodes: list[Node], a: Node, b: Node) -> bool:
    return any(x.idx == a.idx for x in ancestors(nodes, b))


def _dedupe_nested(nodes: list[Node], cands: list[Node]) -> list[Node]:
    """Drop a container whose descendant carries the same label (same value, 2 nodes)."""
    keep = []
    for c in cands:
        if any(o is not c and _is_ancestor(nodes, c, o) and _fold(o.label) == _fold(c.label) for o in cands):
            continue
        keep.append(c)
    return keep


# ---------------------------------------------------------------- selectors

def resolve(selector: dict[str, Any], nodes: list[Node]) -> list[Node]:
    """Re-run a selector against a dump. Same semantics the bots (B: Python, A: JS) must implement."""
    by = selector["by"]
    if by == "resourceId":
        return [n for n in nodes if n.rid == selector["value"]]
    if by == "className":
        return [n for n in nodes if n.cls == selector["value"]]
    if by == "text_startswith":
        nots = selector.get("not", [])
        return [n for n in nodes if n.text.startswith(selector["value"])
                and not any(n.text.startswith(x) for x in nots)]
    if by == "label_inline":
        attr, prefix = selector["attr"], selector["startswith"]
        return [n for n in nodes if (n.text if attr == "text" else n.desc).startswith(prefix)]
    if by == "label_row":
        lab = selector["label"]
        labels = [n for n in nodes
                  if (n.text if lab["attr"] == "text" else n.desc).startswith(lab["startswith"])]
        if len(labels) != 1:
            return []
        L = labels[0]
        return _dedupe_nested(nodes, [p for p in price_nodes(nodes)
                                      if p is not L and _same_row(L, p) and p.bounds[0] >= L.bounds[0]])
    if by == "resourceId_in_zone":
        y0, y1 = selector["zone"]
        ex = set(selector.get("exclude_rids", []))
        tb = selector.get("toolbar_y_min")
        return [n for n in nodes if n.rid == selector["value"] and n.visible and n.area >= selector.get("min_area", 1)
                and n.bounds[3] > y0 and n.bounds[1] < y1 and not is_excluded(nodes, n, ex)
                and (tb is None or n.bounds[1] < tb)]
    raise ValueError(f"unknown selector {by!r}")


def _u2_expr(sel: dict[str, Any]) -> str:
    if sel["by"] == "resourceId":
        return f'd(resourceId="{sel["value"]}")'
    if sel["by"] == "text_startswith":
        return f'd(textStartsWith="{sel["value"]}")'
    if sel["by"] == "label_inline":
        k = "textStartsWith" if sel["attr"] == "text" else "descriptionStartsWith"
        return f'd({k}="{sel["startswith"]}")'
    lab = sel["label"]
    k = "textStartsWith" if lab["attr"] == "text" else "descriptionStartsWith"
    return f'd({k}="{lab["startswith"]}")  -> price node on same row, right of label'


def _node_info(n: Node) -> dict[str, Any]:
    return {"text": n.label, "attr": n.label_attr, "rid": n.rid, "class": n.cls, "bounds": n.bounds_str()}


def heuristic_totals(nodes: list[Node], forbidden_rids: set[str] = frozenset(),
                     excluded_labels: list[str] = ()) -> tuple[list[dict], list[dict], int]:
    """Label-based finder. Returns (found, evidence, n_labels)."""
    evidence: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    label_nodes = [(n, lab) for n in nodes
                   if n.rid not in forbidden_rids and (lab := _total_label_of(n, excluded_labels))]
    label_nodes.sort(key=lambda x: TOTAL_LABELS.index(x[1]))

    for L, lab in label_nodes:
        ev: dict[str, Any] = {"label_text": L.label, "label_attr": L.label_attr,
                              "label_rid": L.rid, "label_bounds": L.bounds_str()}
        if has_currency(L.label) and parse_prices(L.label):
            cands = [L]
        else:
            cands = _dedupe_nested(nodes, [p for p in price_nodes(nodes)
                                           if p is not L and _same_row(L, p) and p.bounds[0] >= L.bounds[0]])
        cands = [c for c in cands if c.rid not in forbidden_rids and not _excluded_label(c.label, excluded_labels)]
        val = parse_price(cands[0].label) if len(cands) == 1 else None
        ev["candidates"] = [{"text": c.label, "rid": c.rid, "bounds": c.bounds_str(),
                             "prices": parse_prices(c.label)} for c in cands]
        if not cands:
            ev["result"] = "no price node on the label's row"
        elif len(cands) > 1:
            ev["result"] = "ambiguous: several price nodes on the label's row (e.g. crossed-out + sale price)"
        elif val is None:
            ev["result"] = "ambiguous: the node holds several different prices"
        else:
            V = cands[0]
            sels = []
            if V.rid and sum(1 for n in nodes if n.rid == V.rid) == 1:
                sels.append({"by": "resourceId", "value": V.rid})
            prefix = lab_prefix(L)
            label_unique = sum(1 for n in nodes if n.label_attr == L.label_attr and n.label.startswith(prefix)) == 1
            if label_unique:
                if V is L:
                    sels.append({"by": "label_inline", "attr": L.label_attr, "startswith": prefix})
                else:
                    sels.append({"by": "label_row", "label": {"attr": L.label_attr, "startswith": prefix}})
            sels = [s for s in sels if [n.idx for n in resolve(s, nodes)] == [V.idx]]
            if not sels:
                ev["result"] = "value found but no selector resolves uniquely to it"
            else:
                ev["result"] = "ok"
                found.append({"source": "heuristic", "label": lab, "value": val, "node": _node_info(V),
                              "selectors": sels, "u2": [_u2_expr(s) for s in sels]})
        evidence.append(ev)
    return found, evidence, len(label_nodes)


def validate_known_total(nodes: list[Node], known: dict[str, Any]) -> tuple[dict | None, str]:
    """Check the hand-confirmed total selector against this dump. Returns (found, problem)."""
    kt = known["checkout_total"]
    forb = known.get("forbidden_total", {})
    if kt["value_rid"] in forb.get("rids", []):
        return None, "config error: value_rid is in forbidden_total.rids"
    vals = [n for n in nodes if n.rid == kt["value_rid"]]
    if len(vals) != 1:
        return None, f"`{kt['value_rid']}` พบ {len(vals)} node (ต้องเป็น 1 พอดี)"
    V = vals[0]
    if not has_currency(V.label):
        return None, f"`{kt['value_rid']}` ไม่มีสกุลเงินในข้อความ: {V.label!r}"
    val = parse_price(V.label)
    if val is None:
        return None, f"`{kt['value_rid']}` อ่านราคาไม่ได้หรือกำกวม: {V.label!r}"
    labels = [n for n in nodes if n.rid == kt["label_rid"]]
    if len(labels) != 1:
        return None, f"label `{kt['label_rid']}` พบ {len(labels)} node (ต้องเป็น 1 พอดี)"
    L = labels[0]
    if not L.label.startswith(kt["label_startswith"]) or _excluded_label(L.label, forb.get("label_startswith", [])):
        return None, f"label `{kt['label_rid']}` ข้อความไม่ตรง: {L.label!r} (ต้องขึ้นต้น {kt['label_startswith']!r} " \
                     f"และไม่ใช่ {forb.get('label_startswith', [])})"
    sel = {"by": "resourceId", "value": kt["value_rid"]}
    return {"source": "known", "label": L.label, "value": val, "node": _node_info(V),
            "label_node": _node_info(L),
            "selectors": [sel], "u2": [_u2_expr(sel)],
            "require_label": {"by": "resourceId", "value": kt["label_rid"], "startswith": kt["label_startswith"],
                              "not_startswith": forb.get("label_startswith", [])}}, ""


def find_checkout_total(nodes: list[Node], known: dict[str, Any] | None = None) -> dict[str, Any]:
    """Locate the single unambiguous 'amount to pay' node. Never guesses.

    With `known` (recon/known_selectors.json) the hand-confirmed resource-id is primary
    and must validate; the heuristic result is only a cross-check.
    """
    forb = (known or {}).get("forbidden_total", {})
    forbidden_rids = set(forb.get("rids", []))
    excluded = forb.get("label_startswith", [])
    heur, evidence, n_labels = heuristic_totals(nodes, forbidden_rids, excluded)

    def out(status, why, primary=None, cross=()):
        return {"status": status, "reason": why, "primary": primary, "cross_checks": list(cross),
                "evidence": evidence, "forbidden_rids": sorted(forbidden_rids)}

    if known and known.get("checkout_total"):
        prim, problem = validate_known_total(nodes, known)
        if prim is None:
            return out("NOT_FOUND", f"selector ที่ยืนยันแล้ว (known_selectors.json) ใช้กับ dump นี้ไม่ได้: {problem}")
        bad = [h for h in heur if h["value"] != prim["value"]]
        if bad:
            return out("NOT_FOUND", f"`{prim['node']['rid']}` = {prim['value']} แต่ label อื่นให้ราคา "
                                    f"{sorted({h['value'] for h in bad})} — ไม่ตรงกัน ไม่รู้ว่าตัวไหนถูก")
        return out("FOUND", "ใช้ resource-id ที่ยืนยันแล้ว + label คู่กันถูกต้อง + อ่านราคาได้ไม่กำกวม", prim, heur)

    values = {f["value"] for f in heur}
    if not n_labels:
        return out("NOT_FOUND", "ไม่พบ label ยอดรวม (" + ", ".join(TOTAL_LABELS) + ") ใน UI tree")
    if not heur:
        return out("NOT_FOUND", "เจอ label แต่ไม่มีค่าราคาที่ไม่กำกวม — ดู evidence")
    if len(values) > 1:
        return out("NOT_FOUND", f"label ต่างกันให้ราคาไม่ตรงกัน {sorted(values)} — ไม่รู้ว่าตัวไหนถูก")
    return out("FOUND", "เจอ node ยอดชำระที่ไม่กำกวม และ selector resolve กลับได้ node เดียว", heur[0], heur[1:])


def find_place_order(nodes: list[Node], known: dict[str, Any] | None) -> dict[str, Any]:
    """Locate the final 'place order' button. Recon only reports it — never taps."""
    po = (known or {}).get("place_order") or {"rid": None, "text_startswith": "สั่งซื้อ", "not_buttons": NOT_BUTTONS}
    return find_button(nodes, po, extra_nots=NOT_BUTTONS)


def find_button(nodes: list[Node], po: dict[str, Any], extra_nots: list[str] = ()) -> dict[str, Any]:
    """Locate one button by resource-id and/or text prefix; both must agree if both resolve.
    po = {"rid": str|None, "text_startswith": str, "not_buttons": [...]}"""
    nots = list(dict.fromkeys([*po.get("not_buttons", []), *extra_nots]))
    sel_rid = {"by": "resourceId", "value": po["rid"]} if po.get("rid") else None
    sel_txt = {"by": "text_startswith", "value": po["text_startswith"], "not": nots} if po.get("text_startswith") else None
    by_rid = resolve(sel_rid, nodes) if sel_rid else []
    by_txt = resolve(sel_txt, nodes) if sel_txt else []
    excluded = [n for n in nodes if any(n.label.startswith(x) for x in nots)]

    def tgt(ns):
        t = clickable_target(nodes, ns[0]) if len(ns) == 1 else None
        return t

    t_rid, t_txt = tgt(by_rid), tgt(by_txt)
    sels, notes = [], []
    if sel_rid:
        if len(by_rid) == 1 and t_rid:
            sels.append(sel_rid)
        else:
            notes.append(f"`{po['rid']}` พบ {len(by_rid)} node" + ("" if t_rid or len(by_rid) != 1 else " แต่กดไม่ได้"))
    if sel_txt:
        if len(by_txt) == 1 and t_txt:
            sels.append(sel_txt)
        else:
            notes.append(f"text ขึ้นต้น {po['text_startswith']!r} พบ {len(by_txt)} node")

    if sel_rid in sels and sel_txt in sels and t_rid.idx != t_txt.idx \
            and not _is_ancestor(nodes, t_rid, t_txt) and not _is_ancestor(nodes, t_txt, t_rid):
        status, why = "NOT_FOUND", "resource-id กับ text ชี้ไปคนละปุ่ม — ขัดกัน"
        sels = []
    elif sels:
        status = "FOUND"
        why = "resource-id และ text ชี้ปุ่มเดียวกัน" if len(sels) == 2 else "เจอด้วย selector เดียว: " + "; ".join(notes)
    else:
        status, why = "NOT_FOUND", "; ".join(notes)
    target = t_rid if sel_rid in sels else (t_txt if sels else None)
    return {"status": status, "reason": why, "selectors": sels, "u2": [_u2_expr(s) for s in sels],
            "target": _node_info(target) if target else None,
            "matched_rid": [_node_info(n) for n in by_rid], "matched_text": [_node_info(n) for n in by_txt],
            "excluded": [_node_info(n) for n in excluded]}


def in_container(nodes: list[Node], container_rid: str, cls: str, exclude_rids: list[str] = ()) -> tuple[list[Node], list[Node]]:
    """(containers, text nodes of class `cls` whose centre lies inside the single container).
    Same semantics as the bot's keyword_in_container selector."""
    conts = [n for n in nodes if n.rid == container_rid and n.area > 0]
    if len(conts) != 1:
        return conts, []
    l, t, r, b = conts[0].bounds
    ex = set(exclude_rids)
    inside = [n for n in nodes if n.cls == cls and n.text and n.rid not in ex
              and l <= (n.bounds[0] + n.bounds[2]) / 2 < r and t <= n.cy < b]
    return conts, inside


def find_title_in_container(nodes: list[Node], keywords: list[str], kd: dict[str, Any]) -> dict[str, Any]:
    """Detail page title without a resource-id: >=1 TextView inside the container containing a keyword."""
    rid, cls, ex = kd["title_container"], kd.get("title_class", "android.widget.TextView"), kd.get("exclude_rids", [])
    sel = {"by": "keyword_in_container", "container": rid, "class": cls, "exclude_rids": ex}
    conts, inside = in_container(nodes, rid, cls, ex)
    base = {"source": "known", "selector": None, "text": None,
            "container": [_node_info(c) for c in conts]}
    if len(conts) != 1:
        return {**base, "status": "NOT_FOUND", "reason": f"container `{rid}` พบ {len(conts)} node (ต้องเป็น 1)",
                "candidates": []}
    if not keywords:
        return {**base, "status": "NOT_FOUND", "reason": "ไม่ได้ส่ง --keyword — ตรวจไม่ได้ว่าเจอชื่อสินค้าใน container",
                "candidates": [_node_info(n) for n in inside[:10]]}
    hits = [n for n in inside if any(_fold(k) in _fold(n.text) for k in keywords if k.strip())]
    if not hits:
        return {**base, "status": "NOT_FOUND", "reason": f"ไม่มี {cls.rsplit('.', 1)[-1]} ใน `{rid}` ที่มี keyword",
                "candidates": [_node_info(n) for n in inside[:10]]}
    return {**base, "status": "FOUND", "selector": sel, "text": hits[0].text,
            "reason": f"เจอ keyword ใน {len(hits)} node ใน container", "candidates": [_node_info(n) for n in hits]}


def find_title(nodes: list[Node], keywords: list[str], known_rid: str | None = None,
               forbidden_rids: list[str] = ()) -> dict[str, Any]:
    """Product title node on the detail / checkout page.

    With known_rid: that resource-id must exist exactly once and carry text.
    Otherwise: the node(s) whose text contains a recon keyword; FOUND only if exactly one
    such node has a resource-id that is unique on the screen.
    forbidden_rids (e.g. the shop name) are never used, even if they contain the keyword.
    """
    forb = set(forbidden_rids)
    if known_rid and known_rid in forb:
        return {"status": "NOT_FOUND", "source": "known", "selector": None, "text": None,
                "reason": f"config error: `{known_rid}` อยู่ใน forbidden_rids", "candidates": []}
    nodes = [n for n in nodes if n.rid not in forb]
    if known_rid:
        ns = [n for n in nodes if n.rid == known_rid]
        if len(ns) == 1 and ns[0].text:
            return {"status": "FOUND", "source": "known", "selector": {"by": "resourceId", "value": known_rid},
                    "text": ns[0].text, "candidates": [_node_info(ns[0])]}
        return {"status": "NOT_FOUND", "source": "known", "selector": None, "text": None,
                "reason": f"`{known_rid}` พบ {len(ns)} node" + ("" if len(ns) != 1 else " แต่ไม่มี text"),
                "candidates": [_node_info(n) for n in ns]}
    if not keywords:
        return {"status": "NOT_FOUND", "source": "keyword", "selector": None, "text": None,
                "reason": "ไม่ได้ส่ง --keyword (คำจากชื่อสินค้าที่ใช้ทำ recon)", "candidates": []}
    hits = [n for n in keyword_nodes(nodes, keywords) if n.text]
    unique = [n for n in hits if n.rid and sum(1 for m in nodes if m.rid == n.rid) == 1]
    if len(unique) == 1:
        n = unique[0]
        return {"status": "FOUND", "source": "keyword", "selector": {"by": "resourceId", "value": n.rid},
                "text": n.text, "candidates": [_node_info(h) for h in hits]}
    why = ("ไม่เจอ node ที่มี keyword" if not hits else
           f"เจอ {len(hits)} node ที่มี keyword แต่มี resource-id ไม่ซ้ำ {len(unique)} ตัว (ต้องเป็น 1) — "
           "ระบุ rid เองใน known_selectors.json")
    return {"status": "NOT_FOUND", "source": "keyword", "selector": None, "text": None, "reason": why,
            "candidates": [_node_info(h) for h in hits]}


CONFIRM_WORDS = ["ซื้อเลย", "ยืนยัน", "ตกลง", "ถัดไป", "ชำระเงิน", "buy now", "confirm", "ok", "next"]
OUT_OF_STOCK_WORDS = ["หมด", "สินค้าหมด", "out of stock", "sold out"]
NON_OPTION_WORDS = ["ปิด", "close", "จำนวน", "quantity"]


def _sig(n: Node) -> tuple:
    return (n.rid, n.cls, n.label, n.bounds)


def find_variant(detail: list[Node], variant: list[Node], known: dict[str, Any] | None = None) -> dict[str, Any]:
    """The option sheet that pops up after tapping ซื้อเลย: option groups + confirm button.

    Only nodes that are new compared with 03_detail count (the detail page may still be
    in the dump behind the sheet). Recon only reports — never taps.
    """
    kv = (known or {}).get("variant") or {}
    old = {_sig(n) for n in detail}
    old_rids = {n.rid for n in detail if n.rid}
    new = [n for n in variant if n.visible and n.area > 0 and _sig(n) not in old]
    new_idx = {n.idx for n in new}

    # confirm button
    conf_cands = []
    for n in new:
        if n.label and len(n.label) <= 20 and any(_fold(n.label).startswith(_fold(w)) for w in CONFIRM_WORDS):
            t = clickable_target(variant, n)
            if t:
                conf_cands.append((n, t))
    confirm = None
    if kv.get("confirm_rid") or kv.get("confirm_text"):
        btn = find_button(variant, {"rid": kv.get("confirm_rid"), "text_startswith": kv.get("confirm_text")})
        confirm = btn if btn["status"] == "FOUND" else None
    elif len(conf_cands) == 1:
        n, t = conf_cands[0]
        sels = []
        if t.rid and sum(1 for m in variant if m.rid == t.rid) == 1:
            sels.append({"by": "resourceId", "value": t.rid})
        if n.text and sum(1 for m in variant if m.text.startswith(n.text)) == 1:
            sels.append({"by": "text_startswith", "value": n.text, "not": []})
        if sels:
            confirm = {"status": "FOUND", "selectors": sels, "target": _node_info(t), "label": n.label}

    # option chips: new, clickable, short label, not confirm/close/quantity, grouped by resource-id
    opts = []
    for n in new:
        t = clickable_target(variant, n)
        if not t or t.idx not in new_idx or not n.label or len(n.label) > 30:
            continue
        f = _fold(n.label)
        if any(f.startswith(_fold(w)) for w in CONFIRM_WORDS + NON_OPTION_WORDS):
            continue
        if re.fullmatch(r"[+\-−×x✕\d\s]+", n.label) or has_currency(n.label):
            continue
        if confirm and t.bounds_str() == confirm["target"]["bounds"]:
            continue
        opts.append((n, t))
    by_rid: dict[str, list[tuple[Node, Node]]] = {}
    no_rid = []
    for n, t in opts:
        if t.rid:
            by_rid.setdefault(t.rid, []).append((n, t))
        else:
            no_rid.append((n, t))
    groups = []
    for rid, items in by_rid.items():
        seen, chips = set(), []
        for n, t in sorted(items, key=lambda x: (x[1].bounds[1], x[1].bounds[0])):
            if t.idx in seen:
                continue
            seen.add(t.idx)
            oos = any(w in _fold(n.label) for w in OUT_OF_STOCK_WORDS)
            chips.append({"label": n.label, "bounds": t.bounds_str(), "enabled": t.enabled,
                          "selected": t.selected or t.checked or n.selected, "out_of_stock": oos,
                          "selectable": t.enabled and not oos})
        first = next((c for c in chips if c["selectable"]), None)
        groups.append({"option": {"by": "resourceId", "value": rid}, "options": chips,
                       "already_selected": next((c["label"] for c in chips if c["selected"]), None),
                       "first_selectable": first["label"] if first else None})
    groups.sort(key=lambda g: g["options"][0]["bounds"])

    marker_rid = None
    if groups:
        marker_rid = groups[0]["option"]["value"]
    elif confirm and confirm["selectors"][0]["by"] == "resourceId":
        marker_rid = confirm["selectors"][0]["value"]
    if marker_rid and marker_rid in old_rids:
        marker_rid = None

    problems = []
    if not confirm:
        problems.append(f"ปุ่มยืนยัน: เจอ {len(conf_cands)} ปุ่ม (ต้องเป็น 1 ที่มี selector ไม่ซ้ำ)")
    if not groups:
        problems.append("ไม่เจอกลุ่มตัวเลือกที่มี resource-id" + (f" (มี {len(no_rid)} ตัวเลือกไม่มี rid)" if no_rid else ""))
    if any(g["first_selectable"] is None for g in groups):
        problems.append("มีกลุ่มที่ไม่มีตัวเลือกที่เลือกได้")
    if not marker_rid:
        problems.append("ไม่มี resource-id ที่ใช้ยืนยันว่าหน้าตัวเลือกเด้งขึ้น (ต้องไม่มีในหน้ารายละเอียด)")
    status = "FOUND" if not problems else "NOT_FOUND"
    return {"status": status, "reason": "เจอกลุ่มตัวเลือก + ปุ่มยืนยัน" if status == "FOUND" else "; ".join(problems),
            "marker": {"by": "resourceId", "value": marker_rid} if marker_rid else None,
            "groups": groups, "confirm": confirm,
            "confirm_candidates": [{"label": n.label, "target": _node_info(t)} for n, t in conf_cands],
            "options_without_rid": [{"label": n.label, "bounds": t.bounds_str()} for n, t in no_rid],
            "new_nodes": len(new)}


def is_excluded(nodes: list[Node], n: Node, exclude_rids: set[str]) -> bool:
    """True if the node or any ancestor carries an excluded resource-id (e.g. live chat)."""
    return bool(exclude_rids) and (n.rid in exclude_rids or any(a.rid in exclude_rids for a in ancestors(nodes, n)))


def card_zone_report(nodes: list[Node], y0: int, y1: int, screen_h: int,
                     exclude_rids: list[str] | set[str] = (), toolbar_y_min: int | None = None) -> dict[str, Any]:
    """Every node (with or without text) that touches the pinned-card zone y0..y1.
    Live-chat nodes (exclude_rids and their descendants) are listed separately, never as card text."""
    big = 0.6 * screen_h if screen_h else float("inf")
    ex = set(exclude_rids)
    rows, containers, chat, toolbar = [], [], [], []
    for n in nodes:
        t, b = n.bounds[1], n.bounds[3]
        if toolbar_y_min is not None and t >= toolbar_y_min:
            if b > y0 and n.area:
                toolbar.append(n.rid or _short_cls(n.cls))
            continue
        if b <= y0 or t >= y1 or n.area == 0:
            continue
        inside = t >= y0 and b <= y1
        rec = {"idx": n.idx, "depth": n.depth, "class": n.cls, "rid": n.rid, "text": n.text, "desc": n.desc,
               "clickable": n.clickable, "long_clickable": n.long_clickable, "focusable": n.focusable,
               "enabled": n.enabled, "bounds": n.bounds_str(), "inside": inside}
        if is_excluded(nodes, n, ex):
            chat.append(rec)
        else:
            (containers if n.h > big else rows).append(rec)
    with_rid = [r for r in rows if r["rid"]]
    clickable = [r for r in rows if r["clickable"] or r["long_clickable"]]
    labeled = [r for r in rows if r["text"] or r["desc"]]
    if labeled:
        verdict = "มี text/desc ในโซนการ์ด — ใช้ keyword match จาก UI tree ได้ (ตรวจกับ screenshot อีกครั้ง)"
        plan = "B_text"
    elif clickable and any(r["rid"] for r in clickable):
        verdict = "ไม่มี text แต่มี node กดได้ที่มี resource-id — รู้ว่าการ์ดโผล่/กดได้ แต่ตรวจ keyword จาก tree ไม่ได้"
        plan = "tap_then_verify"
    elif clickable:
        verdict = "ไม่มี text/resource-id มีแต่ node กดได้ (ระบุได้แค่ด้วย bounds) — ตรวจ keyword จาก tree ไม่ได้"
        plan = "tap_then_verify"
    else:
        verdict = "ไม่มี text, resource-id ที่กดได้ หรือ node กดได้เลย — UI tree มองไม่เห็นการ์ด"
        plan = "tap_then_verify"
    return {"y": [y0, y1], "screen_h": screen_h, "nodes": rows, "containers": containers, "chat": chat,
            "toolbar_excluded": len(toolbar), "toolbar_y_min": toolbar_y_min,
            "exclude_rids": sorted(ex),
            "with_rid": len(with_rid), "clickable": len(clickable), "labeled": len(labeled),
            "rids": sorted({r["rid"] for r in with_rid}), "verdict": verdict, "plan": plan}


def _rect(n: Node) -> dict[str, Any]:
    return {"bounds": n.bounds_str(), "class": n.cls, "clickable": n.clickable, "long_clickable": n.long_clickable,
            "visible": n.visible, "area": n.area}


def validate_card_detector(card: list[Node], nocard: list[Node], cz: dict[str, Any],
                           screen: tuple[int, int]) -> dict[str, Any]:
    """Check the hand-picked detector (e.g. id/j8y) and the coordinate tap point against 02_card / 02b_no_card.
    The detector is never a tap target; the card is tapped at tap_point."""
    y0, y1 = cz["y"]
    tb = cz.get("toolbar_y_min")
    ex = sorted(cz.get("exclude_rids", []))
    rid = cz["detector"]["rid"]
    in_card = [n for n in card if n.rid == rid]
    in_no = [n for n in nocard if n.rid == rid]
    problems: list[str] = []
    vis = [n for n in in_card if n.visible and n.area > 0]
    sel = None
    if len(vis) != 1:
        problems.append(f"`{rid}` ตอนมีการ์ดพบ {len(vis)} node ที่มองเห็น (ต้องเป็น 1)")
    else:
        d = vis[0]
        cy = d.cy
        if not (y0 <= cy < y1):
            problems.append(f"`{rid}` อยู่นอกโซนการ์ด (กลาง y={cy:.0f}, โซน {y0}-{y1}) — เช่นอยู่ในแถบเครื่องมือ")
        if tb is not None and d.bounds[1] >= tb:
            problems.append(f"`{rid}` อยู่ในแถบเครื่องมือล่าง (y≥{tb})")
        if is_excluded(card, d, set(ex)):
            problems.append(f"`{rid}` เป็น node แชท")
        sel = {"by": "resourceId_in_zone", "value": rid, "zone": [y0, y1], "min_area": 1,
               "exclude_rids": ex, "toolbar_y_min": tb}
        if not problems and len(resolve(sel, card)) != 1:
            problems.append(f"selector ของ `{rid}` resolve ใน 02_card ไม่ได้ 1 node")
        if resolve(sel, nocard):
            problems.append(f"`{rid}` ยังอยู่ในโซนตอนไม่มีการ์ด — ใช้ตรวจการ์ดไม่ได้")

    # tap point
    tp = cz.get("tap_point")
    tap: dict[str, Any] | None = None
    if tp:
        rects = [tuple(r["rect"]) for r in cz.get("no_tap_rects", [])]
        exp = tuple(cz.get("screen") or screen)
        dec = check_tap_point(tp["x"], tp["y"], screen=screen, expected_screen=exp, zone_y=(y0, y1), no_tap_rects=rects)
        under = [n for n in card if n.area and n.bounds[0] <= tp["x"] < n.bounds[2] and n.bounds[1] <= tp["y"] < n.bounds[3]]
        under_chat = [n for n in under if is_excluded(card, n, set(ex))]
        if not dec.ok:
            problems.append(f"จุดกด ({tp['x']},{tp['y']}) ใช้ไม่ได้: {dec.reason}")
        tap = {"x": tp["x"], "y": tp["y"], "screen": list(exp), "check": dec.reason,
               "no_tap_rects": cz.get("no_tap_rects", []),
               "nodes_under_point": [{"rid": n.rid, "class": n.cls, "bounds": n.bounds_str(),
                                      "chat": is_excluded(card, n, set(ex))} for n in under],
               "chat_under_point": len(under_chat)}
    else:
        problems.append("ไม่มี tap_point ใน known_selectors.json")

    status = "FOUND" if not problems else "NOT_FOUND"
    why = (f"`{rid}` มีเฉพาะตอนมีการ์ด อยู่ในโซน และจุดกดผ่าน check_tap_point" if status == "FOUND"
           else "; ".join(problems))
    return {"status": status, "reason": why, "source": "known", "rid": rid,
            "detector_in_card": [_rect(n) for n in in_card], "detector_in_no_card": [_rect(n) for n in in_no],
            "selector": sel if status == "FOUND" else None, "tap": tap, "detector_tap": False}


MIN_CARD_BODY_RATIO = 0.25   # detector/tap node must cover >= 25% of the card zone


def _zone_nodes(nodes: list[Node], y0: int, y1: int, screen_h: int, ex: set[str],
                toolbar_y_min: int | None = None) -> list[Node]:
    """Visible, non-chat, non-toolbar, non-fullscreen nodes with area that touch the zone."""
    big = 0.6 * screen_h if screen_h else float("inf")
    return [n for n in nodes if n.visible and n.area > 0 and n.bounds[3] > y0 and n.bounds[1] < y1
            and n.h <= big and not is_excluded(nodes, n, ex)
            and (toolbar_y_min is None or n.bounds[1] < toolbar_y_min)]


def _descendants(nodes: list[Node], n: Node) -> int:
    return sum(1 + _descendants(nodes, nodes[c]) for c in n.children)


def compare_card_presence(card: list[Node], nocard: list[Node], y0: int, y1: int, screen_h: int,
                          exclude_rids: list[str] | set[str] = (), toolbar_y_min: int | None = None) -> dict[str, Any]:
    """Is there a resource-id that is in the card zone when a card is pinned and gone when it is not?"""
    ex = set(exclude_rids)
    zc = _zone_nodes(card, y0, y1, screen_h, ex, toolbar_y_min)
    zn = _zone_nodes(nocard, y0, y1, screen_h, ex, toolbar_y_min)
    cands = sorted([n for n in zc if n.rid and (n.clickable or n.long_clickable)], key=lambda n: -n.area)
    screen_w = max((n.bounds[2] for n in card), default=0)
    # The detector is also the tap point, so it must be the card body — never a small
    # node such as the card's X close button (tapping it would close the card).
    min_body = MIN_CARD_BODY_RATIO * screen_w * (y1 - y0)

    rows, seen = [], set()
    for c in cands:
        if c.rid in seen:
            continue
        seen.add(c.rid)
        sel = {"by": "resourceId_in_zone", "value": c.rid, "zone": [y0, y1], "min_area": max(1, c.area // 2),
               "exclude_rids": sorted(ex), "toolbar_y_min": toolbar_y_min}
        in_card = resolve(sel, card)
        in_no = resolve(sel, nocard)
        anywhere = [n for n in nocard if n.rid == c.rid]
        if in_no:
            state = "still_visible"
        elif anywhere:
            state = "hidden"   # exists but outside the zone / zero size / not visible-to-user
        else:
            state = "gone"
        same = [n for n in in_no if n.bounds == c.bounds]
        rows.append({"rid": c.rid, "class": c.cls, "bounds": c.bounds_str(), "area": c.area,
                     "children": _descendants(card, c), "in_card": len(in_card), "state": state,
                     "no_card_bounds": [n.bounds_str() for n in anywhere],
                     "no_card_children": [_descendants(nocard, n) for n in anywhere],
                     "same_bounds_when_no_card": bool(same), "too_small": c.area < min_body,
                     "usable": state != "still_visible" and len(in_card) == 1 and c.area >= min_body,
                     "selector": sel})

    chosen = next((r for r in rows if r["usable"]), None)

    # diff for alternatives: rids (any node, clickable or not) visible in the zone only when the card is there
    rc = {n.rid for n in zc if n.rid}
    rn = {n.rid for n in zn if n.rid}
    only_card = sorted(rc - rn)
    alts: list[str] = []
    if not chosen:
        if not cands:
            alts.append("ไม่มี node กดได้ที่มี resource-id ในโซนการ์ดของ 02_card เลย — ตรวจโซน/ถ่าย 02_card ใหม่")
        for r in rows:
            if r["state"] == "still_visible":
                ch, nch = r["children"], r["no_card_children"]
                if nch and ch > max(nch):
                    alts.append(f"`{r['rid']}` ยังอยู่ตอนไม่มีการ์ด แต่จำนวน node ลูกต่างกัน ({ch} vs {max(nch)}) "
                                f"→ ตรวจ `{r['rid']}` + จำนวนลูก ≥ {ch}")
                if not r["same_bounds_when_no_card"]:
                    alts.append(f"`{r['rid']}` ยังอยู่แต่ขนาด/ตำแหน่งเปลี่ยน ({r['bounds']} vs {r['no_card_bounds']}) "
                                f"→ ตรวจ bounds ให้ตรงกับตอนมีการ์ด")
        for rid in only_card:
            alts.append(f"`{rid}` มีเฉพาะตอนมีการ์ด แต่เล็ก/ไม่ใช่ตัวการ์ด → ใช้เป็นตัวตรวจได้ แต่ต้องกดที่ตัวการ์ด "
                        f"(node กดได้ขนาดใหญ่) ห้ามกดที่ node นี้ (อาจเป็นปุ่ม X ปิดการ์ด)")
        alts.append("สำรอง: ใช้ภาพ (วิธี C) เฉพาะตรวจว่า 'การ์ดโผล่' ในโซนนี้ แล้วทำต่อด้วยทาง 2 ตามเดิม")
    if chosen:
        status = "FOUND"
        why = (f"`{chosen['rid']}` อยู่ในโซนตอนมีการ์ด และ"
               + ("หายจาก dump" if chosen["state"] == "gone" else "ไม่อยู่ในโซน/มองไม่เห็น") + "ตอนไม่มีการ์ด")
    elif rows and all(r["state"] == "still_visible" for r in rows):
        status, why = "NOT_FOUND", "resource-id ของการ์ดยังอยู่ในโซนแม้ไม่มีการ์ด — ใช้ตรวจว่าการ์ดโผล่ไม่ได้"
    else:
        status, why = "NOT_FOUND", "ไม่มี resource-id ที่แยกได้ว่ามี/ไม่มีการ์ด"
    return {"status": status, "reason": why, "chosen": chosen, "candidates": rows,
            "only_with_card_rids": only_card, "alternatives": alts}


HYBRID_PLAN = """\
**แผนที่เลือกแล้ว: กดการ์ดก่อน → ตรวจที่หน้ารายละเอียด → ตรวจราคาที่ checkout** (ผู้ใช้อนุมัติ 2026-12-13)

UI tree มองไม่เห็นข้อความบนการ์ด จึงยอมให้กดการ์ด**โดยยังไม่ตรวจ keyword** — การกดการ์ดแค่เปิดหน้ารายละเอียด ยังไม่ซื้อ

1. **เฝ้าการ์ด (วิธี B)** ในโซน y={y0}-{y1}: ตัวตรวจ `{detector}` โผล่ = มีการ์ด (ไม่ใช้ hybrid / วิธี C) ไม่นับแชท/แถบเครื่องมือ
2. **กดการ์ดตามพิกัด** {tap} (ผ่าน `check_tap_point()`) — ห้ามกดที่ตัวตรวจ ห้ามกดมุมขวาบน (ปุ่ม X) → log `tap_card`
3. **หน้ารายละเอียด** → `check_detail()`: kill switch, จำนวนออเดอร์, keyword ในชื่อสินค้า (**ไม่เช็กราคา**)
   - ราคาหน้านี้แยกเป็น "฿" "318" ".36" และราคาเต็มขีดฆ่า "฿699.00" เป็น node เดียว อ่านแล้วได้ราคาผิด จึงไม่อ่าน
   - ไม่ผ่าน → log `detail_rejected` → กด back กลับไลฟ์ → log `back` → เฝ้าต่อ
   - ผ่าน → กด "ซื้อเลย" → log `tap_buy`
4. **checkout** (activity มี `{activity}`) → อ่าน `total_price` → `check_order()` (keyword + **ราคา** + max_orders + kill + armed)
   - ราคาถูกเช็กที่นี่ที่เดียว ด้วย `id/total_price` เท่านั้น
   - dry-run → หยุดที่นี่ / `--arm` + ผ่านทุกข้อ → กดสั่งซื้อ
   - ไม่ผ่านเพราะ keyword/ราคา → back จนถึงไลฟ์แล้วเฝ้าต่อ
"""


# ---------------------------------------------------------------- report

_PHONE = re.compile(r"(?<![\d,.])(\+?\d[\d \-]{7,}\d)(?![\d,.])")


def redact(s: str) -> str:
    """Mask phone-like numbers (checkout shows the delivery address + phone)."""
    return _PHONE.sub(lambda m: m.group(1)[:3] + "•" * max(0, len(m.group(1)) - 5) + m.group(1)[-2:], s)


def _md_escape(s: str, limit: int = 60) -> str:
    s = redact(s).replace("|", "\\|").replace("\n", " ")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _short_cls(c: str) -> str:
    return c.rsplit(".", 1)[-1]


def lab_prefix(L: Node) -> str:
    """The label text without a trailing price, e.g. 'ยอดชำระทั้งหมด ฿9' -> 'ยอดชำระทั้งหมด'."""
    m = re.match(r"^(.*?)(\s*(฿|THB|\d).*)?$", L.label, re.IGNORECASE)
    return (m.group(1) if m else L.label).strip() or L.label


def load_steps(cap_dir: Path) -> list[dict[str, Any]]:
    steps = []
    for xml_path in sorted(cap_dir.glob("*.xml")):
        name = xml_path.stem
        meta_path = cap_dir / f"{name}.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        steps.append({"name": name, "xml": xml_path, "png": cap_dir / f"{name}.png", "meta": meta,
                      "nodes": parse_xml(xml_path.read_text(encoding="utf-8"))})
    return steps


def _activity_matches(meta: dict[str, Any], want: str | None) -> bool | None:
    if not want:
        return None
    act = meta.get("activity") or ""
    return want in act


def analyze(cap_dir: Path, keywords: list[str], checkout_step: str | None = None,
            known: dict[str, Any] | None = None, card_zone: tuple[int, int] | None = None,
            card_step: str | None = None) -> dict[str, Any]:
    steps = load_steps(cap_dir)
    if not steps:
        raise SystemExit(f"no *.xml in {cap_dir}")
    want_act = (known or {}).get("checkout_activity")
    if checkout_step:
        co = next((s for s in steps if s["name"] == checkout_step), None)
    else:
        co = (next((s for s in steps if "checkout" in s["name"]), None)
              or next((s for s in steps if _activity_matches(s["meta"], want_act)), None))

    kz = (known or {}).get("card_zone") or {}
    zone = card_zone or (tuple(kz["y"]) if kz.get("y") else None)
    cstep_name = card_step or kz.get("step") or "02_card"
    cstep = next((s for s in steps if s["name"] == cstep_name), None)

    result: dict[str, Any] = {"capture_dir": str(cap_dir), "steps": [], "known": known}
    for s in steps:
        nodes = s["nodes"]
        result["steps"].append({
            "name": s["name"], "meta": s["meta"], "png": s["png"],
            "readability": readability(nodes, s["meta"].get("package")),
            "buy_buttons": buy_buttons(nodes),
            "prices": price_nodes(nodes),
            "keyword_hits": keyword_nodes(nodes, keywords) if keywords else [],
            "nodes": nodes,
        })
    result["checkout_step"] = co["name"] if co else None
    result["checkout_activity"] = {"want": want_act, "got": co["meta"].get("activity") if co else None,
                                   "ok": _activity_matches(co["meta"], want_act) if co else None}
    result["checkout_total"] = find_checkout_total(co["nodes"], known) if co else None
    result["place_order"] = find_place_order(co["nodes"], known) if co else None
    result["card_step"] = cstep["name"] if cstep else cstep_name
    tb = kz.get("toolbar_y_min")
    result["card_zone"] = (card_zone_report(cstep["nodes"], zone[0], zone[1],
                                            screen_height(cstep["nodes"], cstep["meta"]), kz.get("exclude_rids", []), tb)
                           if cstep and zone else None)
    result["card_tap_policy"] = (known or {}).get("card_tap_policy")
    nstep_name = kz.get("no_card_step") or "02b_no_card"
    nstep = next((s for s in steps if s["name"] == nstep_name), None)
    result["no_card_step"] = nstep_name
    if cstep and nstep and zone:
        result["card_presence"] = compare_card_presence(
            cstep["nodes"], nstep["nodes"], zone[0], zone[1],
            screen_height(cstep["nodes"], cstep["meta"]), kz.get("exclude_rids", []), tb)
    else:
        missing = [n for n, st in ((cstep_name, cstep), (nstep_name, nstep)) if st is None]
        result["card_presence"] = {"status": "NO_DATA", "reason": "ไม่มีไฟล์ " + ", ".join(f"`{m}.xml`" for m in missing)
                                   if missing else "ไม่ได้กำหนดโซน", "chosen": None, "candidates": [],
                                   "only_with_card_rids": [], "alternatives": []}
    def step(name):
        return next((s for s in steps if s["name"] == name), None)

    kd = (known or {}).get("detail") or {}
    dstep, vstep = step(kd.get("step", "03_detail")), step(kd.get("variant_step", "03b_variant"))
    result["detail_step"] = dstep["name"] if dstep else None
    result["variant_step"] = vstep["name"] if vstep else None
    result["live_activity"] = (cstep or step("01_live") or {}).get("meta", {}).get("activity") if (cstep or step("01_live")) else None
    result["detail_activity"] = dstep["meta"].get("activity") if dstep else None
    if not dstep:
        result["detail_title"] = None
    elif kd.get("title_container"):
        result["detail_title"] = find_title_in_container(dstep["nodes"], keywords, kd)
    else:
        result["detail_title"] = find_title(dstep["nodes"], keywords, kd.get("title_rid"), kd.get("exclude_rids", []))
    result["detail_buy"] = (find_button(dstep["nodes"], {"rid": kd.get("buy_rid"),
                                                          "text_startswith": kd.get("buy_text", "ซื้อเลย")})
                            if dstep else None)
    kct = (known or {}).get("checkout_title") or {}
    result["checkout_title"] = (find_title(co["nodes"], keywords, kct.get("rid"), kct.get("forbidden_rids", []))
                                if co else None)
    result["title_forbidden_rids"] = sorted(set(kct.get("forbidden_rids", [])) | set(kd.get("exclude_rids", [])))
    result["variant"] = find_variant(dstep["nodes"], vstep["nodes"], known) if dstep and vstep else None
    result["card_detector"] = None
    if kz.get("detector") and cstep and nstep and zone:
        disp = (cstep["meta"].get("display") or {})
        scr = (int(disp["width"]), int(disp["height"])) if disp.get("width") and disp.get("height") \
            else (max((n.bounds[2] for n in cstep["nodes"]), default=0), screen_height(cstep["nodes"], cstep["meta"]))
        result["card_detector"] = validate_card_detector(cstep["nodes"], nstep["nodes"], {**kz, "y": list(zone)}, scr)
    return result


def render_md(res: dict[str, Any], md_path: Path) -> str:
    def rel(p):
        p, base = Path(p).resolve(), md_path.parent.resolve()
        return p.relative_to(base).as_posix() if p.is_relative_to(base) else str(p)

    L: list[str] = []
    L.append("# Recon flow (generated by `recon/analyze.py`)\n")
    L.append(f"captures: `{res['capture_dir']}`\n")
    L.append("> recon เป็น read-only — ไม่มีการกดใด ๆ บนมือถือ ข้อมูลนี้มาจาก UI dump + screenshot เท่านั้น\n")
    L.append("> ⚠️ หน้า checkout มีชื่อ/ที่อยู่จัดส่ง — เบอร์โทรถูก mask แล้ว แต่ตรวจไฟล์นี้ก่อน commit ทุกครั้ง\n")

    L.append("## สรุป: UI tree อ่านได้ไหม\n")
    L.append("| ขั้น | activity | nodes (TikTok) | มี text/desc | desc อย่างเดียว | resource-id | WebView | ผล |")
    L.append("|---|---|---|---|---|---|---|---|")
    for s in res["steps"]:
        r = s["readability"]
        act = s["meta"].get("activity") or "?"
        L.append(f"| {s['name']} | `{_md_escape(str(act), 50)}` | {r['nodes_app']}/{r['nodes_total']} | {r['labeled']} | "
                 f"{r['labeled_only_in_content_desc']} | {r['with_resource_id']} | {r['webviews']} | {r['verdict']} |")
    bad = [s["name"] for s in res["steps"] if s["readability"]["level"] != "ok"]
    L.append("")
    if bad:
        L.append(f"**จุดตัดสินใจ:** ขั้น {', '.join(bad)} อ่าน text จาก UI tree ไม่ได้/ได้น้อย → วิธี A/B ต้องใช้ "
                 "resource-id หรือ bounds แทนในขั้นนั้น หรือใช้วิธี C (ภาพ) สำหรับขั้นนั้น\n")
    else:
        L.append("ทุกขั้นอ่าน text จาก UI tree ได้ทั้งหน้า (ยกเว้นที่ระบุในหัวข้อการ์ดด้านล่าง)\n")

    # --- card zone
    cz = res.get("card_zone")
    L.append(f"## การ์ด pin บนไลฟ์ (`{res.get('card_step')}`)\n")
    if cz is None:
        L.append(f"ไม่มีไฟล์ `{res.get('card_step')}.xml` หรือไม่ได้กำหนดโซน — ข้าม\n")
    else:
        y0, y1 = cz["y"]
        L.append(f"โซน y={y0}-{y1} (จอสูง {cz['screen_h']} px) — node ในโซน {len(cz['nodes'])} ตัว "
                 f"(ไม่นับ container เต็มจอ {len(cz['containers'])} ตัว, แชท {len(cz['chat'])} ตัว, "
                 f"แถบเครื่องมือ y≥{cz['toolbar_y_min']} {cz['toolbar_excluded']} ตัว)\n")
        if cz["screen_h"] and y1 > cz["screen_h"]:
            L.append(f"⚠️ โซนเกินความสูงจอ ({y1} > {cz['screen_h']}) — ตรวจว่าวัดจากจอจริง ไม่ใช่ภาพที่ถูกย่อ\n")
        L.append(f"- มี text/desc: **{cz['labeled']}** · มี resource-id: **{cz['with_rid']}** "
                 f"· กดได้ (clickable/long-clickable): **{cz['clickable']}**")
        if cz["rids"]:
            L.append(f"- resource-id ที่เจอ: " + ", ".join(f"`{r}`" for r in cz["rids"]))
        L.append(f"- ผล: {cz['verdict']}\n")
        L.append("| idx | depth | class | resource-id | text/desc | click | long | focus | bounds | ในโซนทั้งตัว |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in cz["nodes"]:
            L.append(f"| {r['idx']} | {r['depth']} | {_short_cls(r['class'])} | `{r['rid'] or '-'}` | "
                     f"{_md_escape(r['text'] or r['desc'], 30) or '∅'} | {'✓' if r['clickable'] else ''} | "
                     f"{'✓' if r['long_clickable'] else ''} | {'✓' if r['focusable'] else ''} | `{r['bounds']}` | "
                     f"{'✓' if r['inside'] else 'ทับบางส่วน'} |")
        L.append("")
        if cz["plan"] == "tap_then_verify":
            act = (res.get("checkout_activity") or {}).get("want") or "OrderSubmitActivity"
            cdx = res.get("card_detector") or {}
            det = (cdx.get("rid") or "?").rsplit("/", 1)[-1]
            tap = f"({cdx['tap']['x']}, {cdx['tap']['y']})" if cdx.get("tap") else "(ยังไม่กำหนด)"
            L.append(HYBRID_PLAN.format(y0=y0, y1=y1, detector=det, tap=tap, activity=act))
        if cz["chat"]:
            L.append(f"<details><summary>node แชทที่ถูกกรองออก ({len(cz['chat'])}) — rid: "
                     + ", ".join(f"`{r.rsplit('/', 1)[-1]}`" for r in cz["exclude_rids"]) + "</summary>\n")
            L.append("| idx | class | resource-id | text/desc | click | bounds |")
            L.append("|---|---|---|---|---|---|")
            for r in cz["chat"]:
                L.append(f"| {r['idx']} | {_short_cls(r['class'])} | `{r['rid'] or '-'}` | "
                         f"{_md_escape(r['text'] or r['desc'], 30) or '∅'} | {'✓' if r['clickable'] else ''} | `{r['bounds']}` |")
            L.append("\n</details>\n")

    # --- card detector (known, e.g. j8y) + coordinate tap
    cd = res.get("card_detector")
    if cd is not None:
        L.append(f"## ตัวตรวจการ์ด `{cd['rid'].rsplit('/', 1)[-1]}` + จุดกด (ค่าที่ยืนยันเอง)\n")
        L.append(f"**{cd['status']}**: {cd['reason']}\n")
        L.append("| dump | bounds | class | clickable | visible |")
        L.append("|---|---|---|---|---|")
        for name, rows in (("02_card", cd["detector_in_card"]), ("02b_no_card", cd["detector_in_no_card"])):
            if not rows:
                L.append(f"| {name} | ไม่มี | | | |")
            for r in rows:
                L.append(f"| {name} | `{r['bounds']}` | {_short_cls(r['class'])} | {'✓' if r['clickable'] else ''} | "
                         f"{'✓' if r['visible'] else '✗'} |")
        L.append("")
        if cd["selector"]:
            L.append(f"- ตัวตรวจ (วิธี B): `{json.dumps(cd['selector'], ensure_ascii=False)}` — **ห้ามกดที่ node นี้**")
        if cd["tap"]:
            t = cd["tap"]
            L.append(f"- จุดกดการ์ด: **({t['x']}, {t['y']})** บนจอ {t['screen'][0]}x{t['screen'][1]} → `{t['check']}`")
            for r in t["no_tap_rects"]:
                L.append(f"- ห้ามกด: `{r['name']}` rect={r['rect']} (ค่าประมาณ — เทียบกับ 02_card.png)")
            if t["chat_under_point"]:
                L.append(f"- ⚠️ ใน dump มี node แชท {t['chat_under_point']} ตัวทับจุดกด — ตรวจกับ screenshot "
                         "ว่าการ์ดอยู่บนแชทจริง ไม่งั้นจะกดโดนคอมเมนต์")
            for u in t["nodes_under_point"]:
                L.append(f"  - ใต้จุดกด: `{u['rid'] or '-'}` {_short_cls(u['class'])} `{u['bounds']}`"
                         + (" (แชท)" if u["chat"] else ""))
        L.append("")

    # --- card presence
    cp = res.get("card_presence")
    if cp is not None:
        L.append(f"## ตรวจว่าการ์ดโผล่แบบอัตโนมัติ (`{res.get('card_step')}` vs `{res.get('no_card_step')}`)\n")
        if cd is not None:
            L.append("(ใช้แค่อ้างอิง — บอทใช้ตัวตรวจที่ยืนยันเองด้านบน)\n")
        L.append(f"**{cp['status']}**: {cp['reason']}\n")
        if cp["chosen"]:
            c = cp["chosen"]
            L.append(f"- ตัวตรวจ (วิธี B): `{json.dumps(c['selector'], ensure_ascii=False)}`")
            L.append(f"- จุดกดการ์ด: `{c['bounds']}` ({_short_cls(c['class'])})")
            L.append("- id นี้ถูก obfuscate ได้ → ทำ recon (02_card + 02b_no_card) ใหม่หลัง TikTok อัปเดต\n")
        if cp["candidates"]:
            L.append("| resource-id | class | bounds (มีการ์ด) | ลูก | ตอนไม่มีการ์ด | bounds (ไม่มีการ์ด) | ใช้ได้ |")
            L.append("|---|---|---|---|---|---|---|")
            st = {"gone": "หายจาก dump", "hidden": "มีแต่ไม่อยู่ในโซน/มองไม่เห็น", "still_visible": "**ยังอยู่ในโซน**"}
            for r in cp["candidates"]:
                L.append(f"| `{r['rid']}` | {_short_cls(r['class'])} | `{r['bounds']}` | {r['children']} | "
                         f"{st[r['state']]} | {', '.join(f'`{b}`' for b in r['no_card_bounds']) or '-'} | "
                         f"{'✓' if r['usable'] else ('✗ (เล็กเกิน — อาจเป็นปุ่ม X)' if r['too_small'] else '✗')} |")
            L.append("")
        if cp["alternatives"]:
            L.append("**วิธีตรวจอื่นที่เสนอ**\n")
            for a in cp["alternatives"]:
                L.append(f"- {a}")
            L.append("")

    # --- detail page + variant sheet
    L.append(f"## หน้ารายละเอียด (`{res.get('detail_step')}`) — activity `{res.get('detail_activity')}`\n")
    for key, name in (("detail_title", "ชื่อสินค้า (สำหรับ check_detail)"), ("detail_buy", "ปุ่ม \"ซื้อเลย\"")):
        r = res.get(key)
        if r is None:
            L.append(f"- {name}: ไม่มีไฟล์ขั้นนี้")
            continue
        L.append(f"- {name}: **{r['status']}**" + (f" — {r.get('reason')}" if r["status"] != "FOUND" and r.get("reason") else ""))
        sels = r.get("selectors") or ([r["selector"]] if r.get("selector") else [])
        for sel in sels:
            L.append(f"  - selector: `{json.dumps(sel, ensure_ascii=False)}`")
        if r.get("text"):
            L.append(f"  - text ตอน recon: `{_md_escape(r['text'])}`")
        for c in (r.get("candidates") or [])[:8] if r["status"] != "FOUND" else []:
            L.append(f"  - candidate: `{_md_escape(c['text'])}` rid=`{c['rid'] or '-'}` `{c['bounds']}`")
    L.append("- ราคาหน้านี้: **ไม่อ่าน** (แยก node / ราคาเต็มขีดฆ่า) — ราคาเช็กที่ checkout เท่านั้น\n")
    ct2 = res.get("checkout_title")
    if ct2 is not None:
        L.append(f"- ชื่อสินค้าที่ checkout (สำหรับ check_order): **{ct2['status']}**"
                 + (f" — {ct2.get('reason')}" if ct2["status"] != "FOUND" else f" `{json.dumps(ct2['selector'])}`") + "\n")

    v = res.get("variant")
    L.append(f"## หน้าเลือกตัวเลือก (`{res.get('variant_step') or '03b_variant'}`)\n")
    if v is None:
        L.append("ไม่มีไฟล์ `03b_variant.xml` (หรือ `03_detail.xml`) — บอทจะ abort + back ถ้าเจอหน้านี้\n")
    else:
        L.append(f"**{v['status']}**: {v['reason']} (node ใหม่เทียบกับหน้ารายละเอียด {v['new_nodes']} ตัว)\n")
        if v["marker"]:
            L.append(f"- ตัวยืนยันว่าหน้าตัวเลือกเด้ง: `{json.dumps(v['marker'], ensure_ascii=False)}`")
        if v["confirm"]:
            for sel in v["confirm"]["selectors"]:
                L.append(f"- ปุ่มยืนยัน: `{json.dumps(sel, ensure_ascii=False)}` ที่ `{v['confirm']['target']['bounds']}`")
        else:
            for c in v["confirm_candidates"]:
                L.append(f"- candidate ปุ่มยืนยัน: `{c['label']}` `{c['target']['bounds']}`")
        for g in v["groups"]:
            L.append(f"- กลุ่ม `{g['option']['value']}`: เลือก **{_md_escape(str(g['first_selectable']))}**"
                     + (f" (มีตัวที่เลือกไว้แล้ว: {g['already_selected']} → ไม่กดซ้ำ)" if g["already_selected"] else ""))
            for c in g["options"]:
                flag = "✓" if c["selectable"] else ("หมด" if c["out_of_stock"] else "disabled")
                L.append(f"  - `{_md_escape(c['label'], 30)}` `{c['bounds']}` {flag}{' (selected)' if c['selected'] else ''}")
        for o in v["options_without_rid"]:
            L.append(f"- ตัวเลือกไม่มี rid: `{_md_escape(o['label'], 30)}` `{o['bounds']}`")
        L.append("")

    # --- checkout activity
    ca = res.get("checkout_activity") or {}
    L.append("## ยืนยันว่าถึงหน้า checkout\n")
    if ca.get("want"):
        mark = "✓" if ca.get("ok") else "✗"
        L.append(f"activity ต้องมี `{ca['want']}` — `{res.get('checkout_step')}` ได้ `{ca.get('got')}` → **{mark}**\n")
    else:
        L.append("ไม่มี `checkout_activity` ใน known_selectors.json\n")

    # --- checkout total
    L.append("## ยอดชำระ (checkout total)\n")
    ct = res["checkout_total"]
    if ct is None:
        L.append("**NOT FOUND** — ไม่มีไฟล์ขั้น checkout ใน captures\n")
    else:
        L.append(f"ขั้น: `{res['checkout_step']}` — **{ct['status']}**: {ct['reason']}\n")
        if ct["primary"]:
            p = ct["primary"]
            L.append(f"- label: `{_md_escape(p['label'])}` → ค่า **{p['value']}** (source: {p['source']})")
            L.append(f"- node: {p['node']['attr']}=`{p['node']['text']}` rid=`{p['node']['rid'] or '-'}` "
                     f"class=`{_short_cls(p['node']['class'])}` bounds=`{p['node']['bounds']}`")
            for sel, u2 in zip(p["selectors"], p["u2"]):
                L.append(f"- selector: `{json.dumps(sel, ensure_ascii=False)}`  (u2: `{u2}`)")
            if p.get("require_label"):
                L.append(f"- ต้องมี label คู่กัน: `{json.dumps(p['require_label'], ensure_ascii=False)}`")
            for c in ct["cross_checks"]:
                L.append(f"- cross-check ({c['source']}): label `{_md_escape(c['label'])}` = {c['value']} ตรงกัน")
            L.append("")
        if ct.get("forbidden_rids"):
            L.append("ห้ามใช้เป็นราคา: " + ", ".join(f"`{r}`" for r in ct["forbidden_rids"]) +
                     " (ยอดรวมค่าสินค้า ≠ ยอดที่ต้องจ่าย)\n")
        L.append("หมายเหตุ: XML ไม่มีข้อมูลขีดฆ่า (strikethrough) จึงแยกราคาเต็ม/ราคาลดจากรูปแบบตัวอักษรไม่ได้ — "
                 "ใช้ได้เฉพาะ node ยอดรวมที่ยืนยันแล้วเท่านั้น ถ้าไม่เจอ บอทต้อง abort (`price_unreadable`)\n")
        if ct["evidence"]:
            L.append("<details><summary>evidence (heuristic)</summary>\n")
            for ev in ct["evidence"]:
                L.append(f"- label `{_md_escape(ev['label_text'])}` ({ev['label_attr']}, rid=`{ev['label_rid'] or '-'}`, "
                         f"`{ev['label_bounds']}`) → {ev['result']}")
                for c in ev["candidates"]:
                    L.append(f"  - `{_md_escape(c['text'])}` rid=`{c['rid'] or '-'}` `{c['bounds']}` prices={c['prices']}")
            L.append("\n</details>\n")

    # --- place order
    po = res.get("place_order")
    L.append("## ปุ่มสั่งซื้อ (place order) — recon ไม่กด\n")
    if po is None:
        L.append("ไม่มีขั้น checkout\n")
    else:
        L.append(f"**{po['status']}**: {po['reason']}\n")
        for sel, u2 in zip(po["selectors"], po["u2"]):
            L.append(f"- selector: `{json.dumps(sel, ensure_ascii=False)}`  (u2: `{u2}`)")
        if po["target"]:
            L.append(f"- จุดกด: rid=`{po['target']['rid'] or '-'}` bounds=`{po['target']['bounds']}`")
        for n in po["excluded"]:
            L.append(f"- ไม่นับเป็นปุ่ม: `{_md_escape(n['text'])}` rid=`{n['rid'] or '-'}`")
        L.append("")

    # --- per step
    for s in res["steps"]:
        L.append(f"## {s['name']}\n")
        m = s["meta"]
        if s["png"].exists():
            L.append(f"![{s['name']}]({rel(s['png'])})\n")
        L.append(f"package `{m.get('package')}` · activity `{m.get('activity')}` · "
                 f"dump {m.get('timing_ms', {}).get('dump_hierarchy', '?')} ms\n")

        if s["buy_buttons"]:
            L.append("**ปุ่มที่เกี่ยวกับการซื้อ**\n")
            L.append("| label | attr | resource-id | bounds | clickable target |")
            L.append("|---|---|---|---|---|")
            for n, tgt in s["buy_buttons"]:
                t = f"`{tgt.rid or _short_cls(tgt.cls)}` `{tgt.bounds_str()}`" if tgt else "**ไม่มี clickable ancestor**"
                L.append(f"| {_md_escape(n.label)} | {n.label_attr} | `{n.rid or '-'}` | `{n.bounds_str()}` | {t} |")
            L.append("")
        if s["prices"]:
            L.append("**node ที่มีราคา**\n")
            L.append("| text | attr | resource-id | bounds | parse_price |")
            L.append("|---|---|---|---|---|")
            for n in s["prices"]:
                pp = parse_price(n.label)
                L.append(f"| {_md_escape(n.label)} | {n.label_attr} | `{n.rid or '-'}` | `{n.bounds_str()}` | "
                         f"{pp if pp is not None else 'None (กำกวม)'} |")
            L.append("")
        if s["keyword_hits"]:
            L.append("**node ที่ตรง keyword**\n")
            for n in s["keyword_hits"]:
                tgt = clickable_target(s["nodes"], n)
                L.append(f"- `{_md_escape(n.label)}` ({n.label_attr}) rid=`{n.rid or '-'}` `{n.bounds_str()}` "
                         f"→ clickable: {('`' + tgt.bounds_str() + '`') if tgt else 'none'}")
            L.append("")
        labeled = sorted([n for n in s["nodes"] if n.label], key=lambda n: (n.bounds[1], n.bounds[0]))
        L.append(f"<details><summary>ทุก node ที่มี text/desc ({len(labeled)})</summary>\n")
        L.append("| text | attr | resource-id | class | click | bounds |")
        L.append("|---|---|---|---|---|---|")
        for n in labeled[:200]:
            L.append(f"| {_md_escape(n.label, 40)} | {n.label_attr} | `{n.rid or '-'}` | {_short_cls(n.cls)} | "
                     f"{'✓' if n.clickable else ''} | `{n.bounds_str()}` |")
        L.append("\n</details>\n")
    return "\n".join(L) + "\n"


def _card_presence_json(res: dict[str, Any]) -> dict[str, Any]:
    """Known detector wins; if it does not validate the result is NOT_FOUND (no fallback to the auto pick)."""
    cd = res.get("card_detector")
    if cd is not None:
        if cd["status"] != "FOUND":
            return {"status": cd["status"], "reason": cd["reason"], "selector": None, "tap_point": None}
        t = cd["tap"]
        return {"status": "FOUND", "source": "known", "selector": cd["selector"], "detector_tap": False,
                "tap_point": {"x": t["x"], "y": t["y"], "screen": t["screen"]},
                "zone_y": cd["selector"]["zone"],
                "no_tap_rects": [r["rect"] for r in t["no_tap_rects"]]}
    cp = res.get("card_presence") or {}
    if cp.get("chosen"):
        return {"status": "FOUND", "source": "auto", "selector": cp["chosen"]["selector"],
                "tap_bounds": cp["chosen"]["bounds"]}
    return {"status": cp.get("status", "NO_DATA"), "reason": cp.get("reason"), "selector": None, "tap_point": None}


def selectors_json(res: dict[str, Any]) -> dict[str, Any]:
    """Machine-readable output consumed by the bots (Task 3/4/5)."""
    ct = res["checkout_total"]
    po = res.get("place_order")
    cz = res.get("card_zone")
    ca = res.get("checkout_activity") or {}
    return {
        "capture_dir": res["capture_dir"],
        "checkout_activity": {"contains": ca.get("want"), "verified": ca.get("ok")},
        "checkout_total": (ct["primary"] if ct and ct["status"] == "FOUND" else None),
        "checkout_total_status": (ct["status"] if ct else "NO_CHECKOUT_STEP"),
        "checkout_total_reason": (ct["reason"] if ct else None),
        "checkout_total_cross_checks": (ct["cross_checks"] if ct and ct["status"] == "FOUND" else []),
        "checkout_total_forbidden_rids": (ct["forbidden_rids"] if ct else []),
        "place_order": ({"selectors": po["selectors"], "target": po["target"]}
                        if po and po["status"] == "FOUND" else None),
        "place_order_status": (po["status"] if po else "NO_CHECKOUT_STEP"),
        "card_zone": ({"step": res.get("card_step"), "y": cz["y"], "screen_h": cz["screen_h"],
                       "labeled": cz["labeled"], "with_rid": cz["with_rid"], "clickable": cz["clickable"],
                       "rids": cz["rids"], "plan": cz["plan"], "exclude_rids": cz["exclude_rids"],
                       "chat_excluded": len(cz["chat"])} if cz else None),
        "card_tap_policy": res.get("card_tap_policy"),
        "card_presence": _card_presence_json(res),
        "live_activity": res.get("live_activity"),
        "detail_activity": res.get("detail_activity"),
        "detail_title": (res["detail_title"]["selector"] if res.get("detail_title") and
                         res["detail_title"]["status"] == "FOUND" else None),
        "detail_buy": ({"selectors": res["detail_buy"]["selectors"], "target": res["detail_buy"]["target"]}
                       if res.get("detail_buy") and res["detail_buy"]["status"] == "FOUND" else None),
        "checkout_title": (res["checkout_title"]["selector"] if res.get("checkout_title") and
                           res["checkout_title"]["status"] == "FOUND" else None),
        "title_forbidden_rids": res.get("title_forbidden_rids", []),
        "variant": ({"marker": res["variant"]["marker"], "confirm": res["variant"]["confirm"]["selectors"],
                     "groups": [{"option": g["option"]} for g in res["variant"]["groups"]]}
                    if res.get("variant") and res["variant"]["status"] == "FOUND" else None),
        "variant_status": (res["variant"]["status"] if res.get("variant") else "NO_DATA"),
        "buy_buttons": {
            s["name"]: [{"label": n.label, "attr": n.label_attr, "rid": n.rid, "bounds": n.bounds_str(),
                         "click_bounds": t.bounds_str() if t else None, "click_rid": t.rid if t else None}
                        for n, t in s["buy_buttons"]]
            for s in res["steps"]
        },
        "readability": {s["name"]: s["readability"]["level"] for s in res["steps"]},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture_dir", type=Path)
    ap.add_argument("--keyword", action="append", default=[], help="product title words to locate (repeatable)")
    ap.add_argument("--checkout-step", help="step name of the checkout screen (default: *checkout* or by activity)")
    ap.add_argument("--known", type=Path, default=KNOWN_PATH, help="hand-confirmed selectors (default: %(default)s)")
    ap.add_argument("--no-known", action="store_true", help="ignore known_selectors.json (heuristics only)")
    ap.add_argument("--card-step", help="step with the pinned card (default from known_selectors.json or 02_card)")
    ap.add_argument("--card-zone", nargs=2, type=int, metavar=("Y0", "Y1"), help="pinned-card zone in px")
    ap.add_argument("--out", type=Path, default=ROOT / "flow.md")
    args = ap.parse_args(argv)

    known = None if args.no_known else load_known(args.known)
    res = analyze(args.capture_dir, args.keyword, args.checkout_step, known,
                  tuple(args.card_zone) if args.card_zone else None, args.card_step)
    args.out.write_text(render_md(res, args.out), encoding="utf-8")
    sel_path = args.out.with_name("selectors.json")
    sel_path.write_text(json.dumps(selectors_json(res), ensure_ascii=False, indent=2), encoding="utf-8")
    ct, po, cz, ca = res["checkout_total"], res["place_order"], res["card_zone"], res["checkout_activity"]
    print(f"wrote {args.out} and {sel_path}")
    print(f"checkout activity: {ca['got']} -> {'OK' if ca['ok'] else 'MISMATCH' if ca['want'] else 'n/a'}")
    print(f"checkout total:    {ct['status'] + ' — ' + ct['reason'] if ct else 'NO CHECKOUT STEP'}")
    print(f"place order:       {po['status'] + ' — ' + po['reason'] if po else 'NO CHECKOUT STEP'}")
    print(f"card zone:         {cz['verdict'] if cz else 'skipped'}")
    for key, name in (("detail_title", "detail title"), ("detail_buy", "detail buy"), ("checkout_title", "checkout title")):
        r = res.get(key)
        print(f"{name + ':':<19}{r['status'] + (' — ' + r['reason'] if r['status'] != 'FOUND' and r.get('reason') else '') if r else 'NO STEP'}")
    v = res.get("variant")
    print(f"variant:           {v['status'] + ' — ' + v['reason'] if v else 'NO STEP (03b_variant)'}")
    cp = res["card_presence"]
    print(f"card presence:     {cp['status']} — {cp['reason']} (auto, reference only)" if res.get("card_detector")
          else f"card presence:     {cp['status']} — {cp['reason']}")
    cd = res.get("card_detector")
    if cd:
        print(f"card detector:     {cd['status']} — {cd['reason']}")
        for name, rows in (("02_card", cd["detector_in_card"]), ("02b_no_card", cd["detector_in_no_card"])):
            for r in rows or [None]:
                print(f"  {cd['rid'].rsplit('/', 1)[-1]} in {name}: " + (f"{r['bounds']} {r['class'].rsplit('.', 1)[-1]} "
                      f"clickable={r['clickable']} visible={r['visible']}" if r else "absent"))
        if cd["tap"]:
            print(f"  tap ({cd['tap']['x']},{cd['tap']['y']}): {cd['tap']['check']}, chat under point: {cd['tap']['chat_under_point']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
