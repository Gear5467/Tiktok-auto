"""Read-only self-check of U2Device against the real phone (uiautomator2 3.11.1).

    python -m method_b_u2.selfcheck                    # open the TikTok live first
    python -m method_b_u2.selfcheck --repeat 10 --kill-test 15

Calls every U2Device method that only READS, times each call in ms and prints PASS / FAIL.
Methods that would touch the phone (click, tap, back) are SKIPPED and listed — this script never
taps, swipes, presses a key or sends input. The device is wrapped in ReadOnlyDevice, which raises
if anything but a read is attempted.

Find results depend on the screen that is open: on the live only the card selector is expected
to match (if a card is pinned); detail / checkout selectors returning 0 there is normal.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from method_b_u2.device import U2Device  # noqa: E402
from method_b_u2.selectors import DEFAULT_PATH, TEXT_NODES, SelectorError, parse_selectors  # noqa: E402

READ_METHODS = ("find", "activity", "screen_size", "screenshot")
SKIPPED = {
    "click": "กดที่ element (d.click) — แตะจอ",
    "tap": "กดตามพิกัด (d.click) — แตะจอ",
    "back": "กดปุ่ม back (d.press) — ส่ง key",
}


class ReadOnlyViolation(RuntimeError):
    pass


class ReadOnlyDevice:
    """Exposes only the read methods of U2Device; anything else raises."""

    def __init__(self, dev: U2Device):
        self._dev = dev

    def __getattr__(self, name: str) -> Any:
        if name in READ_METHODS:
            return getattr(self._dev, name)
        raise ReadOnlyViolation(f"selfcheck is read-only: {name}() refused")


@dataclass
class Result:
    name: str
    status: str                      # PASS / FAIL / SKIP
    ms: list[float] = field(default_factory=list)
    info: str = ""

    def line(self) -> str:
        t = ""
        if self.ms:
            t = f"{statistics.median(self.ms):7.1f} ms med  {max(self.ms):7.1f} ms max  (n={len(self.ms)})"
        return f"{self.status:4}  {self.name:46} {t:44} {self.info}"


def timed(fn: Callable[[], Any], repeat: int) -> tuple[Any, list[float]]:
    out, ms = None, []
    for _ in range(max(1, repeat)):
        t0 = time.perf_counter()
        out = fn()
        ms.append((time.perf_counter() - t0) * 1000)
    return out, ms


def check(results: list[Result], name: str, fn: Callable[[], Any], repeat: int,
          describe: Callable[[Any], str] = repr) -> Any:
    try:
        out, ms = timed(fn, repeat)
    except ReadOnlyViolation:
        raise
    except Exception as e:  # noqa: BLE001 — report every failure, keep checking the rest
        results.append(Result(name, "FAIL", info=f"{type(e).__name__}: {e}"))
        return None
    results.append(Result(name, "PASS", ms, describe(out)))
    return out


def selectors_to_probe(raw: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every selector in selectors.json the bot may query (read-only lookups)."""
    out: list[tuple[str, dict[str, Any]]] = []
    cp = raw.get("card_presence") or {}
    if cp.get("selector"):
        out.append(("card_presence (j8y, ตรวจเท่านั้น)", cp["selector"]))
    dt = raw.get("detail_title") or {}
    if dt.get("by") == "keyword_in_container":
        out.append(("detail_title container", {"by": "resourceId", "value": dt["container"]}))
        out.append(("detail_title TextViews", {"by": "className", "value": dt["class"]}))
    elif dt:
        out.append(("detail_title", dt))
    for i, s in enumerate((raw.get("detail_buy") or {}).get("selectors", [])):
        out.append((f"detail_buy[{i}]", s))
    if raw.get("checkout_title"):
        out.append(("checkout_title (taj)", raw["checkout_title"]))
    ct = raw.get("checkout_total") or {}
    for i, s in enumerate(ct.get("selectors", [])):
        out.append((f"checkout_total[{i}]", s))
    if ct.get("require_label"):
        lab = ct["require_label"]
        out.append(("checkout_total require_label", {"by": lab["by"], "value": lab["value"]}))
    v = raw.get("variant") or {}
    if v.get("marker"):
        out.append(("variant marker", v["marker"]))
    for i, s in enumerate(v.get("confirm", [])):
        out.append((f"variant confirm[{i}]", s))
    for i, g in enumerate(v.get("groups", [])):
        out.append((f"variant group[{i}] option", g["option"]))
    out.append(("TextView (variant labels)", TEXT_NODES))
    return out


def _fmt_elems(elems: list[Any]) -> str:
    if not elems:
        return "0 match"
    e = elems[0]
    txt = (e.text[:24] + "…") if len(e.text) > 24 else e.text
    return f"{len(elems)} match, first {list(e.bounds)} {txt!r}"


def run_checks(d: Any, raw: dict[str, Any], repeat: int = 5, shot_dir: Path | None = None) -> list[Result]:
    """d: a connected uiautomator2 device (or a stand-in with the same API)."""
    results: list[Result] = []
    u = check(results, "U2Device(d) (settings only)", lambda: U2Device(d), 1,
              lambda _: "operation_delay=(0,0) wait_timeout=1.0")
    if u is None:
        return results
    dev = ReadOnlyDevice(u)

    check(results, "screen_size()", dev.screen_size, repeat)
    check(results, "activity()", dev.activity, repeat)

    try:
        parse_selectors(raw)
        results.append(Result("parse_selectors(selectors.json)", "PASS", info="bot พร้อมเริ่ม"))
    except SelectorError as e:
        results.append(Result("parse_selectors(selectors.json)", "FAIL", info=str(e).replace("\n", " ")))

    for name, sel in selectors_to_probe(raw):
        check(results, f"find {name}", lambda s=sel: dev.find(s), repeat, _fmt_elems)

    if shot_dir is not None:
        shot_dir.mkdir(parents=True, exist_ok=True)
        path = shot_dir / f"selfcheck_{time.strftime('%Y%m%d-%H%M%S')}.png"
        check(results, "screenshot()", lambda: dev.screenshot(str(path)), 1, lambda _: str(path))

    for m, why in SKIPPED.items():
        results.append(Result(f"{m}()", "SKIP", info=f"ข้าม: {why}"))
    return results


def kill_test(serial: str | None, seconds: float) -> Result:
    """Waits for the user to press volume-down (read-only: only listens to `adb shell getevent -l`)."""
    from method_b_u2.killswitch import PhoneVolumeKill
    ev = threading.Event()
    ph = PhoneVolumeKill(ev, serial)
    if not ph.start():
        return Result("kill switch volume-down", "FAIL", info="เปิด adb getevent ไม่ได้")
    print(f"\n>>> กดปุ่ม volume down บนมือถือ 1 ครั้งภายใน {seconds:.0f} วินาที ...", flush=True)
    t0 = time.perf_counter()
    try:
        got = ev.wait(seconds)
    finally:
        ph.stop()
    if got:
        return Result("kill switch volume-down", "PASS", [(time.perf_counter() - t0) * 1000], "ตรวจจับได้")
    return Result("kill switch volume-down", "FAIL", info=f"ไม่เห็น KEY_VOLUMEDOWN DOWN ใน {seconds:.0f} วินาที")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial", default=None)
    ap.add_argument("--selectors", type=Path, default=DEFAULT_PATH)
    ap.add_argument("--repeat", type=int, default=5, help="calls per method for timing (default 5)")
    ap.add_argument("--no-screenshot", action="store_true", help="skip screenshot (it may show address/phone)")
    ap.add_argument("--kill-test", type=float, default=0, metavar="SEC",
                    help="also wait SEC seconds for a volume-down press (default: off)")
    args = ap.parse_args(argv)

    raw: dict[str, Any] = {}
    if args.selectors.exists():
        raw = json.loads(args.selectors.read_text(encoding="utf-8"))
    else:
        print(f"warning: ไม่มี {args.selectors} — ตรวจเฉพาะ method ที่ไม่ต้องใช้ selector")

    import uiautomator2 as u2
    print(f"uiautomator2 {getattr(u2, '__version__', '?')} · python {sys.version.split()[0]}")
    results: list[Result] = []
    d = check(results, "u2.connect()", lambda: u2.connect(args.serial), 1, lambda d: getattr(d, "serial", "?"))
    if d is not None:
        check(results, "d.info (warm-up)", lambda: d.info, 1,
              lambda i: f"{i.get('productName')} sdk={i.get('sdkInt')}")
        shot_dir = None if args.no_screenshot else ROOT / "logs"
        results += run_checks(d, raw, args.repeat, shot_dir)
        if args.kill_test > 0:
            results.append(kill_test(args.serial, args.kill_test))

    print()
    for r in results:
        print(r.line())
    fails = [r for r in results if r.status == "FAIL"]
    skips = [r.name for r in results if r.status == "SKIP"]
    print(f"\n{sum(r.status == 'PASS' for r in results)} pass · {len(fails)} fail · skipped: {', '.join(skips)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
