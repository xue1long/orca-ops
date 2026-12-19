# Archive and replay candidate contract v1

This candidate adds metadata-only archiving around the existing SQLite ledger. The default data root is `%LOCALAPPDATA%\orca-ops`; the standard layout is `data/ledger.sqlite`, `data/archive/`, and `data/backups/`. On Windows, default write commands and archive setup create that layout and restrict inherited ACLs on new directories; every operation checks owner, inheritance protection, and all effective allow entries on existing directories before accessing data. Explicit `--db` paths retain the caller's chosen storage location. Existing commands keep `data/ledger.sqlite` as the portable fallback when `LOCALAPPDATA` is unavailable. Canonical containment and reparse points are checked on the root and child paths.

`orca-ops archive` applies a 30-day hot-row window. Rows older than the UTC cutoff are validated and grouped into one deterministic UTC-day `*.jsonl.gz` shard. The allowlisted tables are `collection_attempts`, `observations`, `expected_occurrences`, and `metric_results`; the shard also carries validated plans, metric definitions, acceptance definitions, config hashes, application version metadata, and the source commit. It does not contain source code or dependency package artifacts. It uses no encryption. An observation with an unknown top-level or nested field blocks the entire batch before any hot rows are removed. Shards are decompressed and hashed before the ledger rows and versioned retention markers are committed.

`manifest-v1.json` is the shard index. Each entry records the UTC day, shard path, archive contract version, source commit, uncompressed and compressed SHA-256, row count, table set, and config hashes. SQLite's additive `archive_contract` and `archive_markers` tables persist the contract version and per-shard retention markers. A newer unsupported contract is rejected. Contract changes require an explicit compatible schema migration; an unsupported ledger column is rejected instead of silently discarded. Existing archives are not automatically deleted, and manual archive or backup deletion is not provided.

`orca-ops replay --start ... --end ...` checks each UTC day touched by the half-open input window, shard hashes, record counts, and historical commit availability. Historical version selection is the default. It reports `unavailable_version` even when the commit matches because dependency package artifacts are intentionally absent and cannot be restored from metadata-only archives. `--current-version` is the explicit opt-in to current-version preflight. Missing days return `incomplete_inputs`; malformed or damaged data returns `integrity_failed`. These results are unsuccessful and are never counted as successful replay. This candidate implements preflight and contract validation only; metric replay execution and historical dependency restoration remain future work, and the preflight response does not claim a replay succeeded.

Examples, with temporary roots recommended for validation:

```powershell
orca-ops archive --data-root C:\temp\orca-ops-fixture --json
orca-ops replay --data-root C:\temp\orca-ops-fixture --start 2020-01-01T00:00:00Z --end 2020-01-02T00:00:00Z --json
orca-ops replay --data-root C:\temp\orca-ops-fixture --start 2020-01-01T00:00:00Z --end 2020-01-02T00:00:00Z --current-version --json
```
