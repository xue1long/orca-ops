"""Safe Orca CLI adapter. Raw payloads stay in memory and are projected immediately."""
from __future__ import annotations

import json
import hashlib
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime, timezone
from typing import Any

FIELDS_AUTOMATION: tuple[str, ...] = (
    "id", "name", "enabled", "schedule", "timezone", "nextRunAt", "lastRunAt",
    "createdAt", "updatedAt", "status", "triggerType", "scheduleRevision",
)
FIELDS_RUN: tuple[str, ...] = (
    "id", "automationId", "runNumber", "scheduledFor", "startedAt", "dispatchedAt",
    "createdAt", "launchedAt", "status", "trigger", "workspaceId", "workspaceDisplayName",
    "sessionKind", "chatSessionId", "terminalSessionId", "terminalPaneKey", "terminalPtyId",
)
FIELDS_RUN_CONTEXT = ("kind", "repoId", "hostId")
FIELDS_STARTED_BY = ("sessionId",)
FIELDS_OUTPUT_SNAPSHOT = (
    "format", "capturedAt", "truncated", "dayDataRead", "deliveryComplete",
    "dayDataReadReason", "deliveryCompleteReason", "testSuitePassed", "testedCommit",
)
RESULT_REASON_VALUES = {"none", "not_emitted", "invalid_value", "invalid_output", "producer_failed", "not_applicable"}
FIELDS_PRECHECK = ("exitCode", "timedOut", "durationMs")
FIELDS_ERROR = ("code", "type", "status", "name")
FIELDS_USAGE = (
    "inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens",
    "reasoningOutputTokens", "totalTokens", "estimatedCostUsd", "estimatedCostSource",
    "status", "provider", "model", "unavailableReason", "providerSessionId", "attribution",
)


class CollectedRuns(list[dict[str, Any]]):
    def __init__(self, records: list[dict[str, Any]], *, truncated: bool, pages_fetched: int):
        super().__init__(records)
        self.truncated = truncated
        self.pages_fetched = pages_fetched


def run_orca_json(args: list[str]) -> tuple[int, Any]:
    allowed = {("automations", "list"), ("automations", "show"), ("automations", "runs")}
    if len(args) < 2 or tuple(args[:2]) not in allowed:
        raise ValueError("only orca automations list/show/runs are allowed")
    if not shutil.which("orca"):
        raise RuntimeError("orca CLI is not available on PATH")
    completed = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, check=False)
    try:
        payload = json.loads(completed.stdout) if completed.stdout.strip() else None
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"orca returned invalid JSON (exit {completed.returncode})") from exc
    return completed.returncode, payload


def _result_payload(payload: Any) -> Any:
    # Orca JSON responses are envelope-wrapped; discard transport metadata here.
    if isinstance(payload, dict) and "result" in payload and "ok" in payload:
        if payload.get("ok") is not True:
            raise RuntimeError("orca command reported an unsuccessful result")
        return payload["result"]
    return payload


def project_automation(record: dict[str, Any]) -> dict[str, Any]:
    """Drop everything outside the explicit allowlist; never stringify unknown fields."""
    projected = {key: record[key] for key in FIELDS_AUTOMATION if key in record}
    _bound_external_text(projected, "name", "nameTruncated")
    return projected


def _bound_external_text(target: dict[str, Any], key: str, marker: str) -> None:
    value = target.get(key)
    if value is None:
        return
    if not isinstance(value, str) or any(unicodedata.category(char) in {"Cc", "Cf"} for char in value):
        raise RuntimeError("orca response contains invalid external text")
    if len(value) > 128:
        target[key] = value[:128]
        target[marker] = True


def _project_nested(record: Any, allowed: tuple[str, ...]) -> dict[str, Any] | None:
    if not isinstance(record, dict):
        return None
    return {key: record[key] for key in allowed if key in record}


def _structured_facts_from_content(content: Any) -> dict[str, Any] | None:
    """Accept only one of the closed, exact JSON result contracts."""
    if not isinstance(content, str):
        return None

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(_value: str) -> None:
        raise ValueError("non-standard JSON constant")

    try:
        value = json.loads(content, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (json.JSONDecodeError, ValueError):
        return None
    if type(value) is not dict:
        return None
    if set(value) == {"dayDataRead", "deliveryComplete"}:
        return value if all(type(value[key]) is bool for key in value) else None
    extended = {"dayDataRead", "deliveryComplete", "dayDataReadReason", "deliveryCompleteReason"}
    if (set(value) == extended and
            all(type(value[key]) is bool for key in ("dayDataRead", "deliveryComplete")) and
            all(type(value[key]) is str and value[key] in RESULT_REASON_VALUES
                for key in ("dayDataReadReason", "deliveryCompleteReason"))):
        return value
    if (set(value) == {"testSuitePassed", "testedCommit"} and
            type(value["testSuitePassed"]) is bool and type(value["testedCommit"]) is str and
            re.fullmatch(r"[0-9a-f]{40}", value["testedCommit"])):
        return value
    return None


def project_run(record: dict[str, Any]) -> dict[str, Any]:
    """Project a run using per-object allowlists; body and arbitrary text never pass through."""
    projected = {key: record[key] for key in FIELDS_RUN if key in record}
    _bound_external_text(projected, "workspaceDisplayName", "workspaceDisplayNameTruncated")
    for key, allowed in (("runContext", FIELDS_RUN_CONTEXT), ("startedBy", FIELDS_STARTED_BY),
                         ("outputSnapshot", FIELDS_OUTPUT_SNAPSHOT), ("precheckResult", FIELDS_PRECHECK),
                         ("error", FIELDS_ERROR), ("usage", FIELDS_USAGE)):
        if key in record:
            projected[key] = _project_nested(record[key], allowed)
    source_snapshot = record.get("outputSnapshot")
    if isinstance(source_snapshot, dict):
        structured_facts = _structured_facts_from_content(source_snapshot.get("content"))
        # These facts are closed booleans. Invalid native values are missing evidence,
        # not false evidence and must not shadow a valid exact JSON bridge.
        snapshot = projected.get("outputSnapshot")
        if isinstance(snapshot, dict):
            for key in ("dayDataRead", "deliveryComplete", "testSuitePassed"):
                if key in snapshot and type(snapshot[key]) is not bool:
                    snapshot.pop(key)
            for key in ("dayDataReadReason", "deliveryCompleteReason"):
                if key in snapshot and (type(snapshot[key]) is not str or snapshot[key] not in RESULT_REASON_VALUES):
                    snapshot.pop(key)
            if ("testedCommit" in snapshot and
                    (type(snapshot["testedCommit"]) is not str or
                     not re.fullmatch(r"[0-9a-f]{40}", snapshot["testedCommit"]))):
                snapshot.pop("testedCommit")
        if structured_facts is not None:
            snapshot = projected.setdefault("outputSnapshot", {})
            for key, value in structured_facts.items():
                snapshot.setdefault(key, value)
        snapshot = projected.setdefault("outputSnapshot", {})
        for field, reason_field in (("dayDataRead", "dayDataReadReason"),
                                    ("deliveryComplete", "deliveryCompleteReason")):
            if type(snapshot.get(field)) is bool:
                snapshot.setdefault(reason_field, "none")
            elif reason_field not in snapshot:
                if field in source_snapshot and type(source_snapshot[field]) is not bool:
                    reason = "invalid_value"
                elif source_snapshot.get("content") is not None:
                    reason = "invalid_output"
                elif record.get("status") == "failed" or record.get("error"):
                    reason = "producer_failed"
                else:
                    reason = "not_emitted"
                snapshot[reason_field] = reason
    for key in ("providerSessionId", "attribution"):
        if key in record and record[key] is not None:
            raw = json.dumps(record[key], sort_keys=True, separators=(",", ":")).encode("utf-8")
            projected[f"{key}Hash"] = hashlib.sha256(raw).hexdigest()
    usage = projected.get("usage")
    if usage:
        for key in ("providerSessionId", "attribution"):
            raw_value = usage.pop(key, None)
            if raw_value is not None:
                raw = json.dumps(raw_value, sort_keys=True, separators=(",", ":")).encode("utf-8")
                usage[f"{key}Hash"] = hashlib.sha256(raw).hexdigest()
    if "trigger" in projected:
        original = str(projected["trigger"])
        try:
            kind = occurrence_kind_from_trigger(original)
        except ValueError:
            kind = "unknown"
        projected["trigger"] = kind
        if kind == "unknown":
            raw = json.dumps(original, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            projected["triggerSummaryHash"] = hashlib.sha256(raw).hexdigest()
    return projected


def occurrence_kind_from_trigger(trigger: str) -> str:
    value = trigger.casefold()
    if "retry" in value or "resume" in value:
        return "retry"
    if "manual" in value or "user" in value:
        return "manual"
    if "schedule" in value or "cron" in value or "time" in value:
        return "scheduled"
    raise ValueError("unrecognized automation trigger")


def occurrence_status_from_run(status: str, precheck: dict[str, Any] | None = None) -> str:
    if precheck is not None:
        if precheck.get("timedOut") is True:
            return "skipped_precheck"
        code = precheck.get("exitCode")
        if isinstance(code, int) and code != 0:
            return "skipped_precheck"
    value = status.casefold()
    if value == "skipped_precheck":
        return "skipped_precheck"
    if value == "completed":
        return "fired"
    if value in {"pending", "running"}:
        return "unknown"
    return "unknown"


def collect_runs(automation_id: str) -> CollectedRuns:
    projected = []
    seen: set[str] = set()
    cursor = None
    seen_cursors: set[str] = set()
    pages = 0
    truncated = False
    while True:
        args = ["automations", "runs", "--id", automation_id]
        if cursor:
            args.extend(["--cursor", cursor])
        code, payload = run_orca_json(args)
        if code:
            raise RuntimeError(f"orca automations runs failed with exit code {code}")
        payload = _result_payload(payload)
        records = payload if isinstance(payload, list) else payload.get("runs") if isinstance(payload, dict) and "runs" in payload else None
        if not isinstance(records, list):
            raise RuntimeError("orca automations runs JSON has no runs list")
        pages += 1
        for record in records:
            if not isinstance(record, dict):
                raise RuntimeError("orca automations runs JSON contains an invalid record")
            projected_record = project_run(record)
            identity = str(record.get("id", ""))
            if not identity:
                identity = "sha256:" + hashlib.sha256(json.dumps(projected_record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
            if identity in seen:
                continue
            seen.add(identity)
            projected.append(projected_record)
        next_cursor = payload.get("nextCursor") if isinstance(payload, dict) else None
        explicit_more = bool(isinstance(payload, dict) and (payload.get("hasMore") or payload.get("truncated")))
        if next_cursor:
            next_cursor = str(next_cursor)
            if next_cursor in seen_cursors:
                truncated = True
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
            continue
        truncated = explicit_more
        break
    for item in projected:
        item["collection_truncated"] = truncated
        item["pages_fetched"] = pages
    return CollectedRuns(projected, truncated=truncated, pages_fetched=pages)


def collect_automations() -> list[dict[str, Any]]:
    code, payload = run_orca_json(["automations", "list"])
    if code:
        raise RuntimeError(f"orca automations list failed with exit code {code}")
    payload = _result_payload(payload)
    truncated = bool(isinstance(payload, dict) and (payload.get("truncated") or payload.get("hasMore") or payload.get("nextCursor")))
    records = payload if isinstance(payload, list) else payload.get("automations") if isinstance(payload, dict) and "automations" in payload else None
    if not isinstance(records, list):
        raise RuntimeError("orca automations list JSON has no automation list")
    observed_at = datetime.now(timezone.utc).isoformat()
    projected = []
    for raw in records:
        if not isinstance(raw, dict):
            raise RuntimeError("orca automations list JSON contains an invalid record")
        item = project_automation(raw)
        if not item.get("id"):
            continue
        item.update(source="orca:automations:list", observed_at=observed_at, source_id=str(item["id"]),
                    collection_truncated=truncated, pages_fetched=1)
        projected.append(item)
    return projected
