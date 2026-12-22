# Cohort readiness diagnostic (Phase 1, offline, diagnostic only)

**Lifecycle:** REFERENCE (registered in `docs/_meta/docs-manifest.json` as
`matrixmap.cohort_readiness_diagnostic`). Not a status page: current S8 lane status is
`docs/MATRIX_OPTIONS_STATUS.md` section 1.6, and global status is `docs/INDEX.md`.
**Implementation:** `scripts/matrix-map/cohort/cohort_diag.py`
**Synthetic fixtures and tests:** `scripts/matrix-map/cohort/synthetic_fixtures.py`,
`scripts/matrix-map/cohort/test_cohort_diag.py`
**ASCII:** plain ASCII only (code point <= 127).

---

## 1. Purpose and authority boundary

The diagnostic tells L2 and Aquatic, before any candidate is built, every actionable gap in a set of
held cohort inputs at once, instead of one refusal per loader run. It is diagnostic only:

- It never runs either loader's dry-run, calls `build_plan` or an executor, assembles a candidate,
  binds a reference, opens a network connection or a database, starts a process or a shell, scans a
  directory or reads the clock.
- It grants nothing: no permission, approval, acceptance, completion, statistical eligibility or
  scientific classification. Every report carries the `diagnostic_only` statement, and neither
  `statistical_eligibility` nor `scientific_classification` is ever assessed.
- It has no pass token. Exit 0 means a report was produced, whatever it lists.
- Aquatic owns semantics and the exception vocabulary; the owner decides. A FRESH label describes
  only the supplied evidence under the supplied as-of time. It never describes live database,
  deployment or frontend state.

The folder is a sibling of `s8/` and `retained/`. Both loaders refuse unknown entries in their own
folders: `s8/s8_aquatic_load.py` `verify_code_identity` and
`retained/retained_aquatic_load.py` `verify_code_identity`, which both ignore only `__pycache__`.
The diagnostic loads the audited pure planners by explicit file path under private module names,
with bytecode writes disabled. No file under `s8/`, `retained/`, `s8_intake/`, `supabase/` or `src/`
changes.

## 2. Commands

Each command is one physical line. Optional for `check`: `--location-correction F`,
`--overlap-recheck F` (S8), `--binding-proposal F`, `--permission F` (retained), `--evidence-index F`,
`--prior-report F`, `--max-age-hours N`, `--expect-sha256 ROLE=HEX` (repeatable), `--format json|text`
and `--out NEWFILE`. Optional for `status`: `--max-age-hours N`, `--expect-sha256 evidence_index=HEX`,
`--format json|text` and `--out NEWFILE`.

```
python -B -I scripts/matrix-map/cohort/cohort_diag.py check --dialect s8 --interchange F --manifest F --as-of T
python -B -I scripts/matrix-map/cohort/cohort_diag.py check --dialect retained --interchange F --manifest F --overlap-list F --as-of T
python -B -I scripts/matrix-map/cohort/cohort_diag.py status --evidence-index F --as-of T
```

The commands obey these input and output rules:
- **As-of time:** `--as-of` is mandatory; the clock is never read.
- **Age limit:** `--max-age-hours` must be an integer from 1 to 8784. Without it, freshness is
  NOT_EVALUATED.
- **Reading inputs:** only the named files are read, once each, as bytes. An evidence index also
  names receipt files, and an entry's file is read only when that entry is complete and names the
  index's exact target and scope.
- **Expected hash first:** when an expected SHA-256 is given, it is compared before any parse. A
  mismatched input is never parsed. The interchange and manifest are read first; without an explicit
  expectation, a secondary input's manifest pin (S8 overlap recheck and location correction,
  retained overlap list and location binding proposal) is an expected hash too; an explicit
  expectation supplements it and the bytes must match both. An index entry
  path is reserved against `--out` even when the entry is never read.
- **Retained manifest serialization:** the retained manifest file must be exactly canonical JSON
  plus one LF, as the retained loader requires (else MANIFEST.NOT_CANONICAL_SERIALIZATION, and the
  pair supports no dependent check).
- **Strict parsing:** malformed, duplicate-key and NaN/Infinity JSON is rejected without consuming
  an object.
- **Unsupported inputs:** a schema version this release does not support gets its own diagnostic. A
  role that belongs to the other dialect gets its own diagnostic and is not read.
- **Local paths only:** every input, index-entry and output path must be a plain local file path,
  decided from the string before any filesystem call: UNC or network shares, device and extended
  paths (including named pipes), DOS device names (NUL, CON, PRN, AUX, COM0-COM9, LPT0-LPT9, as
  Windows reserves them, including the
  superscript-digit COM and LPT aliases) in any component and NTFS
  alternate data streams, and any component ending in a dot or a space (Win32 strips them, so
  they would alias another name), are refused (unreadable inputs, a
  refused `--out`). Limit: a drive letter mapped to remote storage cannot be told apart from a
  local drive from the path string alone; running on local drives is the operator's responsibility.
  After the string check, no existing path component may be a symlink, junction or other reparse
  point (checked with lstat, never followed), and only a regular file is read. Residual limit: the
  check and the open are separate calls, so a component swapped for a junction in between by another
  process with write access to that directory is not detected (the standard library offers no
  handle-relative no-follow open on Windows); the tool is run on the owner's own local files.
- **Output file:** `--out` creates a NEW file only. An existing path, a path that aliases any input,
  or an uncreatable path is refused with exit 2, and nothing is written; so is any `--out` when a
  named or reserved input path was itself refused for safety; a write that fails after
  creation removes the file it created (verified by file identity; otherwise the refusal says the
  partial file could not be safely removed). Established counts that contradict each other
  (represented, verified, deferred, overlap-held, selected or excluded above the evidence total;
  verified above represented; receipt-sourced represented + deferred (+ overlap-held) above the
  evidence total, which also voids that receipt's verified count) become UNKNOWN with
  COUNTS.INCONSISTENT. Cohort station capacity is
  UNEVALUABLE when the station list is malformed.
- **Errors:** errors and exceptions never echo a value, label, path or validator message. An
  internal error prints only its class name, with exit 3.

## 3. Supported inputs (this release)

| Dialect or role | Accepted schema |
|---|---|
| S8 interchange / manifest | `s8-held-staging-interchange/v1`, `s8-load-manifest/v2` |
| S8 optional | `aquatic-s8-location-evidence-correction-v1`; `s8-overlap-recheck/v1` (hash pin only, never executed) |
| Retained | `retained-held-staging-interchange/v2`, `retained-load-manifest/v2`, `retained-overlap-candidate-list/v2` (mandatory), `retained-location-binding-proposal/v1` |
| Retained optional | `aquatic-retained-load-permission-v1` |
| Both | `cohort-evidence-index/v1` (section 5), and a prior `cohort-diagnostic-report/v1` |

Saved-evidence receipt dialects that this release reconciles:
- The two interchange schemas, which give an evidence total. The retained interchange total holds
  only when its declared denominator verifies.
- `s8-intake-contract-result/v1`, which gives the intake location gate. It is reported as
  `RECEIPT_REPORTS_PASS` or `RECEIPT_REPORTS_FAIL`, and only for the full shape the audited intake
  contract emits (its exact keys and check version, well-formed station results, consistent counts,
  valid hashes, unique stations matching the unresolved list, and a PASS bound to a manifest with at
  least one station, each resolved by exactly its own claim with its evidence fields, no reasons
  and nothing unresolved; a FAIL only with a batch reason or an unresolved station, each unresolved
  station carrying reasons that match its claims; NO_STATIONS only with no stations; details only
  from, and always once for, the detail-bearing batch reasons; both main hashes outside
  MALFORMED_INPUT (all hashes null or both main hashes within it); MALFORMED_INPUT alone, with no station
  results and zero counts; an empty station list always with NO_STATIONS; no centroid claim after a
  rejected binding; unique station claims (in the builder's order), reasons and sorted events, and
  each event under exactly one station; each
  station result has exactly its form's
  keys with typed values);
  anything less is RECEIPT_SHAPE.
- `s8_aquatic_load:apply` and `retained_aquatic_load:apply`, the loaders' printed apply output. Each
  gives backend represented, backend verified, deferred and, for retained only, overlap held. It
  needs the target interchange hash and an equal `operation_key`. A retained receipt also needs
  `rehearsal: false` and a nonnegative integer `overlap_held`; every receipt needs its printed
  manifest and plan hashes and a complete readback in which nothing is left to insert or update and
  every represented position replays matched. In `check` the receipt must also name this
  candidate's canonical manifest hash (else MANIFEST_MISMATCH); in `status` an apply receipt is bound
  by interchange and operation key only (the key the loader writes under), which is a stated limit.
- `s8_aquatic_load:dry-run` and `retained_aquatic_load:dry-run` are recognized, but they establish
  nothing. A printed dry-run receipt carries no input identity, so its target cannot be matched
  (TARGET_NOT_IN_RECEIPT): it is attributed only, never an exception.

Every other dialect, unsupported claim or bare pointer stays attributed, with the stage
NOT_ESTABLISHED. Frontend-verified and owner-HITL-accepted are never established by this release,
and an apply receipt never establishes them.

## 4. Report: `cohort-diagnostic-report/v1`

The report is canonical JSON: sorted keys, ASCII only, ending in LF. A fixed-order ASCII text
rendering of the same content is available. It contains:

- **inputs:** role, schema, byte SHA-256 and, where a known format defines one, canonical SHA-256.
  For the S8 manifest that is SHA-256 of canonical JSON; for the retained manifest it is canonical
  JSON plus LF. It also gives hash, parse and schema state. Paths never appear.
- **findings:** check id, group, state, safe locator, count, what it blocks, dependency and reason.
  - Locators are field or schema templates such as `interchange.records[*].adjudication_ref`.
    Values, labels, row identifiers and occurrence ids are never included.
  - Groups: inputs, fields_roles, source_provenance, event_location, medium_destination,
    catalog_units_basis, scope_audience_hold_statistics, permission, overlap_capacity_evidence,
    denominators, dependency_reuse.
- **States** are kept distinct: OK, ISSUE, UNKNOWN, NOT_ASSESSED, UNEVALUABLE, NOT_ESTABLISHED,
  VERIFIED_REFUSAL, SUPPORTED_ABSENCE and ZERO. Aquatic's NOT_EVALUATED corresponds to an UNEVALUABLE
  dependent check. AWAITING_PERMISSION identifies a valid PRE separately, through
  `permission.pre_state`.
- **oracle:** for each equivalent structural stage, AGREES, DISAGREES or NOT_APPLICABLE (section 6).
- **destinations:** per-record class counts. The classes are:
  - SUPPORTED_MEASUREMENT;
  - PERMISSIBLE_COVERAGE_ONLY;
  - DEFERRED_PENDING_EVIDENCE;
  - DEFERRED_PENDING_DESTINATION;
  - VERIFIED_REFUSAL.

  SUPPORTED_EXPLICIT_UNKNOWN is station-level, not a per-record class: an evidence-backed unlocated
  station, reported on `LOCATION.EXPLICIT_UNLOCATED`.

  Rules:
  - A measurement is supported only with affirmative medium evidence. In this release that means
    only a printed retained medium of `sediment`.
  - An attributed medium claim can only reveal a conflict, which is deferred and counted.
  - A retained measured record needs an applicable unit rule (the planner's unit_rule); without one
    it is DEFERRED_PENDING_DESTINATION (UNIT_MAPPING_ABSENT).
  - A record depends on its station's location resolution: an unresolved station defers it
    (STATION_LOCATION_UNRESOLVED) and an unevaluable or unevaluated one (including a malformed
    retained location form) makes it UNEVALUABLE. A record or event with a structural fault is
    UNEVALUABLE before any other rule (a role outside the dialect alone, or a printed non-sediment
    medium, is not a structural fault). Then two outcomes are decided before any dependency or
    location rule because they hold whatever the location: a printed non-sediment medium that the
    current path refuses (VERIFIED_REFUSAL), and a role with no destination in the dialect
    (DEFERRED_PENDING_DESTINATION). Because the existing retained validator refuses the whole
    interchange on such a medium, the cross and overlap checks that depend on an accepted export
    stay UNEVALUABLE for that candidate.
  - A supported measurement or coverage-only outcome needs a structurally valid, export-pinned,
    cross-checked pair whose cross oracle agrees; otherwise the record is UNEVALUABLE
    (DEPENDS_ON_VALID_CROSS_CHECKED_PAIR). An S8 intake refusal or disagreement makes every station
    location UNEVALUABLE.
  - An author total is an ordinary POINT.
  - No display-only designation, numeric substitution, background treatment or statistical
    eligibility follows from any class.
- **tokens:** POINT, PRINTED_BOUND, NOT_ANALYZED, UNINTERPRETED_DASH, UNPARSED_LESS_THAN and
  NO_UNIT_TOKEN, counted separately and never coerced. A role that has no destination in the
  dialect is deferred pending destination.
- **counts:** evidence total, selected, deferred and deferred by reason, excluded or evidence-only,
  overlap-held, verified refusal and unevaluable. Backend represented, backend verified, frontend
  verified and owner HITL accepted come only from supported saved evidence. An absent denominator is
  UNKNOWN and yields no fraction; the lane is never reported complete.
- **evidence** gives per-entry hash, target, scope and freshness states. **reuse** gives the
  fingerprints and the reuse state (section 6).
- **result:** EXCEPTIONS_LISTED, NO_EXCEPTIONS_LISTED_DECISIONS_PENDING or
  NO_EXCEPTIONS_LISTED_PERMISSION_NOT_EVALUATED.

## 5. Evidence index: `cohort-evidence-index/v1`

The index is a JSON object with these fields:
- `schema`;
- `target`: `{dialect, interchange_sha256}`;
- `scope`: the operation key;
- `entries`.

Each entry has `role`, `target`, `scope`, `path`, `expected_sha256`, `observed_at` (UTC `...Z`),
`claim` and `receipt_dialect`. The `claim` holds `stage` and `counts`, and for a medium entry an
optional `medium`. Roles are:
- evidence_total;
- intake;
- loader_dry_run;
- loader_apply;
- overlap;
- capacity;
- medium;
- frontend;
- owner_acceptance.

Matching works as follows:
- **Incomplete entries:** an entry missing any field, or with an unrecognized role, a claim that is
  not an object naming its `stage` (a supported stage or null) and its `counts` (supported stages,
  nonnegative integers), or a receipt dialect that is neither null nor a non-blank string, is a bare
  pointer and is never read. A null receipt dialect declares an attributed-only file.
- **Index target and scope:** a target or scope different from the index's is never read. In
  `check`, the index target must equal the supplied interchange, and its scope must equal the
  manifest `operation_key`. Without both, no entry is read
  (EVIDENCE.CANDIDATE_BINDING_UNAVAILABLE, UNEVALUABLE): a missing binding is never a wildcard. The
  same holds when the pair is not structurally valid, canonical, export-pinned and cross-checked.
- **Hash and target:** the hash, and then the receipt's own target, must match before the receipt is
  reconciled.
- **Rejected receipts:** a supported receipt rejected for its timestamp, hash, parse, shape,
  readback or binding is an exception (EVIDENCE.SUPPORTED_RECEIPT_REJECTED, ISSUE); unsupported and
  attributed-only entries stay attributed.
- **Disputes:** a claimed count that differs from the receipt makes that stage UNKNOWN (DISPUTED).
  So does a disagreement between two receipts.
- **Freshness:** an entry is FRESH or STALE against `--as-of` and `--max-age-hours`. It is
  INVALID_TIMESTAMP when malformed, when in the future, or when inconsistent, meaning one receipt
  (the same bytes, under any role) was observed at two different times. It is NOT_EVALUATED
  without a threshold. An INVALID_TIMESTAMP entry is never read or reconciled; inconsistency is
  detected before any entry is read. A present but invalid timestamp is reported first
  (INVALID_TIMESTAMP_<cause>); an absent one makes a bare pointer.
- **Unusable index:** a named index that is malformed, unsupported or hash-mismatched is reported as
  INDEX_INPUT_UNUSABLE, never as "no evidence supplied".
- **Readback:** an apply receipt establishes nothing when its readback is negative or exceeds the
  represented count (INCONSISTENT_READBACK).
- **Unusable interchange:** in `check`, an interchange that is unusable or mismatches its expected
  hash is no candidate target, so no index entry is read. The same holds when the manifest's
  `export_sha256` does not pin the supplied interchange bytes (PROVENANCE.EXPORT_PIN_MISMATCH): the
  pair is unbound, so cross, overlap, kind and destination checks that need the manifest are
  UNEVALUABLE.
- **Interchange receipts:** an interchange receipt establishes evidence_total only when the existing
  pure validator for its dialect accepts it (else RECEIPT_INTERCHANGE_INVALID).
- **Role binding:** evidence_total reconciles only an interchange, intake only the intake result,
  and loader_apply and loader_dry_run only the loader dialects. Any other pairing stays attributed
  (ROLE_DIALECT_MISMATCH). Each receipt dialect also belongs to one target dialect: an S8 receipt
  never reconciles a retained target, nor the reverse (RECEIPT_NOT_FOR_TARGET_DIALECT). No dialect
  establishes overlap, capacity, medium, frontend or owner acceptance in this release.
- **Intake manifest:** in `check`, an intake receipt must also name the supplied manifest bytes. If no
  manifest bytes are supplied, the receipt is not bound (MANIFEST_UNAVAILABLE). In `status` it is
  bound to the interchange only.
- **Medium claims:** an attributed medium claim is considered only after its hash, target and scope
  match, and even then it can only reveal a conflict. A blank claim is ignored. A printed retained
  non-sediment medium stays a VERIFIED_REFUSAL whatever an attributed claim says.

## 6. Reuse and the structural oracle

The S8 planner, the retained planner and the intake module's `check_intake` path were audited.
- **S8 planner:** standard library only; `datetime` is used only for `date.fromisoformat`.
- **Retained planner:** loads the S8 planner by explicit path through importlib.
- **`check_intake`:** bytes in, a dict out. The module's freeze functions are never called.

No executor, database driver or replica harness is imported.

The diagnostic reuses these pure helpers:
- `loads_strict`;
- `_check_cell_and_labels`;
- `_validate_scopes_shape`;
- `event_identity`;
- `printed_threshold`;
- `location_expectations`;
- `unbound_mapped_occurrences`;
- `station_location_problems`;
- `validate_position`;
- `validate_unit_rules`;
- `location_binding_proposal`;
- `validate_overlap_list`;
- `kind_of`.

The existing validators stop at the first fault. They therefore serve as an oracle on the same
inputs at the same stage:

| Dialect | Stage | Validator |
|---|---|---|
| S8 | interchange | `validate_export` |
| S8 | manifest | `validate_manifest` |
| S8 | cross-bindings | `validate_bindings` |
| S8 | station resolution | intake `check_intake` |
| S8 | kinds | `_kinds` |
| Retained | interchange | `validate_export` |
| Retained | manifest | `validate_manifest` |
| Retained | cross | `validate_cross` |
| Retained | kinds | `kind_of` |

Dependent stages run only on structurally valid inputs. A refusal the enumeration does not explain,
or an enumeration issue the validator accepts, is a DISAGREES stage plus an `ORACLE.DISAGREEMENT`
ISSUE. A stage the validator refuses is never reported clean.

Semantic and evidence findings, such as medium, location evidence, freshness and destination
classes, have their own expectations and never use the oracle. A missing later stage is not a PRE
failure:
- an S8 PRE with `load_permission: false` is VALID_PRE_AWAITING_PERMISSION;
- a retained permission's candidate-plan pin is UNEVALUABLE without saved plan evidence, and the
  pre-state is then VALID_PRE_PERMISSION_UNEVALUABLE (distinct from awaiting permission); the
  permission contents are checked by the existing pure validator (PERMISSION.CONTENTS);
- an S8 overlap recheck file that is unreadable, malformed or unsupported pins nothing
  (OVERLAP.RECHECK_PIN is UNEVALUABLE).

**Reuse.** A prior report is compared by its planned-row fingerprint. With the same rows:
- a changed overlap, catalog, scientific-role, audience, location (S8 correction or retained
  binding pin and bytes), target (DRA identity and operation key) or medium-evidence term (each
  accepted medium entry's matched byte digest and claim, unknown when the index was not
  evaluated; the
  audience term includes the declared disposition scopes) gives RECHECK_REQUIRED,
  naming the dependency;
- an unknown term gives TARGETED_DECISION_REQUIRED;
- all terms unchanged gives only REUSE_CANDIDATE_NOT_A_GRANT.

## 7. Limits

- **First-fault documents:** the secondary documents are reported at the first fault: the overlap
  list, the binding proposal, the location correction and the permission shape. Collect-all
  enumeration covers the interchange, the manifest and the cross checks.
- **Unestablished stages:** live overlap and capacity are never established offline, and a printed
  dry-run receipt cannot be target-matched.
- **Medium conventions:** S8 has no in-band medium field. Aquatic's S8 medium-evidence reference
  convention is an open detail, so S8 POINTs stay DEFERRED_PENDING_EVIDENCE until it exists.
- **Measurement:** prospective milestones, from input ready to a frontend-visible held cohort, are
  measured by L2 records. No speed target is set without a baseline.
- **Stage failures:** an unexpected exception in any stage becomes `DIAGNOSTIC.STAGE_FAILED`, an
  ISSUE carrying only the class name. The run continues and independent findings still report.
  This includes a record whose destination cannot be classified. After a locations failure the
  location counts are null, and after an evidence-index failure the evidence block reads
  STAGE_FAILED, never "no evidence supplied".
- **Denominators:** a denominator is UNKNOWN unless its records verify (every listed record well
  formed). For retained, the evidence-only list and the declared denominator must verify too. A
  non-blank unknown evidence role is named (UNSUPPORTED_ROLE) and never read, unless an invalid
  timestamp is reported first. A supplied
  retained binding proposal is validated even when no station uses Form B.
- **Record counts:** selected, deferred, verified_refusal, unevaluable and the retained
  overlap_held count are UNKNOWN (RECORDS_NOT_ENUMERATED) unless the records are a listed array that
  was enumerated and classified without a stage failure (enumeration, kinds, kinds oracle,
  destinations, locations or cross) and without a kinds-oracle disagreement. They
  are never a ZERO derived from a substituted empty list. Location counts are null unless every
  station element was a uniquely keyed object. With no usable interchange, or after an
  enumeration failure, the locations, tokens and destinations blocks are null and the cohort
  station capacity check is not reported. When records are not a list, tokens and destinations are
  null; after a kinds or destinations failure, destinations is null. After an evidence-index
  failure (check or status) the stage counts carry the reason STAGE_FAILED.

## 8. Verification

The suite uses only synthetic fixtures. It covers the 13 acceptance cases of the Phase 1 plan,
section 15, which are mapped in the test module docstring. Its checks include:
- forbidden-IO interception: socket, subprocess, shell, directory scan and clock calls;
- import checks: no executor or driver is imported;
- inputs left unchanged;
- one new report file only;
- an AST check of the source;
- redaction of a private marker and of temporary paths;
- byte-identical repeats.

Run it from the repository root with bytecode writes disabled:

```
python -B -I -m unittest discover -s scripts/matrix-map/cohort -t scripts/matrix-map/cohort -p "test_cohort_diag.py"
```
