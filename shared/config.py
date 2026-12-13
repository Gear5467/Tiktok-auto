"""Config loader shared by every method.

Safety defaults live here: anything missing falls back to the safe value,
and values that would weaken the safety rules are rejected outright.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    keywords: tuple[str, ...] = ("iPad", "ไอแพด")
    max_price: float = 100.0
    armed: bool = False
    max_orders: int = 1
    poll_interval_ms: int = 50
    step_timeout_ms: int = 3000
    retap_cooldown_ms: int = 3000
    extra: dict[str, Any] = field(default_factory=dict)

    def with_arm(self, arm: bool) -> "Config":
        """Return a copy with armed set. Only the CLI flag --arm should call this."""
        return replace(self, armed=bool(arm))


_KNOWN = {"keywords", "max_price", "armed", "max_orders", "poll_interval_ms", "step_timeout_ms", "retap_cooldown_ms"}


def _validate(raw: dict[str, Any]) -> Config:
    kw = raw.get("keywords", Config.keywords)
    if isinstance(kw, str):
        kw = [kw]
    if not isinstance(kw, (list, tuple)):
        raise ConfigError("keywords must be a list of strings")
    kw = tuple(str(k).strip() for k in kw if str(k).strip())
    if not kw:
        raise ConfigError("keywords must contain at least one non-empty word")

    try:
        max_price = float(raw.get("max_price", Config.max_price))
    except (TypeError, ValueError):
        raise ConfigError("max_price must be a number") from None
    if not (max_price > 0):
        raise ConfigError("max_price must be > 0")

    armed = raw.get("armed", False)
    if not isinstance(armed, bool):
        # Strings like "false" are truthy in Python — refuse anything ambiguous.
        raise ConfigError("armed must be true/false (YAML boolean)")

    max_orders = raw.get("max_orders", 1)
    if max_orders != 1 or isinstance(max_orders, bool):
        raise ConfigError("max_orders is locked to 1 (safety rule #3)")

    def _pos_int(name: str) -> int:
        v = raw.get(name, getattr(Config, name))
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise ConfigError(f"{name} must be a positive integer")
        return v

    return Config(
        keywords=kw,
        max_price=max_price,
        armed=armed,
        max_orders=1,
        poll_interval_ms=_pos_int("poll_interval_ms"),
        step_timeout_ms=_pos_int("step_timeout_ms"),
        retap_cooldown_ms=_pos_int("retap_cooldown_ms"),
        extra={k: v for k, v in raw.items() if k not in _KNOWN},
    )


def load_config(path: str | Path | None = None, *, arm: bool = False) -> Config:
    """Load and validate config.yaml.

    `arm` is the CLI --arm flag. The bot is armed only if the flag is passed;
    `armed: true` in the file alone is NOT enough — this keeps dry-run as the
    default even if someone forgets to reset the file (safety rule #1).
    """
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        raise ConfigError(f"config not found: {p}") from None
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")
    cfg = _validate(raw)
    return cfg.with_arm(bool(arm))
