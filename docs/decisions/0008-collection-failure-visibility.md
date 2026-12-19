# ADR 0008: Collection failure visibility and reconciliation continuation

## Status

Accepted

## Context

Automation collection has two failure boundaries: configuration validation before collection begins, and provider collection after work has been attempted. A missing automation-list response previously escaped before any failure evidence was written. Reconciliation also needs a stable rule when a failed collection follows older complete observations.

## Decisions

Configuration errors occur before work starts. They must have zero side effects: no ledger is created or modified.

Collection failures, whether from the automation list or an individual runs query, must be recorded as failed, truncated collection attempts. They are counted in collect output, `doctor` and report output, with affected automation IDs. A failed or truncated attempt cannot establish that a scheduled run was missed, so slots without other valid evidence remain `unknown`.

Collection attempts and run observations have different identities and retention rules. Every automation collection attempt is appended to `collection_attempts` with a unique attempt ID, automation ID, observation time, completeness, truncation, and failure state. Run observations remain in `observations` under `run:<run-id>` and use an upsert keyed by that stable run identity, so recollecting the same run is idempotent. A later attempt never overwrites an earlier attempt or run observation. Reconciliation reads all attempt history for slot completeness; diagnostics use the latest attempt per automation as the current collection state, while failure counts include failed attempts across history.

Previously recorded complete observations remain valid evidence for the time they cover. A later list failure does not erase or invalidate those observations; reconciliation can still classify slots covered by that evidence, while the collection failure remains visible in diagnostics and the report. This means a covered slot can remain `missed` after a later failure, whereas a slot with no qualifying complete observation remains `unknown`.

## Consequences

The collect command may create a ledger to record a provider collection failure. This exception does not apply to configuration errors. Failure attempts are truncated and therefore cannot be used as completeness evidence. Reports show both the failure count and affected automation IDs so operators can distinguish a failed attempt from an empty successful collection. Attempt history currently has no cleanup or compression; it grows with each collection and its retention period remains subject to user approval under baseline §3.3 item 7.

Tests cover both the zero-side-effect configuration path and the failure-recording path, including reconciliation with and without older complete evidence.
