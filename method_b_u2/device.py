"""Device adapter: the only module that talks to uiautomator2.

Selector semantics match recon.analyze.resolve() for the kinds the bot uses
(resourceId, resourceId_in_zone, text_startswith, className). dump_hierarchy() is never called here
(too slow for the hot loop).

Extra keys the flow may add to a selector (bot-internal, not written by recon):
  "first": True     -> one objInfo RPC for the first match only (card watch loop)
  "within": rid     -> d(resourceId=rid).child(...) : only descendants of that node (no chat nodes)

Speed (measured on the vivo, uiautomator2 3.11.1): the server waits for the UI to be idle before
every UiSelector query and up to waitForSelectorTimeout for each instance of info_list. A live
stream is never idle, so queries took 0.6-8.5 s. FAST_CONFIG sets both waits to 0; the bot polls
by itself, so nothing relies on those waits.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

FAST_CONFIG = {"waitForIdleTimeout": 0, "waitForSelectorTimeout": 0}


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


def _info_list(q: Any) -> list[dict[str, Any]]:
    """All matches in one RPC (jsonrpc objInfoOfAllInstances).

    uiautomator2 3.x: `UiObject.info_list` is a METHOD (`q.info_list()`); some older releases exposed
    it as a property. Accept both, but only "not found" maps to [] — any other error (RPC, connection)
    is raised so it is logged and the bot stops instead of silently reading "no card / no title".
    """
    attr = q.info_list
    try:
        infos = attr() if callable(attr) else attr
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "UiObjectNotFoundError":
            return []
        raise
    if infos is None:
        return []
    if not isinstance(infos, list):
        raise TypeError(f"info_list returned {type(infos).__name__}, expected list")
    # an instance that vanished between the server's count and its fetch comes back as null
    # (chat nodes scroll away constantly on a live) -> skip it, it is no longer on screen
    return [i for i in infos if isinstance(i, dict)]


def _not_found(e: Exception) -> bool:
    return type(e).__name__ == "UiObjectNotFoundError"


def apply_config(d: Any, changes: dict[str, Any]) -> tuple[dict | None, dict | None, str]:
    """Read the uiautomator Configurator, apply `changes`, return (before, after, error).
    Only changes server-side wait timeouts — no input is sent to the phone."""
    try:
        before = d.jsonrpc.getConfigurator()
        new = {**before, **{k: v for k, v in changes.items() if k in before}}
        missing = [k for k in changes if k not in before]
        d.jsonrpc.setConfigurator(new)
        after = d.jsonrpc.getConfigurator()
        return before, after, (f"keys not supported: {missing}" if missing else "")
    except Exception as e:  # noqa: BLE001 — old server / mock: keep defaults, report it
        return None, None, f"{type(e).__name__}: {e}"


class U2Device:
    def __init__(self, d: Any, fast: bool = True):
        self.d = d
        # no artificial delays between actions
        d.settings["operation_delay"] = (0, 0)
        d.settings["wait_timeout"] = 1.0
        self.config_before = self.config_after = None
        self.config_error = "fast=False"
        if fast:
            self.config_before, self.config_after, self.config_error = apply_config(d, FAST_CONFIG)
        self.within_ok = True      # set False if the server rejects child() chains -> whole-screen fallback

    @staticmethod
    def _kw(sel: dict[str, Any]) -> dict[str, str]:
        by = sel["by"]
        if by in ("resourceId", "resourceId_in_zone"):
            return {"resourceId": sel["value"]}
        if by == "text_startswith":
            return {"textStartsWith": sel["value"]}
        if by == "className":
            return {"className": sel["value"]}
        raise ValueError(f"unsupported selector {by!r}")

    def find(self, sel: dict[str, Any]) -> list[Elem]:
        kw = self._kw(sel)
        within = sel.get("within")
        if within and self.within_ok:
            try:
                infos = _info_list(self.d(resourceId=within).child(**kw))
                return filter_elems(sel, [_elem(i) for i in infos])
            except Exception as e:  # noqa: BLE001
                if _not_found(e):
                    return []
                # Server cannot list a child chain: fall back to the whole screen. Callers always
                # post-filter by the container/chip bounds, so the result set is the same.
                self.within_ok = False
        q = self.d(**kw)
        if sel.get("first"):
            try:
                info = q.info
            except Exception as e:  # noqa: BLE001
                if _not_found(e):
                    return []
                raise
            return filter_elems(sel, [_elem(info)] if isinstance(info, dict) else [])
        infos = _info_list(q)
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
