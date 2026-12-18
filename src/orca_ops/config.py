"""Versioned TOML configuration loading and validation."""
from __future__ import annotations

import tomllib
import re
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(ValueError):
    """Invalid or missing configuration."""


def load_toml(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot load TOML {path.name}") from None


def load_metrics(path: str | Path) -> dict[str, dict[str, Any]]:
    raw = load_toml(path)
    metrics = raw.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise ConfigError(f"{path.name}: expected non-empty [metrics.*] definitions")
    for metric_id, definition in metrics.items():
        if not isinstance(definition, dict) or not all(
            key in definition for key in ("formula", "version", "window", "missing_rule")
        ):
            raise ConfigError(f"{path.name}: incomplete definition for {metric_id}")
    return metrics


def load_plans(path: str | Path) -> list[dict[str, Any]]:
    raw = load_toml(path)
    plans = raw.get("plan")
    if not isinstance(plans, list):
        raise ConfigError(f"{path.name}: expected [[plan]] entries")
    for plan in plans:
        required = ("automation_id", "schedule_revision", "timezone", "rrule", "grace_minutes", "acceptance_predicate_ref")
        if not isinstance(plan, dict) or any(key not in plan for key in required):
            raise ConfigError(f"{path.name}: each plan needs {', '.join(required)}")
        for field in ("automation_id", "schedule_revision", "acceptance_predicate_ref"):
            value = str(plan[field])
            if len(value) > 128 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", value):
                raise ConfigError(f"{path.name}: invalid {field} format (maximum 128 characters)")
        try:
            ZoneInfo(str(plan["timezone"]))
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            raise ConfigError(f"{path.name}: invalid timezone; use an installed IANA timezone") from None
        rule = str(plan["rrule"]).split(";")
        if len(str(plan["rrule"])) > 128 or any("=" not in part for part in rule):
            raise ConfigError(f"{path.name}: invalid rrule; supported frequencies are HOURLY and DAILY")
        parts = dict(part.split("=", 1) for part in rule)
        try:
            freq = parts.get("FREQ")
            if freq == "HOURLY":
                if set(parts) - {"FREQ", "BYMINUTE"}: raise ValueError
                minute = int(parts.get("BYMINUTE", "0"))
                if not 0 <= minute <= 59: raise ValueError
            elif freq == "DAILY":
                if set(parts) - {"FREQ", "BYHOUR", "BYMINUTE"}: raise ValueError
                hour, minute = int(parts["BYHOUR"]), int(parts.get("BYMINUTE", "0"))
                if not 0 <= hour <= 23 or not 0 <= minute <= 59: raise ValueError
            else: raise ValueError
        except (KeyError, ValueError):
            raise ConfigError(f"{path.name}: invalid rrule; supported frequencies are HOURLY and DAILY") from None
    return plans
