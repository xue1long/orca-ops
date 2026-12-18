"""Versioned TOML configuration loading and validation."""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any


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
    return plans
