"""Generate scheduled occurrences from versioned RRULE-like plan declarations."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any

from ..adapters.orca_cli import occurrence_kind_from_trigger, occurrence_status_from_run


def _utc(value: str | int | float | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        parsed = datetime.fromtimestamp(float(value) / 1000, timezone.utc)
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp must include timezone: {value}")
    return parsed.astimezone(timezone.utc)


def _slots(plan: dict[str, Any], start: datetime, end: datetime):
    zone = ZoneInfo(plan["timezone"])
    start_local = start.astimezone(zone).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    end_local = end.astimezone(zone).replace(tzinfo=None, minute=0, second=0, microsecond=0) + timedelta(days=1)
    rule = {}
    for component in plan["rrule"].split(";"):
        key, value = component.split("=", 1)
        rule[key] = value
    if rule.get("FREQ") == "HOURLY":
        minute = int(rule.get("BYMINUTE", "0"))
        cursor = start_local.replace(minute=0)
        while cursor < end_local:
            slot = cursor.replace(minute=minute)
            aware = slot.replace(tzinfo=zone).astimezone(timezone.utc)
            if start <= aware < end:
                yield aware
            cursor += timedelta(hours=1)
    elif rule.get("FREQ") == "DAILY":
        hour, minute = int(rule["BYHOUR"]), int(rule.get("BYMINUTE", "0"))
        cursor = start_local.date()
        last = end.astimezone(zone).date() + timedelta(days=1)
        while cursor <= last:
            aware = datetime(cursor.year, cursor.month, cursor.day, hour, minute, tzinfo=zone).astimezone(timezone.utc)
            if start <= aware < end:
                yield aware
            cursor += timedelta(days=1)
    else:
        raise ValueError("unsupported plan recurrence in field rrule; allowed frequencies are HOURLY and DAILY")


def build_expected_occurrences(plans: list[dict[str, Any]], window: tuple[str, str], observations: list[dict[str, Any]] | None = None, *, as_of: str | None = None, collection_complete: bool | set[str] = True, collection_observations: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    start, end = map(_utc, window)
    now = _utc(as_of) if as_of else datetime.now(timezone.utc)
    runs = list(observations or [])
    result: list[dict[str, Any]] = []
    matched_ids: set[str] = set()
    for plan in plans:
        grace = timedelta(minutes=int(plan.get("grace_minutes", 0)))
        for scheduled in _slots(plan, start, end):
            basis = None
            due = scheduled
            grace_until = due + grace
            identity = f"{plan['automation_id']}|{plan['schedule_revision']}|{scheduled.isoformat()}"
            key = hashlib.sha256(identity.encode()).hexdigest()
            slot_runs = []
            for run in runs:
                if str(run.get("automationId")) != str(plan["automation_id"]):
                    continue
                trigger = str(run.get("trigger", ""))
                if trigger.casefold() not in {"scheduled", "schedule", "cron", "time"}:
                    continue
                scheduled_for = run.get("scheduledFor")
                if scheduled_for is not None and _utc(scheduled_for) == scheduled:
                    slot_runs.append(run)
            if slot_runs:
                run = sorted(slot_runs, key=lambda item: str(item.get("id", "")))[0]
                matched_ids.update(str(r.get("id")) for r in slot_runs)
                status = occurrence_status_from_run(str(run.get("status", "")), run.get("precheckResult"))
                occurred_value = run.get("startedAt") or run.get("launchedAt") or run.get("createdAt")
                occurred = _utc(occurred_value).isoformat() if occurred_value is not None else None
                evidence = f"orca-run:{run['id']}" if run.get("id") else None
                pending = False
            elif now <= grace_until:
                status, occurred, evidence, pending = "expected", None, None, True
            elif collection_observations is not None:
                candidates = [item for item in collection_observations
                              if str(item.get("automation_id")) == str(plan["automation_id"])
                              and item.get("observed_at") and _utc(item["observed_at"]) >= grace_until]
                basis = max(candidates, key=lambda item: str(item["observed_at"])) if candidates else None
                if basis is None or basis.get("truncated"):
                    status, occurred, evidence, pending = "unknown", None, None, False
                else:
                    status, occurred, evidence, pending = "missed", None, None, False
            else:
                plan_collection_complete = (str(plan["automation_id"]) in collection_complete) if isinstance(collection_complete, set) else collection_complete
                if not plan_collection_complete:
                    status, occurred, evidence, pending = "unknown", None, None, False
                else:
                    basis = None
                    status, occurred, evidence, pending = "missed", None, None, False
            result.append({"occurrence_key": key, "occurrence_id": identity,
                "automation_id": str(plan["automation_id"]), "schedule_revision": str(plan["schedule_revision"]),
                "scheduled_at": scheduled.isoformat(), "due_at": due.isoformat(), "grace_until": grace_until.isoformat(),
                "timezone": plan["timezone"], "occurrence_kind": "scheduled", "status": status,
                "occurred_at": occurred, "evidence_ref": evidence, "late": int(bool(occurred and _utc(occurred) > grace_until)),
                "pending": pending, "planned": True,
                "completeness_observed_at": basis.get("observed_at") if basis else None,
                "completeness_truncated": int(bool(basis.get("truncated"))) if basis else None})
    # Runs that do not connect to a current scheduled slot are retained as visible extras.
    for run in runs:
        if run.get("runNumber") is None:
            continue
        run_id = str(run.get("id", ""))
        if run_id in matched_ids or not run_id:
            continue
        trigger = str(run.get("trigger", ""))
        try:
            kind = occurrence_kind_from_trigger(trigger)
        except ValueError:
            kind = "unknown"
        status = occurrence_status_from_run(str(run.get("status", "")), run.get("precheckResult"))
        timestamp = run.get("scheduledFor") or run.get("createdAt")
        scheduled = _utc(timestamp).isoformat() if timestamp is not None else now.isoformat()
        occurred_value = run.get("startedAt") or run.get("launchedAt") or run.get("createdAt")
        occurred = _utc(occurred_value).isoformat() if occurred_value is not None else None
        identity = f"extra|{run.get('automationId')}|{run_id}"
        result.append({"occurrence_key": hashlib.sha256(identity.encode()).hexdigest(), "occurrence_id": identity,
            "automation_id": str(run.get("automationId", "unknown")), "schedule_revision": "unmatched",
            "scheduled_at": scheduled, "due_at": scheduled, "grace_until": scheduled, "timezone": "UTC",
            "occurrence_kind": kind, "status": status, "occurred_at": occurred,
            "evidence_ref": f"orca-run:{run_id}", "late": 0, "pending": False, "planned": False})
    return result
