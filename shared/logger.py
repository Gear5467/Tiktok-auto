"""JSONL event logger shared by every method.

One line per event: {"ts_ms": int, "method": str, "event": str, "detail": {...}}
Same format for A/B/C so bench/compare.py can read all of them.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"

EVENTS = frozenset({
    "run_start", "run_end",
    "card_seen", "tap_card", "detail_seen", "detail_rejected", "back", "tap_buy", "checkout_seen",
    "price_read", "order_tapped", "aborted",
    "screenshot", "rtt", "error", "info",
})


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class EventLogger:
    def __init__(self, method: str, log_dir: str | Path | None = None, run_id: str | None = None):
        self.method = method
        self.run_id = run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
        d = Path(log_dir) if log_dir else LOG_DIR
        d.mkdir(parents=True, exist_ok=True)
        self.path = d / f"{method}_{self.run_id}.jsonl"
        self._lock = threading.Lock()
        self._fh = self.path.open("a", encoding="utf-8")

    def log(self, event: str, **detail: Any) -> dict[str, Any]:
        if event not in EVENTS:
            raise ValueError(f"unknown event {event!r}; add it to shared.logger.EVENTS")
        rec = {"ts_ms": now_ms(), "method": self.method, "event": event, "detail": detail}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with self._lock:
            self._fh.write(line + "\n")
            self._fh.flush()
        return rec

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()

    def __enter__(self) -> "EventLogger":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def read_events(path: str | Path) -> list[dict[str, Any]]:
    out = []
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out
