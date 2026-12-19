"""M1 deterministic metric evaluation."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Any


class MetricError(ValueError):
    pass


def window_bounds(window: str) -> tuple[datetime, datetime]:
    """Parse a controlled business-day window label into a UTC interval."""
    if len(window) > 64:
        raise MetricError("invalid window identifier")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} [A-Za-z0-9_+./-]{1,50}", window):
        raise MetricError("invalid window identifier")
    parts = window.split(" ")
    try:
        day = date.fromisoformat(parts[0])
        zone = ZoneInfo(parts[1])
    except (ValueError, ZoneInfoNotFoundError):
        raise MetricError("invalid window identifier") from None
    start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    return start, end


def evaluate(metric_id: str, results: list[dict[str, Any]], definition: dict[str, Any] | None = None, *, window: str = "unspecified", as_of: str | None = None) -> dict[str, Any]:
    if metric_id not in {"A01", "A02", "A04", "A06", "A07"}:
        raise MetricError(f"unknown or unimplemented metric_id: {metric_id}")
    definition = definition or {"version": "1.0", "minimum_sample": 1}
    start, end = window_bounds(window)
    in_window = []
    for item in results:
        stamp = item.get("scheduled_at") or item.get("due_at")
        if not stamp:
            continue
        try:
            instant = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            continue
        if instant.tzinfo is not None and start <= instant.astimezone(timezone.utc) < end:
            in_window.append(item)
    if metric_id == "A06":
        relevant = [item for item in in_window if item.get("occurrence_kind", "scheduled") == "scheduled"
                    and item.get("planned", 1) and not item.get("pending", 0)]
        d = len(relevant)
        exec_pass = accept_pass = unknown = 0
        for item in relevant:
            run = item.get("run") if isinstance(item.get("run"), dict) else {}
            started = any(run.get(field) or item.get(field) for field in ("startedAt", "dispatchedAt", "launchedAt", "started_at", "dispatched_at", "launched_at"))
            status = run.get("status")
            execution = "PASS" if status == "completed" and started else "FAIL" if status == "failed" else "unknown"
            acceptance = item.get("verdict", item.get("acceptance_verdict", "unknown"))
            if execution == "PASS": exec_pass += 1
            if acceptance == "PASS": accept_pass += 1
            if execution == "unknown": unknown += 1
            item["execution_result"] = execution
            item["acceptance_result"] = acceptance
        n = sum(item.get("status") == "fired"
                and item.get("execution_result") == "PASS"
                and item.get("acceptance_result") == "PASS" for item in relevant)
        exclusions = []
    elif metric_id == "A02":
        relevant = [item for item in in_window if item.get("status") == "fired"]
        n = sum(any((item.get("run") if isinstance(item.get("run"), dict) else item).get(field)
                    for field in ("startedAt", "dispatchedAt", "launchedAt", "started_at", "dispatched_at", "launched_at"))
                for item in relevant)
        unknown = 0
        exclusions = []
    elif metric_id == "A04":
        relevant = [item for item in in_window if item.get("planned", 1) and not item.get("pending", 0)]
        n = sum(item.get("verdict", item.get("acceptance_verdict")) == "PASS" for item in relevant)
        unknown = sum(item.get("verdict", item.get("acceptance_verdict")) == "unknown" for item in relevant)
        exclusions = []
    else:
        relevant = [item for item in in_window
                if item.get("occurrence_kind", "scheduled") == "scheduled"
                and item.get("planned", 1)
                and not item.get("pending", 0)
                and item.get("status") in {"expected", "fired", "skipped_precheck", "missed", "unknown"}]
        d = len(relevant)
        n = sum(item["status"] == "fired" for item in relevant)
        unknown = sum(item["status"] == "unknown" for item in relevant)
        exclusions = []
    exclusion_groups = {
        "pending_or_in_grace": [item for item in in_window if item.get("occurrence_kind", "scheduled") == "scheduled"
                                 and item.get("planned", 1) and item.get("pending", 0)],
        "non_scheduled_or_unplanned": [item for item in in_window if item.get("occurrence_kind", "scheduled") != "scheduled"
                                        or not item.get("planned", 1)],
        "unsupported_occurrence_status": [item for item in in_window if item.get("occurrence_kind", "scheduled") == "scheduled"
                                           and item.get("planned", 1) and not item.get("pending", 0)
                                           and item.get("status") not in {"expected", "fired", "skipped_precheck", "missed", "unknown"}],
    }
    if metric_id in {"A01", "A07"}:
        for reason, excluded in exclusion_groups.items():
            if excluded:
                exclusions.append({"reason": reason, "count": len(excluded),
                                   "occurrence_refs": sorted(str(item.get("occurrence_key") or item.get("occurrence_id") or "unknown") for item in excluded)})
    if metric_id != "A01":
        d = len(relevant)
    if metric_id == "A02":
        unknown = 0
    if metric_id == "A07":
        n = sum(item.get("status") == "unknown" for item in relevant)
        # Unknown is the measured outcome for A07, not missing metric input.
        unknown = n
    if d == 0:
        status, n_value, d_value = "N/A", None, 0
    elif unknown and metric_id not in {"A06", "A07"}:
        status, n_value, d_value = "unknown", None, d
    elif d < int(definition.get("minimum_sample", 1)):
        status, n_value, d_value = "INSUFFICIENT_BASELINE", n, d
    else:
        status, n_value, d_value = "n/d", n, d
    refs = sorted({ref for item in relevant
                   for ref in (item.get("evidence_ref"),
                               f"occurrence:{item.get('occurrence_key')}" if item.get("occurrence_key") else None,
                               f"occurrence:{item.get('occurrence_id')}" if item.get("occurrence_id") else None)
                   if ref})
    has_late_evidence = any(bool(item.get("late")) for item in in_window)
    stamp = as_of or datetime.now(timezone.utc).isoformat()
    result_fingerprint = json.dumps([metric_id, definition["version"], window, n_value, d_value, status, refs, exclusions], separators=(",", ":"))
    result_id = hashlib.sha256(result_fingerprint.encode()).hexdigest()
    return {"result_id": result_id, "metric_id": metric_id, "window": window, "n": n_value, "d": d_value,
            "exclusions": exclusions, "exclusion_count": sum(item["count"] for item in exclusions),
            "unknown_count": unknown, "has_late_evidence": has_late_evidence,
            "status": status, "as_of": stamp, "metric_version": definition["version"], "evidence_refs": refs,
            "not_run_count": sum(item.get("verdict", item.get("acceptance_verdict")) == "NOT_RUN" for item in relevant) if metric_id == "A04" else 0,
            "blocked_count": sum(item.get("verdict", item.get("acceptance_verdict")) == "BLOCKED" for item in relevant) if metric_id == "A04" else 0,
            "execution_pass_count": sum(item.get("execution_result") == "PASS" for item in relevant) if metric_id == "A06" else 0,
            "acceptance_pass_count": sum(item.get("acceptance_result") == "PASS" for item in relevant) if metric_id == "A06" else 0,
            "execution_fail_count": sum(item.get("execution_result") == "FAIL" for item in relevant) if metric_id == "A06" else 0,
            "acceptance_not_pass_count": sum(item.get("acceptance_result") not in {"PASS", "NOT_RUN"} for item in relevant) if metric_id == "A06" else 0,
            "acceptance_not_run_count": sum(item.get("acceptance_result") == "NOT_RUN" for item in relevant) if metric_id == "A06" else 0}
