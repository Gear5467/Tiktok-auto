"""Method B flow (dry-run only in Task 3).

watch j8y -> tap card at tap_point (check_tap_point) -> detail: check_detail() -> tap ซื้อเลย
-> [option sheet: first selectable option per group -> confirm] -> checkout (OrderSubmitActivity)
-> read id/total_price (with require_label) -> check_order() -> dry-run: stop here.

Rejections (keyword / price / timeouts) press back to the live and keep watching;
kill switch / max orders / anything unexpected stops the bot. There is no code path
that taps the place-order button.
"""
from __future__ import annotations

import statistics
import threading
import time
from pathlib import Path
from typing import Any, Callable

from shared.config import Config
from shared.logger import EventLogger
from shared.price import has_currency, parse_price
from shared.safety import check_detail, check_order, check_tap_point, keyword_match

from .device import Device, Elem
from .selectors import TEXT_NODES, BotSelectors

UNAVAILABLE_WORDS = ("หมด", "out of stock", "sold out")

# outcomes of one attempt
RETRY = "retry"
STOP_REASONS = {"kill_switch", "max_orders_reached", "dry_run", "armed_not_supported", "lost_navigation",
                "tap_point_refused", "max_attempts"}


class Killed(Exception):
    pass


class Sniper:
    def __init__(self, cfg: Config, sel: BotSelectors, dev: Device, log: EventLogger, kill: threading.Event,
                 shot_dir: str | Path | None = None, max_attempts: int = 0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        if cfg.armed:
            # Task 3 is dry-run only: refuse instead of silently ignoring --arm.
            raise ValueError("method B is dry-run only in Task 3 — --arm is not supported yet")
        self.cfg, self.sel, self.dev, self.log, self.kill = cfg, sel, dev, log, kill
        self.shot_dir = Path(shot_dir) if shot_dir else log.path.with_suffix("")
        self.max_attempts = max_attempts
        self.clock, self.sleep = clock, sleep
        self.poll = cfg.poll_interval_ms / 1000
        self.orders_done = 0          # never increases: no order is ever placed in dry-run
        self.attempts = 0
        self.rtts: dict[str, list[float]] = {}
        self._need_rearm = False
        self._rearm_since = 0.0

    # ------------------------------------------------------------ helpers
    def _guard(self) -> None:
        if self.kill.is_set():
            raise Killed()

    def _call(self, name: str, fn: Callable, *args) -> tuple[Any, float]:
        t0 = time.perf_counter()
        out = fn(*args)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        self.rtts.setdefault(name, []).append(ms)
        return out, ms

    def _find(self, sel: dict[str, Any]) -> list[Elem]:
        return self._call("find", self.dev.find, sel)[0]

    def _find_one(self, sels) -> Elem | None:
        """First selector that resolves to exactly one element."""
        for s in sels:
            es = self._find(s)
            if len(es) == 1:
                return es[0]
        return None

    def _wait(self, pred: Callable[[], Any], timeout_ms: int | None = None) -> Any:
        deadline = self.clock() + (timeout_ms if timeout_ms is not None else self.cfg.step_timeout_ms) / 1000
        while True:
            self._guard()
            r = pred()
            if r:
                return r
            if self.clock() >= deadline:
                return None
            self.sleep(self.poll)

    def _activity(self) -> str:
        return self._call("activity", self.dev.activity)[0]

    def _on_checkout(self) -> bool:
        return self.sel.checkout_activity in self._activity()

    def _on_live(self) -> bool:
        return self._activity() == self.sel.live_activity

    def _card_present(self) -> bool:
        # hot loop: one objInfo RPC (first match) instead of info_list over all instances.
        # recon verified j8y is unique; if the first match were outside the zone we read "no card" (no tap).
        return bool(self._find({**self.sel.card.detector, "first": True}))

    # ------------------------------------------------------------ navigation
    def back_to_live(self, why: str) -> str:
        """Press back until the live activity is in front. Never presses back on the live itself."""
        for i in range(5):
            self._guard()
            if self._on_live():
                self._need_rearm, self._rearm_since = True, self.clock()
                return RETRY
            _, ms = self._call("back", self.dev.back)
            self.log.log("back", why=why, n=i + 1, rtt_ms=ms)
            self._wait(self._on_live, 1500)
        if self._on_live():
            self._need_rearm, self._rearm_since = True, self.clock()
            return RETRY
        self.log.log("error", where="back_to_live", activity=self._activity())
        return "lost_navigation"

    # ------------------------------------------------------------ steps
    def wait_for_card(self) -> None:
        """Block until a card is pinned. After a rejected attempt, wait for the card to go
        away (or retap_cooldown_ms) so the same wrong product is not tapped in a loop."""
        cooldown = self.cfg.retap_cooldown_ms / 1000
        while True:
            self._guard()
            present = self._card_present()
            if self._need_rearm:
                if not present or self.clock() - self._rearm_since >= cooldown:
                    self._need_rearm = False
            elif present:
                return
            self.sleep(self.poll)

    def attempt(self) -> str:
        c = self.sel.card
        self.log.log("card_seen", detector=c.detector["value"])

        dec = check_tap_point(c.tap_x, c.tap_y, screen=self.dev.screen_size(), expected_screen=c.screen,
                              zone_y=c.zone_y, no_tap_rects=c.no_tap_rects)
        if not dec.ok:
            self.log.log("aborted", step="tap_card", reason=dec.reason)
            return "tap_point_refused"
        self._guard()
        _, ms = self._call("tap", self.dev.tap, c.tap_x, c.tap_y)
        t_card = self.log.log("tap_card", x=c.tap_x, y=c.tap_y, rtt_ms=ms)["ts_ms"]

        # ---- detail page
        title = self._wait(lambda: self._detail_title()[1])
        texts: list[str] = []
        if not title:
            loaded, _, texts = self._detail_title()
            if not loaded:
                self.log.log("aborted", step="detail", reason="detail_timeout", activity=self._activity())
                return self.back_to_live("detail_timeout")
            title = ""          # page is there but no title with a keyword -> check_detail rejects
        self.log.log("detail_seen", title=title, since_tap_card_ms=self._since(t_card),
                     **({"texts_in_container": texts[:8]} if texts else {}))
        dec = check_detail(self.cfg, title=title, orders_done=self.orders_done, killed=self.kill.is_set())
        if not dec.ok:
            self.log.log("detail_rejected", reason=dec.reason, title=title)
            if dec.reason.split(" ")[0] in STOP_REASONS:
                return dec.reason.split(" ")[0]
            return self.back_to_live(dec.reason)

        buy = self._find_one(self.sel.detail_buy)
        if not buy:
            self.log.log("aborted", step="detail", reason="buy_button_not_found")
            return self.back_to_live("buy_button_not_found")
        self._guard()
        _, ms = self._call("click", self.dev.click, buy)
        self.log.log("tap_buy", text=buy.text, rtt_ms=ms)

        # ---- option sheet or checkout
        def sheet_or_checkout():
            if self._on_checkout():
                return "checkout"
            if self.sel.variant and self._find(self.sel.variant.marker):
                return "variant"
            return None

        where = self._wait(sheet_or_checkout)
        if where == "variant":
            r = self.choose_variant()
            if r != "ok":
                self.log.log("aborted", step="variant", reason=r)
                return self.back_to_live(r)
            where = "checkout" if self._wait(self._on_checkout) else None
        if where != "checkout":
            self.log.log("aborted", step="after_buy", reason="checkout_timeout", activity=self._activity())
            return self.back_to_live("checkout_timeout")

        return self.at_checkout(t_card)

    def _detail_title(self) -> tuple[bool, str | None, list[str]]:
        """(page loaded, title to check, texts seen).

        resourceId selector: the node's text.
        keyword_in_container: TextViews whose centre is inside the single container (shop-name rids
        excluded); the title is the first one containing a keyword (>=1 hit = pass, per user decision).
        """
        sel = self.sel.detail_title
        if sel["by"] != "keyword_in_container":
            el = self._find_one([sel])
            return (el is not None, el.text if el else None, [])
        conts = self._find({"by": "resourceId", "value": sel["container"]})
        if len(conts) != 1:
            return False, None, []
        l, t, r, b = conts[0].bounds
        ex = set(sel.get("exclude_rids", []))
        # descendants of the container only (chat is outside it); still filtered by centre like recon
        inside = [e for e in self._find({"by": "className", "value": sel["class"], "within": sel["container"]})
                  if e.text and e.rid not in ex and l <= e.center[0] < r and t <= e.center[1] < b]
        if not inside:
            return False, None, []
        hit = next((e.text for e in inside if keyword_match(e.text, self.cfg.keywords)), None)
        return True, hit, [e.text for e in inside]

    def choose_variant(self) -> str:
        v = self.sel.variant
        assert v is not None
        self.log.log("info", what="variant_sheet")
        def texts_for(gsel: dict[str, Any]) -> list[Elem]:
            # chip labels live in child TextViews: list only the descendants of this group's options
            # (whole screen incl. chat took 2.4 s on the vivo)
            if gsel["by"] in ("resourceId", "resourceId_in_zone"):
                return self._find({**TEXT_NODES, "within": gsel["value"]})
            return self._find(TEXT_NODES)

        texts: list[Elem] = []

        def label(e: Elem) -> str:
            inside = [t.text for t in texts if t.text and e.bounds[0] <= t.center[0] < e.bounds[2]
                      and e.bounds[1] <= t.center[1] < e.bounds[3]]
            return " ".join(dict.fromkeys([e.text, *inside])).strip()

        for i, gsel in enumerate(v.groups):
            opts = sorted(self._find(gsel), key=lambda e: (e.bounds[1], e.bounds[0]))
            if not opts:
                return f"variant_group_{i}_missing"
            texts = texts_for(gsel)
            if any(e.selected for e in opts):
                self.log.log("info", what="variant_keep_selected", group=i)
                continue
            first = next((e for e in opts if e.enabled
                          and not any(w in label(e).lower() for w in UNAVAILABLE_WORDS)), None)
            if not first:
                return f"variant_group_{i}_unavailable"
            self._guard()
            _, ms = self._call("click", self.dev.click, first)
            self.log.log("info", what="variant_option", group=i, text=label(first), bounds=first.bounds, rtt_ms=ms)
        confirm = self._find_one(v.confirm)
        if not confirm:
            return "variant_confirm_not_found"
        self._guard()
        _, ms = self._call("click", self.dev.click, confirm)
        self.log.log("info", what="variant_confirm", text=confirm.text, rtt_ms=ms)
        return "ok"

    def read_total(self) -> tuple[float | None, str]:
        t = self.sel.total
        labels = self._find(t.label)
        if len(labels) != 1:
            return None, f"label_count_{len(labels)}"
        lt = labels[0].text
        if not lt.startswith(t.label.get("startswith", "")) or any(lt.startswith(x) for x in t.label.get("not_startswith", [])):
            return None, f"label_mismatch:{lt}"
        vals = self._find(t.value)
        if len(vals) != 1 or vals[0].rid in t.forbidden_rids:
            return None, f"total_count_{len(vals)}"
        text = vals[0].text
        if not has_currency(text):
            return None, f"no_currency:{text}"
        return parse_price(text), text

    def at_checkout(self, t_card: int) -> str:
        self.log.log("checkout_seen", activity=self._activity(), since_tap_card_ms=self._since(t_card))
        price, raw = self.read_total()
        self.log.log("price_read", price=price, raw=raw)
        title_el = self._find_one([self.sel.checkout_title])
        title = title_el.text if title_el else None

        shot = self.shot_dir / f"decision_{self.attempts:03d}.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._call("screenshot", self.dev.screenshot, str(shot))
            self.log.log("screenshot", path=str(shot), step="checkout_decision")
        except Exception as e:  # noqa: BLE001 — a failed screenshot must not unlock anything
            self.log.log("error", where="screenshot", error=repr(e))

        dec = check_order(self.cfg, price=price, title=title, orders_done=self.orders_done, killed=self.kill.is_set())
        if dec.ok:
            # unreachable while cfg.armed is refused in __init__; belt and braces
            self.log.log("aborted", step="checkout", reason="armed_not_supported")
            return "armed_not_supported"
        reason = dec.reason.split(" ")[0]
        self.log.log("aborted", step="checkout", reason=dec.reason, price=price, title=title)
        if reason in STOP_REASONS:
            return reason
        return self.back_to_live(dec.reason)

    def _since(self, ts_ms: int) -> int:
        return int(time.time() * 1000) - ts_ms

    # ------------------------------------------------------------ main loop
    def run(self) -> str:
        c = self.sel.card
        self.log.log("run_start", armed=False, keywords=list(self.cfg.keywords), max_price=self.cfg.max_price,
                     poll_interval_ms=self.cfg.poll_interval_ms, step_timeout_ms=self.cfg.step_timeout_ms)
        result = "unknown"
        try:
            pre = check_tap_point(c.tap_x, c.tap_y, screen=self.dev.screen_size(), expected_screen=c.screen,
                                  zone_y=c.zone_y, no_tap_rects=c.no_tap_rects)
            if not pre.ok:
                self.log.log("aborted", step="preflight", reason=pre.reason)
                result = "tap_point_refused"
                return result
            while True:
                if self.max_attempts and self.attempts >= self.max_attempts:
                    result = "max_attempts"
                    return result
                self.wait_for_card()
                self.attempts += 1
                out = self.attempt()
                if out != RETRY:
                    result = out
                    return result
        except Killed:
            self.log.log("aborted", reason="kill_switch")
            result = "kill_switch"
            return result
        finally:
            self.log.log("run_end", result=result, attempts=self.attempts, orders_done=self.orders_done,
                         rtt_ms={k: {"n": len(v), "p50": statistics.median(v), "max": max(v)}
                                 for k, v in self.rtts.items() if v})
