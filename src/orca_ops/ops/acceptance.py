"""Closed, metadata-only acceptance predicate evaluation."""
from __future__ import annotations

from typing import Any

from ..config import ConfigError

METHODS = {"field_eq", "field_falsy", "field_truthy", "field_in"}
BOOLEAN_RESULT_FIELDS = {
    "outputSnapshot.dayDataRead", "outputSnapshot.deliveryComplete",
    "outputSnapshot.testSuitePassed",
}


def _value(record: dict[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = record
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def evaluate_predicate(predicate: dict[str, Any], record: dict[str, Any], evidence_refs: list[str] | None = None) -> dict[str, Any]:
    checks = []
    for spec in predicate.get("checks", []):
        method, field = spec.get("method"), spec.get("field")
        if method not in METHODS:
            raise ConfigError("acceptance method is unsupported")
        present, value = _value(record, field)
        if not present:
            result, note = predicate.get("on_missing_field", "NOT_RUN"), f"field {field} missing"
        elif field in BOOLEAN_RESULT_FIELDS and type(value) is not bool:
            result, note = predicate.get("on_missing_field", "NOT_RUN"), f"field {field} has invalid type"
        else:
            ok = (value == spec.get("value") if method == "field_eq" else
                  not bool(value) if method == "field_falsy" else
                  bool(value) if method == "field_truthy" else
                  value in spec.get("values", []))
            result, note = ("PASS" if ok else "FAIL"), "metadata predicate matched" if ok else "metadata predicate did not match"
        checks.append({"check_id": spec["id"], "method": method, "result": result,
                       "evidence_refs": list(evidence_refs or []), "note": note})
    verdict = ("NOT_RUN" if not checks or any(c["result"] == "NOT_RUN" for c in checks) else
               "BLOCKED" if any(c["result"] == "BLOCKED" for c in checks) else
               "FAIL" if any(c["result"] == "FAIL" for c in checks) else "PASS")
    return {"predicate_id": predicate["id"], "predicate_version": predicate["version"],
            "verdict": verdict, "checks": checks}
