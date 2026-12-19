"""Read-only Markdown rendering."""
from __future__ import annotations

from typing import Any


def render(report_model: dict[str, Any]) -> str:
    freshness = report_model.get("freshness", {})
    ratio = freshness.get("ratio", "N/A")
    numerator, denominator = freshness.get("n", 0), freshness.get("d", 1)
    lines = [f"ops_run_freshness | DQ01 {ratio} ({numerator}/{denominator}) | last_success={freshness.get('last_success', 'missing')} | coverage={freshness.get('coverage', '0/1')} | {freshness.get('quality', 'missing')}", "", "# Orca Ops report", "", f"As of: {report_model.get('as_of', 'unknown')}", "", "## Metrics", ""]
    metrics = report_model.get("metrics", [])
    if not metrics:
        lines.append("No metric results available.")
    for metric in metrics:
        n, d = metric.get("n"), metric.get("d")
        ratio = f"{n}/{d}" if n is not None and d else "N/A"
        exclusion_count = sum(int(item.get("count", 0)) for item in metric.get("exclusions", []) if isinstance(item, dict))
        lines.extend([f"### {metric['metric_id']}", f"- Window: {metric.get('window', 'unknown')}", f"- n/d: {ratio}", f"- Unknown: {metric.get('unknown_count', 0)}", f"- Excluded: {metric.get('exclusion_count', exclusion_count)}", f"- Status: {metric.get('status', 'unknown')}", f"- as_of: {metric.get('as_of', 'unknown')}", f"- Definition version: {metric.get('metric_version', 'unknown')}", f"- Evidence: {', '.join(metric.get('evidence_refs', [])) or 'none'}", ""])
        if metric.get("checks"):
            lines.append(f"- Verification checks: {len(metric['checks'])} (NOT_RUN={metric.get('not_run_count', 0)}, BLOCKED={metric.get('blocked_count', 0)})")
            for check in metric["checks"]:
                evidence = ', '.join(check.get('evidence_refs', [])) or 'none'
                lines.append(f"  - {check.get('check_id', 'unknown')}: {check.get('result', 'unknown')} ({check.get('method', 'unknown')}) evidence={evidence}")
    collection = report_model.get("collection", {})
    if collection:
        lines.append(f"Collection: pages_fetched={collection.get('pages_fetched', 0)}, truncated={str(bool(collection.get('truncated'))).lower()}")
        lines.append(f"Observation parse failures: {collection.get('observation_parse_failures', 0)}")
        lines.append(f"Collection failures: {collection.get('collection_failures', 0)}")
        if collection.get("parse_failure_automation_ids"):
            lines.append(f"Parse failure automation IDs: {', '.join(collection['parse_failure_automation_ids'])}")
        if collection.get("collection_failure_automation_ids"):
            lines.append(f"Collection failure automation IDs: {', '.join(collection['collection_failure_automation_ids'])}")
        for attempt in collection.get("latest_attempts", []):
            state = "failed" if attempt.get("failed") else "truncated" if attempt.get("truncated") else "complete"
            lines.append(f"Latest collection attempt {attempt.get('automation_id')}: {state} at {attempt.get('observed_at')}")
        if collection.get("truncated"):
            lines.append("WARNING: collection is truncated; metrics may be incomplete.")
        lines.append("")
    lines.extend(["## Occurrence reconciliation", ""])
    summaries = report_model.get("occurrence_summary", [])
    if not summaries:
        lines.append("No occurrence reconciliation available.")
    for item in summaries:
        lines.append(f"- {item['automation_id']}: generated={item['generated']}, fired={item['fired']}, skipped_precheck={item['skipped_precheck']}, missed={item['missed']}, pending={item['pending']}, unknown={item['unknown']}")
    evidence = report_model.get("completeness_evidence", [])
    if evidence:
        lines.extend(["", "### Slot completeness evidence", ""])
        for item in evidence:
            basis = item.get("completeness_observed_at") or "no observation after grace boundary"
            state = "truncated" if item.get("completeness_truncated") else "complete" if item.get("completeness_observed_at") else "none"
            lines.append(f"- {item.get('automation_id')}: {item.get('scheduled_at')} status={item.get('status')}; basis={basis} ({state})")
    lines.extend(["", "## Plan-external runs", ""])
    extras = report_model.get("additional_runs", [])
    if not extras:
        lines.append("None.")
    for item in extras:
        lines.append(f"- {item['automation_id']} run {item.get('evidence_ref', 'unknown')}: kind={item['occurrence_kind']}, status={item['status']}, excluded from scheduled A01")
    return "\n".join(lines).rstrip() + "\n"
