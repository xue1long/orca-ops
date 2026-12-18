"""M1 deterministic metric evaluation."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any


class MetricError(ValueError):
    pass


def evaluate(metric_id: str, results: list[dict[str, Any]], definition: dict[str, Any] | None = None, *, window: str = "unspecified", as_of: str | None = None) -> dict[str, Any]:
    if metric_id != "A01":
        raise MetricError(f"unknown or unimplemented metric_id: {metric_id}")
    definition = definition or {"version": "1.0", "minimum_sample": 1}
    relevant = [item for item in results
                if item.get("occurrence_kind", "scheduled") == "scheduled"
                and item.get("planned", 1)
                and not item.get("pending", 0)
                and item.get("status") in {"expected", "fired", "skipped_precheck", "missed", "unknown"}]
    d = len(relevant)
    n = sum(item["status"] == "fired" for item in relevant)
    unknown = sum(item["status"] == "unknown" for item in relevant)
    exclusions = ["unknown occurrence status excluded from confirmed numerator"] if unknown else []
    if d == 0:
        status, n_value, d_value = "N/A", None, 0
    elif unknown:
        status, n_value, d_value = "unknown", None, d
    elif d < int(definition.get("minimum_sample", 1)):
        status, n_value, d_value = "INSUFFICIENT_BASELINE", n, d
    else:
        status, n_value, d_value = "n/d", n, d
    refs = sorted({item["evidence_ref"] for item in relevant if item.get("evidence_ref")})
    stamp = as_of or datetime.now(timezone.utc).isoformat()
    result_fingerprint = json.dumps([metric_id, definition["version"], window, n_value, d_value, status, refs], separators=(",", ":"))
    result_id = hashlib.sha256(result_fingerprint.encode()).hexdigest()
    return {"result_id": result_id, "metric_id": metric_id, "window": window, "n": n_value, "d": d_value,
            "exclusions": exclusions, "status": status, "as_of": stamp, "metric_version": definition["version"], "evidence_refs": refs}
