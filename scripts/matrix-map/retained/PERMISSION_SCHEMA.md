# aquatic-retained-load-permission-v1

The ONE authority for writing a retained cohort with `retained_aquatic_load.py`. Plain ASCII. Every value below is
synthetic.

## 1. Authority split

- L2 builds a CANDIDATE and freezes it once: interchange (`retained-held-staging-interchange/v2`), manifest
  (`retained-load-manifest/v2`), overlap candidate list (`retained-overlap-candidate-list/v2`), location binding
  PROPOSAL (`retained-location-binding-proposal/v1`) and the candidate plan. None of these files carries approval state:
  each has an exact key set, so an approval field cannot be added without the planner refusing the file. The overlap
  list holds only L2 proposals (`PROPOSED_HOLD` / `NOT_A_CANDIDATE`); the binding is a proposal.
- Aquatic issues one permission file that names the frozen candidate hashes and grants a scope. The planned rows are
  the intersection of the candidate and the granted scope. Every ref written to the database (release disposition,
  source adjudication, DRA release-control and consumer-hold refs) comes from the permission file.
- An Aquatic answers file (evidence questions) is context only; it may be cited by hash (`evidence_answers_sha256`) but
  it grants nothing and the loader does not read it. The permission alone is authoritative: it is the one
  schema-defined, hash-pinned, owner-token-bound file, while an answers file has no machine-checked schema. Aquatic
  issues both, so Aquatic keeps them consistent: a class whose question Aquatic answered "do not store" (for example
  Q8 part 1, tokens printed without a unit) must simply not be granted. Every class is separately grantable for exactly
  this reason; no grant stores a row of another class.
- Without a permission a dry run reports `PERMISSION_ABSENT` and apply refuses.

## 2. Where the file must be and how it is checked

Apply is run with `--permission <file> --permission-sha256 <sha256>`; the sha256 comes from the owner's token. The
library entry point (`run`) takes only a permission file path plus its expected sha256 (never raw bytes) and applies
the same checks; the CLI also applies them before connecting to any database:

1. takes the permission root from the frozen manifest (`permission_root`, the Aquatic outputs folder);
2. requires an absolute, canonical path (no `..`, no link indirection) strictly inside that root;
3. refuses any link or reparse point (symlink, junction) on every path component from the drive down: first on the
   path as given (before the canonical-path comparison, so this refusal names the component), then on the resolved
   path and the sidecar; the canonical-path comparison of step 2 independently refuses a link as well;
4. requires a sidecar `<file>.sha256` whose first token equals the file sha256;
5. requires `--permission-sha256` to equal the file sha256.

A test-only root (`--rehearsal-permission-root`) is accepted ONLY together with `--rehearsal` (replica-only mode, which
also requires a loopback DSN, no libpq `PG*` environment variable, a server without `auth.users` and a per-run replica
marker token). In rehearsal only a permission whose parsed `response_id` and `issuer` both start with the mark
`REHEARSAL-SYNTHETIC-PERMISSION-NOT-ISSUED-BY-AQUATIC` is accepted; outside rehearsal a permission whose parsed
`response_id` or `issuer` contains the mark (in any JSON spelling), or whose raw bytes contain it, is refused.

## 3. Fields (exact key set; any other key refuses)

| Field | Rule |
|---|---|
| `schema` | `aquatic-retained-load-permission-v1` |
| `response_id`, `issued_at`, `issuer` | non-blank strings |
| `cohort_id` | equals the candidate interchange `cohort_id` |
| `candidate` | exactly `manifest_sha256`, `interchange_sha256`, `overlap_candidate_list_sha256`, `location_binding_proposal_sha256`, `candidate_plan_sha256`; each must equal the frozen candidate file sha256. The candidate plan hash is recomputed from the live state (with this cohort's own rows cleared), so a permission no longer matches if the live overlap or catalog facts changed. |
| `evidence_answers_sha256` | 64-hex or null (context only) |
| `granted_scope.position_classes` | non-empty subset of `MEASURED_EXACT_MAPPED` (scope A), `PRINTED_LESS_THAN` (Q4), `PRINTED_UNINTERPRETED_DASH` (Q2), `PRINTED_UNINTERPRETED_UNPARSED_LESS_THAN` (Q3), `PRINTED_UNINTERPRETED_NO_PRINTED_UNIT` (Q8 part 1: any uninterpreted token printed without a unit; never inside Q2/Q3); each separately grantable |
| `granted_scope.origins` | non-empty subset of `RETAINED_BATCH_REUSE`, `RETAINED_DIRECT` |
| `granted_scope.disposition_scopes` | non-empty subset of the manifest `staging_disposition.scopes` |
| `disposition_refs` | one non-blank ref per granted disposition scope, all DISTINCT (one ref shared by two scopes is refused); written to `release_disposition_ref` |
| `adjudication_refs` | one non-blank ref per granted origin, all DISTINCT; written to `source_adjudication_ref` |
| `release_control` | `{release_control_ref, consumer_hold_ref}`, non-blank (written to the new DRA) |
| `overlap_dispositions` | exactly one `{sample_label, iso_date, disposition: "HOLD"}` per candidate `PROPOSED_HOLD` entry (label match whitespace- and case-insensitive); any other disposition needs a new candidate |
| `overlap_adjudication_ref` | non-blank |
| `location_binding` | required when any station uses the centroid form: `{proposal_sha256 (= frozen proposal), approval_ref, precision: {location_kind: APPROXIMATE_SITE_CENTROID, coordinate_source: bc_csr_centroid, coordinate_quality_tier: medium}}` |
| `unit_mapping_ack` | `{ref, rules}`; `rules` acknowledges exactly the manifest unit rules, each `{analyte_id or null, printed_unit, stored_unit, field: "measurements.unit", raw_field: "measurements.raw_unit"}` |
| `audience` | a JSON list holding exactly `"admin"` and `"matrix_admin"` (any order; staging). A JSON object with those keys, a string, a duplicate or null refuses (the interchange `boundaries.audience` follows the same rule) |
| `statistics_mode` | `S3` |
| `member_hidden_metadata` | `DENIED_MUST_SUPPRESS_BEFORE_LOAD` |
| `grants`, `publication` | both `NONE` |

Draft markers (`draft_status` starting with DRAFT, or an "Aquatic pending" marker anywhere) refuse the file.

## 4. Effect

- Rows of a class, origin or disposition scope outside the grant are not written (`not_granted` in the plan).
- A later, wider permission for the same frozen candidate adds only the newly granted rows, and it must repeat the SAME
  `release_control`, `disposition_refs` and `adjudication_refs` values for everything already loaded (otherwise the DRA
  identity or the loaded row content no longer matches and it is refused); a narrower one refuses while rows outside it
  are loaded (a reviewed retirement is required).
- `candidate_plan_sha256` is recomputed from live facts at dry run and apply (the mapped catalog rows including their
  aliases, and the same-site live measurements that drive the value screen), with this cohort's own rows cleared. If
  any of those facts change after the permission was issued, the permission no longer matches and is refused (fail
  closed). The candidate must then be rebuilt and frozen again, and Aquatic must issue a new permission for the new
  hashes.
- The samples-RPC cap inputs (the live located-visible and unlocated sample totals outside this cohort) are NOT part
  of the candidate hash. They are recomputed at dry run and apply, and only a threshold violation refuses (the cohort's
  located or unlocated stations would push a total past the cap); a change below the cap does not invalidate the
  permission. The same holds for the other live checks that refuse without entering the hash (label-aware overlap
  completeness against the same-site live samples, keys owned by another DRA, the DRA identity and grants).
- The audit row (`service_role_audit`, rpc_name `retained_aquatic_load`) records the permission sha256 and response id,
  the candidate plan sha256, the granted classes / origins / scopes and the acknowledgement refs, and the preflight pin
  record computed from the FINAL pin read (after every data write and the DRA content-hash read, immediately before
  the audit row and COMMIT): `result`, the `problems` list and `live_pins_sha256`, the sha256 of the canonical JSON of
  every live pinned value; it is never a fixed literal. `pins_under_locks_sha256` records the read checked under the
  locks. A mismatch at either read refuses and rolls back everything.

## 4a. The approved plan sha256 in the owner's token

Two different hashes are involved. `candidate.candidate_plan_sha256` (in this permission file) pins the frozen
candidate plan. The owner's token separately carries the APPROVED PLAN sha256: the hash of the full plan the writer
will execute (`plan_sha256`, which covers the granted rows, the permission and the write-time refusals list). For a
cohort that needs the retained-cohort generalization migration, the approved plan sha256 is the POST-migration plan:
it is computed by the release runner's `predict-plan` command from a recorded read-only live snapshot with the
migration's post-apply CHECK definitions substituted for the live ones. It is NOT the `plan_sha256` of a dry run taken
before the migration: that plan carries the write-time refusal `SCHEMA_GENERALIZATION_ABSENT`, which the plan hash
covers, so its hash differs and could never be applied. After the migration, the release's read-only dry run must
reproduce the approved sha256 on live with no write-time refusal, and apply refuses unless the plan computed under the
locks equals it.

## 4b. Concurrency with schema changes (residual)

- Apply takes a transaction-scoped try-lock on the migration applier's advisory key
  (`hashtextextended('retained-migration-apply:20261217120000', 0)`, held by the applier as a session lock in APPLY and
  ROLLBACK modes) before any table lock, and refuses (SQLSTATE 55P03, nothing written) while the applier holds it; an
  applier started during a load fails its own try-lock. A future migration in the release protocol must use the same
  key (or the loader constant must be updated in a reviewed change).
- Residual: the table locks do not block DDL such as `CREATE OR REPLACE FUNCTION`, and no lock can stop a privileged
  role that changes a pinned function, trigger, CHECK or grant OUTSIDE the release protocol. Such a change is not
  locked out; it is DETECTED by the pin re-reads (before the locks, under the locks, and the final read after all data
  writes, immediately before the audit row and COMMIT), each of which refuses and rolls back. A change committed after
  the final read and before COMMIT is outside what any in-transaction check can see; the post-commit readback and the
  release's own pin checks are the next line.

## 5. Synthetic example

```json
{
 "schema": "aquatic-retained-load-permission-v1",
 "response_id": "SYN-RESPONSE-1",
 "issued_at": "2001-01-01T00:00:00Z",
 "issuer": "SYN-ISSUER",
 "cohort_id": "SYN-COHORT",
 "candidate": {
  "manifest_sha256": "1111111111111111111111111111111111111111111111111111111111111111",
  "interchange_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
  "overlap_candidate_list_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
  "location_binding_proposal_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
  "candidate_plan_sha256": "5555555555555555555555555555555555555555555555555555555555555555"
 },
 "evidence_answers_sha256": null,
 "granted_scope": {
  "position_classes": ["MEASURED_EXACT_MAPPED"],
  "origins": ["RETAINED_BATCH_REUSE", "RETAINED_DIRECT"],
  "disposition_scopes": ["S1", "S2"]
 },
 "overlap_dispositions": [{"sample_label": "SYN-3", "iso_date": "2001-02-03", "disposition": "HOLD"}],
 "overlap_adjudication_ref": "SYN-OVERLAP-ADJ",
 "location_binding": {
  "proposal_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
  "approval_ref": "SYN-BIND-APPROVAL",
  "precision": {"location_kind": "APPROXIMATE_SITE_CENTROID", "coordinate_source": "bc_csr_centroid",
                "coordinate_quality_tier": "medium"}
 },
 "unit_mapping_ack": {"ref": "SYN-UNIT-ACK", "rules": [
  {"analyte_id": null, "printed_unit": "ug/g", "stored_unit": "mg/kg", "field": "measurements.unit",
   "raw_field": "measurements.raw_unit"}]},
 "audience": ["admin", "matrix_admin"],
 "statistics_mode": "S3",
 "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD",
 "grants": "NONE",
 "publication": "NONE",
 "release_control": {"release_control_ref": "SYN-RC", "consumer_hold_ref": "SYN-HOLD"},
 "adjudication_refs": {"RETAINED_BATCH_REUSE": "SYN-ADJ-BATCH", "RETAINED_DIRECT": "SYN-ADJ-DIRECT"},
 "disposition_refs": {"S1": "SYN-DISP-1", "S2": "SYN-DISP-2"}
}
```

Issued next to it: `PERMISSION.json.sha256` containing `<sha256 of the file>  PERMISSION.json`.
