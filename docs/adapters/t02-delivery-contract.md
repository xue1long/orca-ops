# T02 delivery evidence contract v1

Status: JSON source bridge implemented; source producer fields are not yet observed in the supplied raw fixture.

## Field and source contract

The versioned acceptance predicate `AC-PILOT-01` version 2 reads two independent, closed boolean facts from the nested run metadata path `outputSnapshot`:

| Field | Meaning | Required producer |
|---|---|---|
| `outputSnapshot.dayDataRead` | The day's source data was read. | The producer that owns and performs the day's data read. |
| `outputSnapshot.deliveryComplete` | The day's delivery was completed. | The producer that owns the delivery completion decision. |

Both fields must be present as JSON booleans and explicitly supplied by their owning producer. `true`/`true` passes these two checks; either explicit `false` fails its check and the predicate; an absent, `null`, or non-boolean value follows `on_missing_field = "NOT_RUN"`. Companion `dayDataReadReason` and `deliveryCompleteReason` fields are closed enums (`none`, `not_emitted`, `invalid_value`, `invalid_output`, `producer_failed`, `not_applicable`) used only to explain missing evidence; they never change a boolean verdict. Historical rows without a reason are projected as `not_emitted`. The adapter and archive observation projection preserve only these approved keys within `outputSnapshot`, validating booleans and reason enums strictly. No value is inferred from `status`, `outputSnapshot.truncated`, body/content, names, or other indirect signals.

The metadata path is selected because `outputSnapshot` is already a projected run metadata object and the acceptance evaluator reads nested metadata paths. The selected authority is `orca-ops-pilot-hourly`. Orca's run schema has no demonstrated custom field container, and its current prompt is a no-op probe that returns `PILOT-OK`; this bridge does not change that automation.

As a source bridge, the adapter may read `outputSnapshot.content` in memory only. It extracts facts from either the legacy exact JSON object `{dayDataRead,deliveryComplete}` or the extended exact object with both reason keys and valid closed-enum values. Leading/trailing JSON whitespace is allowed; prose prefixes or suffixes, extra or duplicate keys, invalid JSON, `null`, numbers, strings, and legacy `PILOT-OK` produce no extracted facts. Native projected metadata fields remain supported and take precedence when present. For omitted evidence the adapter assigns a bounded reason from observed input shape; it does not inspect or retain arbitrary body text. The content string is dropped before persistence, archiving, and report generation.

## Source evidence and rollout state

The supplied synthetic raw fixture `tests/fixtures/automation-run.json` has `outputSnapshot.format`, `capturedAt`, `truncated`, and body content, but neither `dayDataRead` nor `deliveryComplete`; the fixture remains unchanged. The adapter projection therefore also lacks both fields for that fixture. No supplied raw fixture or source response demonstrates that the upstream producer emits the two facts; source emission/mapping remains pending. Synthetic tests cover both the existing native path `input run.outputSnapshot.{dayDataRead,deliveryComplete}` and the exact JSON content bridge through adapter projection, SQLite, report, and archive. Production results that lack either field remain `NOT_RUN`/partial.

The acceptance configuration version is `1.1`; `AC-PILOT-01` is version `2`. Existing checks for completed status, untruncated snapshot, and no error remain as before. The two new boolean checks are separate inputs, and the A01/A02/A04/A06/A07 metric definitions and formulas are unchanged.
