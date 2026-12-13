"""Device adapter: the only module that talks to uiautomator2.

Selector semantics match recon.analyze.resolve() for the kinds the bot uses
(resourceId, resourceId_in_zone, text_startswith, className). One `info_list` RPC per lookup;
dump_hierarchy() is never called here (too slow for the hot loop).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Elem:
    text: str
    bounds: tuple[int, int, int, int]
    rid: str = ""
    enabled: bool = True
    selected: bool = False
    clickable: bool = False

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bounds
        return (l + r) // 2, (t + b) // 2

    @property
    def area(self) -> int:
        l, t, r, b = self.bounds
        return max(0, r - l) * max(0, b - t)


class Device(Protocol):
    def find(self, sel: dict[str, Any]) -> list[Elem]: ...
    def click(self, elem: Elem) -> None: ...
    def tap(self, x: int, y: int) -> None: ...
    def back(self) -> None: ...
    def activity(self) -> str: ...
    def screen_size(self) -> tuple[int, int]: ...
    def screenshot(self, path: str) -> None: ...


def filter_elems(sel: dict[str, Any], elems: list[Elem]) -> list[Elem]:
    """Post-filters that uiautomator selectors cannot express."""
    by = sel["by"]
    if by == "resourceId_in_zone":
        y0, y1 = sel["zone"]
        tb = sel.get("toolbar_y_min")
        return [e for e in elems if e.area >= sel.get("min_area", 1) and e.bounds[3] > y0 and e.bounds[1] < y1
                and (tb is None or e.bounds[1] < tb)]
    if by == "text_startswith":
        nots = sel.get("not", [])
        return [e for e in elems if e.text.startswith(sel["value"]) and not any(e.text.startswith(x) for x in nots)]
    return elems


def _elem(info: dict[str, Any]) -> Elem:
    b = info.get("bounds") or {}
    return Elem(text=info.get("text") or "",
                bounds=(int(b.get("left", 0)), int(b.get("top", 0)), int(b.get("right", 0)), int(b.get("bottom", 0))),
                rid=info.get("resourceName") or "",
                enabled=bool(info.get("enabled", True)),
                selected=bool(info.get("selected") or info.get("checked")),
                clickable=bool(info.get("clickable")))


class U2Device:
    def __init__(self, d: Any):
        self.d = d
        # no artificial delays between actions
        d.settings["operation_delay"] = (0, 0)
        d.settings["wait_timeout"] = 1.0

    def find(self, sel: dict[str, Any]) -> list[Elem]:
        by = sel["by"]
        if by in ("resourceId", "resourceId_in_zone"):
            q = self.d(resourceId=sel["value"])
        elif by == "text_startswith":
            q = self.d(textStartsWith=sel["value"])
        elif by == "className":
            q = self.d(className=sel["value"])
        else:
            raise ValueError(f"unsupported selector {by!r}")
        try:
            infos = q.info_list
        except Exception:  # noqa: BLE001 — uiautomator raises when nothing matches on some versions
            return []
        return filter_elems(sel, [_elem(i) for i in infos])

    def click(self, elem: Elem) -> None:
        x, y = elem.center
        self.d.click(x, y)

    def tap(self, x: int, y: int) -> None:
        self.d.click(x, y)

    def back(self) -> None:
        self.d.press("back")

    def activity(self) -> str:
        return self.d.app_current().get("activity") or ""

    def screen_size(self) -> tuple[int, int]:
        w, h = self.d.window_size()
        return int(w), int(h)

    def screenshot(self, path: str) -> None:
        self.d.screenshot(path)
