"""Phase 0 recon analysis: read captures and write recon/flow.md + recon/selectors.json.

    python -m recon.analyze recon/captures/<run>            # writes recon/flow.md
    python -m recon.analyze <dir> --keyword "ชื่อสินค้า"      # also locate product title nodes

Rules (CLAUDE.md): never guess. The checkout total selector is reported only if
exactly one unambiguous price node is tied to a "total" label and the selector
re-resolves to that single node. Otherwise the report says NOT FOUND and lists
the evidence so a human can decide.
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

TIKTOK_PACKAGES = {"com.ss.android.ugc.trill", "com.zhiliaoapp.musically", "com.ss.android.ugc.aweme"}

BUY_WORDS = ["ซื้อเลย", "ซื้อ", "สั่งซื้อ", "ชำระเงิน", "เพิ่มลงรถเข็น", "เพิ่มไปยังรถเข็น",
             "buy now", "buy", "place order", "checkout", "add to cart", "pay"]

# Priority order: the first ones are the most specific "amount to pay" labels.
TOTAL_LABELS = ["ยอดชำระทั้งหมด", "ยอดชำระเงินทั้งหมด", "ยอดรวมทั้งหมด", "รวมทั้งหมด", "ยอดชำระ",
                "total payment", "total"]

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s).casefold().strip()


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


def buy_buttons(nodes: list[Node]) -> list[tuple[Node, Node | None]]:
    out = []
    for n in nodes:
        if not n.label or len(n.label) > 30:
            continue
        f = _fold(n.label)
        if any(w in f for w in BUY_WORDS):
            out.append((n, clickable_target(nodes, n)))
    return out


def keyword_nodes(nodes: list[Node], keywords: list[str]) -> list[Node]:
    ks = [_fold(k) for k in keywords if k.strip()]
    return [n for n in nodes if n.label and any(k in _fold(n.label) for k in ks)]


def _total_label_of(n: Node) -> str | None:
    if not n.label:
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
    """Re-run a selector against a dump. Same semantics the bots must implement."""
    by = selector["by"]
    if by == "resourceId":
        return [n for n in nodes if n.rid == selector["value"]]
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
    raise ValueError(f"unknown selector {by!r}")


def _u2_expr(sel: dict[str, Any]) -> str:
    if sel["by"] == "resourceId":
        return f'd(resourceId="{sel["value"]}")'
    if sel["by"] == "label_inline":
        k = "textStartsWith" if sel["attr"] == "text" else "descriptionStartsWith"
        return f'd({k}="{sel["startswith"]}")'
    lab = sel["label"]
    k = "textStartsWith" if lab["attr"] == "text" else "descriptionStartsWith"
    return f'd({k}="{lab["startswith"]}")  -> price node on same row, right of label'


def find_checkout_total(nodes: list[Node]) -> dict[str, Any]:
    """Locate the single unambiguous 'amount to pay' node. Never guesses."""
    evidence: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []

    label_nodes = [(n, lab) for n in nodes if (lab := _total_label_of(n))]
    label_nodes.sort(key=lambda x: TOTAL_LABELS.index(x[1]))

    for L, lab in label_nodes:
        ev: dict[str, Any] = {"label_text": L.label, "label_attr": L.label_attr,
                              "label_rid": L.rid, "label_bounds": L.bounds_str()}
        inline = has_currency(L.label) and parse_prices(L.label)
        if inline:
            val = parse_price(L.label)
            cands = [L]
        else:
            cands = _dedupe_nested(nodes, [p for p in price_nodes(nodes)
                                           if p is not L and _same_row(L, p) and p.bounds[0] >= L.bounds[0]])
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
            label_unique = sum(1 for n in nodes if n.label_attr == L.label_attr and n.label.startswith(lab_prefix(L))) == 1
            if label_unique:
                if V is L:
                    sels.append({"by": "label_inline", "attr": L.label_attr, "startswith": lab_prefix(L)})
                else:
                    sels.append({"by": "label_row", "label": {"attr": L.label_attr, "startswith": lab_prefix(L)}})
            # self-check: every selector must resolve to exactly this node
            sels = [s for s in sels if [n.idx for n in resolve(s, nodes)] == [V.idx]]
            if not sels:
                ev["result"] = "value found but no selector resolves uniquely to it"
            else:
                ev["result"] = "ok"
                found.append({"label": lab, "value": val, "node": {"text": V.label, "attr": V.label_attr,
                              "rid": V.rid, "class": V.cls, "bounds": V.bounds_str()},
                              "selectors": sels, "u2": [_u2_expr(s) for s in sels]})
        evidence.append(ev)

    values = {f["value"] for f in found}
    if not label_nodes:
        status, why = "NOT_FOUND", "ไม่พบ label ยอดรวม (" + ", ".join(TOTAL_LABELS) + ") ใน UI tree"
    elif not found:
        status, why = "NOT_FOUND", "เจอ label แต่ไม่มีค่าราคาที่ไม่กำกวม — ดู evidence"
    elif len(values) > 1:
        status, why = "NOT_FOUND", f"label ต่างกันให้ราคาไม่ตรงกัน {sorted(values)} — ไม่รู้ว่าตัวไหนถูก"
    else:
        status, why = "FOUND", "เจอ node ยอดชำระที่ไม่กำกวม และ selector resolve กลับได้ node เดียว"
    return {"status": status, "reason": why,
            "primary": found[0] if status == "FOUND" else None,
            "cross_checks": found[1:] if status == "FOUND" else [],
            "evidence": evidence}


def lab_prefix(L: Node) -> str:
    """The label text without a trailing price, e.g. 'ยอดชำระทั้งหมด ฿9' -> 'ยอดชำระทั้งหมด'."""
    m = re.match(r"^(.*?)(\s*(฿|THB|\d).*)?$", L.label, re.IGNORECASE)
    return (m.group(1) if m else L.label).strip() or L.label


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


def load_steps(cap_dir: Path) -> list[dict[str, Any]]:
    steps = []
    for xml_path in sorted(cap_dir.glob("*.xml")):
        name = xml_path.stem
        meta_path = cap_dir / f"{name}.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        steps.append({"name": name, "xml": xml_path, "png": cap_dir / f"{name}.png", "meta": meta,
                      "nodes": parse_xml(xml_path.read_text(encoding="utf-8"))})
    return steps


def analyze(cap_dir: Path, keywords: list[str], checkout_step: str | None = None) -> dict[str, Any]:
    steps = load_steps(cap_dir)
    if not steps:
        raise SystemExit(f"no *.xml in {cap_dir}")
    co = None
    if checkout_step:
        co = next((s for s in steps if s["name"] == checkout_step), None)
    else:
        co = next((s for s in steps if "checkout" in s["name"]), None)
    result: dict[str, Any] = {"capture_dir": str(cap_dir), "steps": []}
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
    result["checkout_total"] = find_checkout_total(co["nodes"]) if co else None
    return result


def render_md(res: dict[str, Any], md_path: Path) -> str:
    rel = lambda p: Path(p).resolve().relative_to(md_path.parent.resolve()).as_posix() \
        if Path(p).resolve().is_relative_to(md_path.parent.resolve()) else str(p)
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
        L.append("ทุกขั้นอ่าน text จาก UI tree ได้ → วิธี A/B ใช้ text/resource-id ได้\n")

    L.append("## ยอดชำระทั้งหมด (checkout total)\n")
    ct = res["checkout_total"]
    if ct is None:
        L.append("**NOT FOUND** — ไม่มีไฟล์ขั้น checkout (ชื่อที่มีคำว่า `checkout`) ใน captures\n")
    else:
        L.append(f"ขั้น: `{res['checkout_step']}` — **{ct['status']}**: {ct['reason']}\n")
        if ct["primary"]:
            p = ct["primary"]
            L.append(f"- label: `{p['label']}` → ค่า **{p['value']}**")
            L.append(f"- node: {p['node']['attr']}=`{p['node']['text']}` rid=`{p['node']['rid'] or '-'}` "
                     f"class=`{_short_cls(p['node']['class'])}` bounds=`{p['node']['bounds']}`")
            for sel, u2 in zip(p["selectors"], p["u2"]):
                L.append(f"- selector: `{json.dumps(sel, ensure_ascii=False)}`  (u2: `{u2}`)")
            for c in ct["cross_checks"]:
                L.append(f"- cross-check: label `{c['label']}` ก็ได้ค่า {c['value']} ตรงกัน — "
                         f"`{json.dumps(c['selectors'][0], ensure_ascii=False)}`")
            L.append("")
        L.append("หมายเหตุ: XML ไม่มีข้อมูลขีดฆ่า (strikethrough) จึงแยกราคาเต็ม/ราคาลดจากรูปแบบตัวอักษรไม่ได้ — "
                 "ใช้ได้เฉพาะ node ที่ผูกกับ label ยอดรวมแบบไม่กำกวมเท่านั้น ถ้าไม่เจอ บอทต้อง abort (`price_unreadable`)\n")
        if ct["evidence"]:
            L.append("<details><summary>evidence</summary>\n")
            for ev in ct["evidence"]:
                L.append(f"- label `{_md_escape(ev['label_text'])}` ({ev['label_attr']}, rid=`{ev['label_rid'] or '-'}`, "
                         f"`{ev['label_bounds']}`) → {ev['result']}")
                for c in ev["candidates"]:
                    L.append(f"  - `{_md_escape(c['text'])}` rid=`{c['rid'] or '-'}` `{c['bounds']}` prices={c['prices']}")
            L.append("\n</details>\n")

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


def selectors_json(res: dict[str, Any]) -> dict[str, Any]:
    ct = res["checkout_total"]
    return {
        "capture_dir": res["capture_dir"],
        "checkout_total": (ct["primary"] if ct and ct["status"] == "FOUND" else None),
        "checkout_total_cross_checks": (ct["cross_checks"] if ct and ct["status"] == "FOUND" else []),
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
    ap.add_argument("--checkout-step", help="step name of the checkout screen (default: first *checkout*)")
    ap.add_argument("--out", type=Path, default=ROOT / "flow.md")
    args = ap.parse_args(argv)

    res = analyze(args.capture_dir, args.keyword, args.checkout_step)
    args.out.write_text(render_md(res, args.out), encoding="utf-8")
    sel_path = args.out.with_name("selectors.json")
    sel_path.write_text(json.dumps(selectors_json(res), ensure_ascii=False, indent=2), encoding="utf-8")
    ct = res["checkout_total"]
    print(f"wrote {args.out} and {sel_path}")
    print(f"checkout total: {ct['status'] if ct else 'NO CHECKOUT STEP'}" + (f" — {ct['reason']}" if ct else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
