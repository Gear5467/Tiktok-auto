"""Method B (uiautomator2) — dry-run only.

    python -m method_b_u2.bot                      # uses config.yaml + recon/selectors.json
    python -m method_b_u2.bot --serial <adb serial> --max-attempts 10

Stops at the checkout screen. Kill switch: press q in this terminal, or volume-down on the phone.
"""
from __future__ import annotations

import argparse
import signal
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shared.config import ConfigError, load_config  # noqa: E402
from shared.logger import EventLogger  # noqa: E402

from method_b_u2.device import U2Device  # noqa: E402
from method_b_u2.flow import Sniper  # noqa: E402
from method_b_u2.killswitch import KeyboardKill, PhoneVolumeKill  # noqa: E402
from method_b_u2.selectors import SelectorError, load_selectors  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--selectors", type=Path, default=None, help="default: recon/selectors.json")
    ap.add_argument("--serial", default=None)
    ap.add_argument("--max-attempts", type=int, default=0, help="stop after N cards (0 = until checkout/kill)")
    ap.add_argument("--arm", action="store_true", help="NOT supported in Task 3 (dry-run only)")
    args = ap.parse_args(argv)

    if args.arm:
        print("--arm is not supported yet: method B is dry-run only (Task 3).", file=sys.stderr)
        return 2
    try:
        cfg = load_config(args.config, arm=False)
        sel = load_selectors(args.selectors)
    except (ConfigError, SelectorError) as e:
        print(f"cannot start: {e}", file=sys.stderr)
        return 2

    import uiautomator2 as u2

    print("connecting ...")
    d = u2.connect(args.serial)
    dev = U2Device(d)
    t0 = time.perf_counter()
    d.info  # warm-up: first RPC is slow
    print(f"warm-up {round((time.perf_counter() - t0) * 1000)} ms, screen {dev.screen_size()}, "
          f"activity {dev.activity()}")
    print(f"uiautomator config: {dev.config_after or dev.config_error}")

    kill = threading.Event()
    log = EventLogger("method_b")
    kb = KeyboardKill(kill, on_kill=lambda src: log.log("info", what="kill", source=src))
    ph = PhoneVolumeKill(kill, args.serial, on_kill=lambda src: log.log("info", what="kill", source=src))
    signal.signal(signal.SIGINT, lambda *_: kill.set())
    kb_ok, ph_ok = kb.start(), ph.start()
    log.log("info", what="kill_switch", keyboard=kb_ok, phone_volume=ph_ok)
    log.log("info", what="u2_config", before=dev.config_before, after=dev.config_after, error=dev.config_error)
    if not kb_ok and not ph_ok:
        print("no kill switch available (no terminal and no adb) — refusing to run", file=sys.stderr)
        log.close()
        return 2
    print(f"DRY-RUN · keywords={list(cfg.keywords)} max_price={cfg.max_price} · "
          f"kill: {'q ' if kb_ok else ''}{'volume-down' if ph_ok else ''} · log {log.path}")
    print("watching for the pinned card ...")

    try:
        result = Sniper(cfg, sel, dev, log, kill, max_attempts=args.max_attempts).run()
    except Exception as e:
        log.log("error", where="run", error=f"{type(e).__name__}: {e}")
        raise
    finally:
        kb.stop()
        ph.stop()
        log.close()
    print(f"result: {result}  (log: {log.path})")
    return 0 if result in ("dry_run", "kill_switch", "max_attempts") else 1


if __name__ == "__main__":
    sys.exit(main())
