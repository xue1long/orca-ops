# ADR 0010: Archive candidate residual risk acceptance

- Status: Accepted for the reviewed candidate only.
- Decision date: 2026-12-19.

## Decision

The owner accepts these two residual risks for candidate `4a809994f8dc63c3fa38ed4197af4475622b7652` only:

1. A time-of-check to time-of-use (TOCTOU) window remains between checking a path and using it.
2. Unsigned hashes can detect accidental corruption, but cannot verify authenticity if an attacker rewrites both a shard and its manifest.

Candidate `4a809994` passed QA and one focused Security review with no in-scope blockers. This decision accepts only the two risks listed above for this candidate; it does not accept any other risks or apply to other candidates.
