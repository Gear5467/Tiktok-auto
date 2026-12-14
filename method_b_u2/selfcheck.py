"""Read-only self-check of U2Device against the real phone (uiautomator2 3.11.1).

    python -m method_b_u2.selfcheck                    # open the TikTok live first
    python -m method_b_u2.selfcheck --repeat 10 --kill-test 15
    python -m method_b_u2.selfcheck --bench          # compare lookup strategies + screenshots (ms)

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

from method_b_u2.device import FAST_CONFIG, U2Device, apply_config  # noqa: E402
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
    if u.config_after is not None and not u.config_error:
        results.append(Result("uiautomator fast config", "PASS",
                              info=f"idle {u.config_before.get('waitForIdleTimeout')}→{u.config_after.get('waitForIdleTimeout')} ms, "
                                   f"selector {u.config_before.get('waitForSelectorTimeout')}→{u.config_after.get('waitForSelectorTimeout')} ms"))
    else:
        results.append(Result("uiautomator fast config", "FAIL", info=u.config_error or "?"))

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


# ---------------------------------------------------------------- --bench (read-only)

CARD_TARGET_MS = 300          # user's budget for one card poll
ADB_SCREENCAP = ["exec-out", "screencap", "-p"]   # read-only: prints the framebuffer as PNG


@dataclass
class Bench:
    name: str
    config: str
    ms: list[float] = field(default_factory=list)
    result: str = ""
    error: str = ""

    def line(self) -> str:
        if self.error:
            return f"  {self.name:40} {self.config:8} FAIL {self.error}"
        ms = sorted(self.ms)
        p90 = ms[min(len(ms) - 1, int(len(ms) * 0.9))]
        return (f"  {self.name:40} {self.config:8} {statistics.median(ms):8.1f} {p90:8.1f} {ms[-1]:8.1f}"
                f"  n={len(ms):<3} {self.result}")


def _bench(name: str, config: str, fn: Callable[[], Any], repeat: int, budget_s: float,
           describe: Callable[[Any], str] = lambda o: "") -> Bench:
    b = Bench(name, config)
    t_end = time.perf_counter() + budget_s
    out = None
    for _ in range(max(1, repeat)):
        t0 = time.perf_counter()
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "UiObjectNotFoundError":
                out = "not found"
            else:
                b.error = f"{type(e).__name__}: {e}"
                return b
        b.ms.append((time.perf_counter() - t0) * 1000)
        if time.perf_counter() > t_end:      # default config can take seconds per call: stop early
            break
    b.result = describe(out)
    return b


def _n(o: Any) -> str:
    if isinstance(o, list):
        return f"{sum(isinstance(i, dict) for i in o)} match" + (f" (+{sum(i is None for i in o)} null)" if None in o else "")
    if isinstance(o, dict):
        return "1 match"
    return str(o)


def bench_lookups(d: Any, raw: dict[str, Any], repeat: int, budget_s: float, config: str) -> list[Bench]:
    """Lookup strategies on whatever screen is open. Only reads (objInfo / count / exist / info list)."""
    out: list[Bench] = []
    card = ((raw.get("card_presence") or {}).get("selector") or {}).get("value")
    tv = TEXT_NODES["value"]
    if card:
        out += [
            _bench("card  info_list() (ทุก instance)", config, lambda: d(resourceId=card).info_list(), repeat, budget_s, _n),
            _bench("card  .info (objInfo ตัวแรก) [บอทใช้]", config, lambda: d(resourceId=card).info, repeat, budget_s, _n),
            _bench("card  .exists", config, lambda: bool(d(resourceId=card).exists), repeat, budget_s, str),
            _bench("card  .count", config, lambda: d(resourceId=card).count, repeat, budget_s, str),
        ]
    out.append(_bench("TextView ทั้งจอ info_list()", config, lambda: d(className=tv).info_list(), repeat, budget_s, _n))
    dt = raw.get("detail_title") or {}
    if dt.get("by") == "keyword_in_container":
        c = dt["container"]
        out.append(_bench("TextView ใน ga3 (child) [บอทใช้]", config,
                          lambda: d(resourceId=c).child(className=tv).info_list(), repeat, budget_s, _n))
    for i, g in enumerate((raw.get("variant") or {}).get("groups", [])):
        r = g["option"].get("value")
        out.append(_bench(f"TextView ใน option group[{i}] (child)", config,
                          lambda r=r: d(resourceId=r).child(className=tv).info_list(), repeat, budget_s, _n))
    out.append(_bench("activity() (dumpsys)", config, lambda: d.app_current().get("activity"), repeat, budget_s,
                      lambda a: str(a).rsplit(".", 1)[-1]))
    return out


def bench_screens(d: Any, repeat: int, budget_s: float, serial: str | None, adb: bool = True) -> list[Bench]:
    """Image route for the card (method C style): capture cost + crop of the card zone."""
    import subprocess
    out = [
        _bench("screenshot u2 jpeg q=30", "-", lambda: d.screenshot(quality=30), repeat, budget_s,
               lambda im: f"{getattr(im, 'size', '?')}"),
        _bench("screenshot u2 jpeg q=30 + crop โซนการ์ด", "-",
               lambda: d.screenshot(quality=30).crop((0, 2220, 1260, 2500)).resize((63, 14)).getextrema(),
               repeat, budget_s, lambda _: "crop+resize"),
        _bench("screenshot u2 png (lossless)", "-", lambda: d.screenshot(quality=None), repeat, budget_s,
               lambda im: f"{getattr(im, 'size', '?')}"),
    ]
    if adb:
        cmd = ["adb", *(["-s", serial] if serial else []), *ADB_SCREENCAP]
        out.append(_bench("adb exec-out screencap -p", "-",
                          lambda: len(subprocess.run(cmd, capture_output=True, timeout=10, check=True).stdout),
                          repeat, budget_s, lambda n: f"{n} bytes"))
    return out


def run_bench(d: Any, raw: dict[str, Any], repeat: int = 20, budget_s: float = 20.0,
              serial: str | None = None, adb: bool = True) -> tuple[list[Bench], list[str]]:
    notes: list[str] = []
    before, fast_after, err = apply_config(d, FAST_CONFIG)
    rows: list[Bench] = []
    if before is None:
        notes.append(f"Configurator อ่าน/ตั้งไม่ได้ ({err}) — วัดเฉพาะค่าปัจจุบัน")
        rows += bench_lookups(d, raw, repeat, budget_s, "current")
    else:
        notes.append(f"Configurator เดิม: idle={before.get('waitForIdleTimeout')} ms "
                     f"selector={before.get('waitForSelectorTimeout')} ms → fast: idle=0 selector=0")
        rows += bench_lookups(d, raw, repeat, budget_s, "fast")
        apply_config(d, before)                        # default = what the server had
        rows += bench_lookups(d, raw, min(repeat, 5), budget_s, "default")
        apply_config(d, before)                        # leave the server as we found it
    rows += bench_screens(d, repeat, budget_s, serial, adb)

    card = [r for r in rows if r.name.startswith("card  .info") and r.config in ("fast", "current") and r.ms]
    if card:
        med = statistics.median(card[0].ms)
        if med <= CARD_TARGET_MS:
            notes.append(f"การ์ด (.info, fast) ค่ากลาง {med:.0f} ms ≤ {CARD_TARGET_MS} ms → ใช้ u2 ต่อได้")
        else:
            notes.append(f"การ์ด (.info, fast) ค่ากลาง {med:.0f} ms > {CARD_TARGET_MS} ms → เสนอเฝ้าการ์ดด้วยภาพ "
                         f"(ดูเวลา screenshot ด้านล่าง / scrcpy ของวิธี C)")
    return rows, notes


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
    ap.add_argument("--bench", action="store_true",
                    help="compare lookup strategies (fast vs default uiautomator config) and screenshot routes")
    ap.add_argument("--budget", type=float, default=20.0, help="--bench: max seconds per case (default 20)")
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
        if args.bench:
            rows, notes = run_bench(d, raw, max(args.repeat, 20), args.budget, args.serial)
            act = d.app_current().get("activity", "?")
            print(f"\nBENCH บนจอ: {act}   (ms: ค่ากลาง / p90 / สูงสุด)")
            print(f"  {'วิธี':40} {'config':8} {'med':>8} {'p90':>8} {'max':>8}")
            for r in rows:
                print(r.line())
            print()
            for n in notes:
                print("• " + n)
            return 1 if any(r.error for r in rows) else 0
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
