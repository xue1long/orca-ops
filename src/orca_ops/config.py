"""Versioned TOML configuration loading and validation."""
from __future__ import annotations

import tomllib
import re
import math
import unicodedata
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
    required = ("formula", "version", "window", "missing_rule")
    supported = {"formula", "version", "definition", "source_fields", "evidence_index",
                 "inclusion_rule", "window", "timezone", "missing_rule", "minimum_sample",
                 "threshold", "owner"}
    text_fields = ("formula", "version", "definition", "evidence_index", "inclusion_rule",
                   "window", "timezone", "missing_rule", "threshold", "owner")
    list_fields = ("source_fields",)
    safe_text = re.compile(r"[^\x20-\x7e\u00a0-\U0010ffff]")
    def unsafe_text(value: str) -> bool:
        return bool(safe_text.search(value)) or any(unicodedata.category(char) in {"Cc", "Cf"} for char in value)
    for metric_id, definition in metrics.items():
        if not isinstance(definition, dict) or not all(key in definition for key in required):
            raise ConfigError(f"{path.name}: incomplete definition for {metric_id}")
        if set(definition) - supported:
            raise ConfigError(f"{path.name}: metric definition contains unsupported fields")
        for field in text_fields:
            if field not in definition:
                continue
            value = definition[field]
            if not isinstance(value, str) or not value or len(value) > 2048 or unsafe_text(value):
                raise ConfigError(f"{path.name}: {field} must be printable text of 1 to 2048 characters")
        for field in list_fields:
            if field not in definition:
                continue
            values = definition[field]
            if (not isinstance(values, list) or not values or len(values) > 128 or
                    any(not isinstance(value, str) or not value or len(value) > 256 or unsafe_text(value) for value in values)):
                raise ConfigError(f"{path.name}: {field} must be a list of printable identifiers")
        if "minimum_sample" in definition:
            value = definition["minimum_sample"]
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                    not math.isfinite(value) or value < 1):
                raise ConfigError(f"{path.name}: minimum_sample must be a finite number greater than or equal to 1")
    return metrics


def load_acceptance(path: str | Path) -> list[dict[str, Any]]:
    raw = load_toml(path)
    if set(raw) - {"version", "acceptance"} or not isinstance(raw.get("acceptance"), list):
        raise ConfigError(f"{Path(path).name}: expected version and [[acceptance]] entries")
    if "version" in raw and (not isinstance(raw["version"], str) or not re.fullmatch(r"[0-9]+\.[0-9]+", raw["version"])):
        raise ConfigError(f"{Path(path).name}: invalid version")
    methods = {"field_eq", "field_falsy", "field_truthy", "field_in"}
    fields = {"status", "trigger", "error", "precheckResult.exitCode", "precheckResult.timedOut",
              "precheckResult.durationMs", "outputSnapshot.truncated", "outputSnapshot.format",
              "outputSnapshot.dayDataRead", "outputSnapshot.deliveryComplete", "outputSnapshot.testSuitePassed",
              "usage.status", "usage.provider", "usage.model", "usage.inputTokens", "usage.outputTokens",
              "usage.cacheReadTokens", "usage.cacheWriteTokens", "usage.reasoningOutputTokens",
              "usage.totalTokens", "usage.estimatedCostUsd", "usage.estimatedCostSource", "usage.unavailableReason"}
    for item in raw["acceptance"]:
        if not isinstance(item, dict) or set(item) != {"id", "version", "applies_to", "checks", "on_missing_field"}:
            raise ConfigError(f"{Path(path).name}: invalid acceptance definition")
        if (not isinstance(item["id"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", item["id"])
                or isinstance(item["version"], bool) or not isinstance(item["version"], int) or item["version"] < 1
                or not isinstance(item["applies_to"], dict) or set(item["applies_to"]) != {"automation_id"}
                or not isinstance(item["applies_to"]["automation_id"], str)
                or item["on_missing_field"] not in {"NOT_RUN", "BLOCKED"} or not isinstance(item["checks"], list) or not item["checks"]):
            raise ConfigError(f"{Path(path).name}: invalid acceptance definition")
        seen = set()
        for check in item["checks"]:
            if not isinstance(check, dict) or set(check) - {"id", "method", "field", "value", "values"}:
                raise ConfigError(f"{Path(path).name}: invalid acceptance check")
            method, field = check.get("method"), check.get("field")
            if (not isinstance(check.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", check["id"])
                    or check["id"] in seen or method not in methods or field not in fields):
                raise ConfigError(f"{Path(path).name}: invalid acceptance check")
            seen.add(check["id"])
            if method == "field_eq" and ("value" not in check or "values" in check):
                raise ConfigError(f"{Path(path).name}: invalid acceptance check")
            if field in {"outputSnapshot.dayDataRead", "outputSnapshot.deliveryComplete", "outputSnapshot.testSuitePassed"} and (method != "field_eq" or type(check.get("value")) is not bool):
                raise ConfigError(f"{Path(path).name}: invalid boolean delivery evidence check")
            if method == "field_in" and (not isinstance(check.get("values"), list) or not check["values"] or "value" in check):
                raise ConfigError(f"{Path(path).name}: invalid acceptance check")
            if method in {"field_falsy", "field_truthy"} and ("value" in check or "values" in check):
                raise ConfigError(f"{Path(path).name}: invalid acceptance check")
            for key in ("value", "values"):
                candidate = check.get(key)
                candidates = candidate if isinstance(candidate, list) else [candidate]
                if any(isinstance(value, str) and (len(value) > 128 or any(unicodedata.category(char) in {"Cc", "Cf"} for char in value)) for value in candidates):
                    raise ConfigError(f"{Path(path).name}: unsafe acceptance value")
    return raw["acceptance"]


def load_plans(path: str | Path) -> list[dict[str, Any]]:
    raw = load_toml(path)
    if (set(raw) - {"version", "plan"} or
            ("version" in raw and (not isinstance(raw["version"], str) or not re.fullmatch(r"[0-9]+\.[0-9]+", raw["version"])) )):
        raise ConfigError(f"{Path(path).name}: version must be a numeric dotted version and root fields must be supported")
    plans = raw.get("plan")
    if not isinstance(plans, list):
        raise ConfigError(f"{path.name}: expected [[plan]] entries")
    for plan in plans:
        required = ("automation_id", "schedule_revision", "timezone", "rrule", "grace_minutes", "acceptance_predicate_ref")
        if not isinstance(plan, dict) or any(key not in plan for key in required):
            raise ConfigError(f"{path.name}: each plan needs {', '.join(required)}")
        allowed = {*required, "workspace_mode", "precheck"}
        if set(plan) - allowed:
            raise ConfigError(f"{path.name}: plan contains unsupported fields")
        if "workspace_mode" in plan and plan["workspace_mode"] != "existing":
            raise ConfigError(f"{path.name}: workspace_mode must be existing")
        if "precheck" in plan:
            precheck = plan["precheck"]
            if not isinstance(precheck, str) or len(precheck) > 128 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", precheck):
                raise ConfigError(f"{path.name}: precheck must be a relative command identifier of at most 128 characters")
        for field in ("automation_id", "acceptance_predicate_ref"):
            value = plan[field]
            if not isinstance(value, str) or len(value) > 128 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", value):
                raise ConfigError(f"{path.name}: {field} must be a non-empty identifier of at most 128 characters")
        revision = plan["schedule_revision"]
        if isinstance(revision, bool) or not isinstance(revision, (int, str)):
            raise ConfigError(f"{path.name}: schedule_revision must be a positive integer or identifier")
        if isinstance(revision, int):
            if revision < 1:
                raise ConfigError(f"{path.name}: schedule_revision must be positive")
        elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", revision):
            raise ConfigError(f"{path.name}: schedule_revision must be a positive integer or identifier")
        grace = plan["grace_minutes"]
        if isinstance(grace, bool) or not isinstance(grace, int) or not 0 <= grace <= 10080:
            raise ConfigError(f"{path.name}: grace_minutes must be a non-negative integer no greater than 10080")
        if not isinstance(plan["timezone"], str) or len(plan["timezone"]) > 128:
            raise ConfigError(f"{path.name}: timezone must be an installed IANA timezone")
        try:
            ZoneInfo(plan["timezone"])
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            raise ConfigError(f"{path.name}: invalid timezone; use an installed IANA timezone") from None
        raw_rule = plan["rrule"]
        if not isinstance(raw_rule, str) or len(raw_rule) > 128:
            raise ConfigError(f"{path.name}: invalid rrule; supported frequencies are HOURLY and DAILY")
        rule = raw_rule.split(";")
        if any(not re.fullmatch(r"[A-Z]+=[0-9A-Z]+", part) for part in rule):
            raise ConfigError(f"{path.name}: invalid rrule; supported frequencies are HOURLY and DAILY")
        pairs = [part.split("=", 1) for part in rule]
        if len({key for key, _ in pairs}) != len(pairs):
            raise ConfigError(f"{path.name}: invalid rrule; supported frequencies are HOURLY and DAILY")
        parts = dict(pairs)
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
