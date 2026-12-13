"""Load recon/selectors.json and refuse to start unless everything the bot needs is there.

The bot never guesses a selector: a missing / NOT_FOUND entry stops it before it touches
the phone. The place-order button is deliberately NOT loaded — Task 3 is dry-run only, so
there is no code path that could tap it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "recon" / "selectors.json"

SUPPORTED = {"resourceId", "resourceId_in_zone", "text_startswith"}
TEXT_NODES = {"by": "className", "value": "android.widget.TextView"}


class SelectorError(ValueError):
    pass


@dataclass(frozen=True)
class CardSpec:
    detector: dict[str, Any]
    tap_x: int
    tap_y: int
    screen: tuple[int, int]
    zone_y: tuple[int, int]
    no_tap_rects: tuple[tuple[int, int, int, int], ...]


@dataclass(frozen=True)
class TotalSpec:
    value: dict[str, Any]
    label: dict[str, Any]           # {"by","value","startswith","not_startswith"}
    forbidden_rids: tuple[str, ...]


@dataclass(frozen=True)
class VariantSpec:
    marker: dict[str, Any]
    confirm: tuple[dict[str, Any], ...]
    groups: tuple[dict[str, Any], ...]   # option selectors, top to bottom


@dataclass(frozen=True)
class BotSelectors:
    card: CardSpec
    live_activity: str
    detail_title: dict[str, Any]
    detail_buy: tuple[dict[str, Any], ...]
    checkout_activity: str
    checkout_title: dict[str, Any]
    total: TotalSpec
    variant: VariantSpec | None


def _check_sel(name: str, sel: Any) -> dict[str, Any]:
    if not isinstance(sel, dict) or sel.get("by") not in SUPPORTED:
        raise SelectorError(f"{name}: unsupported selector {sel!r} (supported: {sorted(SUPPORTED)})")
    return sel


def _check_title(name: str, sel: Any, forbidden: set[str], container_ok: bool = False) -> dict[str, Any]:
    """Title selectors: a resource-id (never a forbidden one such as the shop name), or — detail page
    only — keyword_in_container (>=1 TextView with a keyword inside the container)."""
    if container_ok and isinstance(sel, dict) and sel.get("by") == "keyword_in_container":
        if not sel.get("container") or not sel.get("class"):
            raise SelectorError(f"{name}: keyword_in_container needs container + class")
        return sel
    sel = _check_sel(name, sel)
    if sel.get("value") in forbidden:
        raise SelectorError(f"{name} ชี้ไปที่ rid ต้องห้าม {sel['value']} (เช่น ชื่อร้าน)")
    return sel


def parse_selectors(raw: dict[str, Any]) -> BotSelectors:
    missing: list[str] = []

    cp = raw.get("card_presence") or {}
    if cp.get("status") != "FOUND" or not cp.get("selector") or not cp.get("tap_point"):
        missing.append("card_presence (j8y detector + tap_point) — รัน recon.analyze ให้ card detector = FOUND")
    elif cp.get("detector_tap") is not False:
        missing.append("card_presence.detector_tap ต้องเป็น false (ห้ามกดที่ตัวตรวจ)")

    ct = raw.get("checkout_total") or {}
    if not ct.get("selectors") or not ct.get("require_label"):
        missing.append("checkout_total (id/total_price + require_label)")
    for key, label in (("detail_title", "detail_title (ชื่อสินค้าหน้ารายละเอียด — ใช้ --keyword ตอน analyze)"),
                       ("checkout_title", "checkout_title (ชื่อสินค้าที่ checkout — ใช้ --keyword ตอน analyze)"),
                       ("detail_buy", "detail_buy (ปุ่ม ซื้อเลย)"),
                       ("live_activity", "live_activity"),
                       ):
        if not raw.get(key):
            missing.append(label)
    if not (raw.get("checkout_activity") or {}).get("contains"):
        missing.append("checkout_activity.contains (OrderSubmitActivity)")
    if missing:
        raise SelectorError("selectors.json ยังไม่พร้อม:\n  - " + "\n  - ".join(missing))

    tp = cp["tap_point"]
    card = CardSpec(
        detector=_check_sel("card_presence.selector", cp["selector"]),
        tap_x=int(tp["x"]), tap_y=int(tp["y"]), screen=tuple(tp["screen"]),
        zone_y=tuple(cp["zone_y"]), no_tap_rects=tuple(tuple(r) for r in cp.get("no_tap_rects", [])))

    forbidden = tuple(raw.get("checkout_total_forbidden_rids", []))
    forbidden_titles = set(raw.get("title_forbidden_rids", []))
    val = _check_sel("checkout_total.selectors[0]", ct["selectors"][0])
    if val.get("value") in forbidden:
        raise SelectorError(f"checkout_total ชี้ไปที่ rid ต้องห้าม {val['value']}")
    label = _check_sel("checkout_total.require_label", ct["require_label"])

    v = raw.get("variant")
    variant = None
    if v:
        variant = VariantSpec(marker=_check_sel("variant.marker", v["marker"]),
                              confirm=tuple(_check_sel("variant.confirm", s) for s in v["confirm"]),
                              groups=tuple(_check_sel("variant.groups", g["option"]) for g in v["groups"]))

    return BotSelectors(
        card=card,
        live_activity=raw["live_activity"],
        detail_title=_check_title("detail_title", raw["detail_title"], forbidden_titles, container_ok=True),
        detail_buy=tuple(_check_sel("detail_buy", s) for s in raw["detail_buy"]["selectors"]),
        checkout_activity=raw["checkout_activity"]["contains"],
        checkout_title=_check_title("checkout_title", raw["checkout_title"], forbidden_titles),
        total=TotalSpec(value=val, label=label, forbidden_rids=forbidden),
        variant=variant,
    )


def load_selectors(path: str | Path | None = None) -> BotSelectors:
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        raise SelectorError(f"ไม่มี {p} — รัน python -m recon.analyze ก่อน")
    return parse_selectors(json.loads(p.read_text(encoding="utf-8")))
