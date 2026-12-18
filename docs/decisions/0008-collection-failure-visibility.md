# ADR 0008: Collection failure visibility and reconciliation continuation

## Status

Accepted

## Context

Automation collection has two failure boundaries: configuration validation before collection begins, and provider collection after work has been attempted. A missing automation-list response previously escaped before any failure evidence was written. Reconciliation also needs a stable rule when a failed collection follows older complete observations.

## Decisions

Configuration errors occur before work starts. They must have zero side effects: no ledger is created or modified.

Collection failures, whether from the automation list or an individual runs query, must be recorded as observations with `collection_failed=true` and truncated completeness. They are counted in collect output, `doctor` and report output, with affected automation IDs. A failed or truncated observation cannot establish that a scheduled run was missed, so slots without other valid evidence remain `unknown`.

Previously recorded complete observations remain valid evidence for the time they cover. A later list failure does not erase or invalidate those observations; reconciliation can still classify slots covered by that evidence, while the collection failure remains visible in diagnostics and the report. This means a covered slot can remain `missed` after a later failure, whereas a slot with no qualifying complete observation remains `unknown`.

## Consequences

The collect command may create a ledger to record a provider collection failure. This exception does not apply to configuration errors. Failure records are truncated and therefore cannot be used as completeness evidence. Reports show both the failure count and affected automation IDs so operators can distinguish a failed attempt from an empty successful collection.

Tests cover both the zero-side-effect configuration path and the failure-recording path, including reconciliation with and without older complete evidence.
