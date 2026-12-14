# Matrix Options and Matrix Map -- Current Lane Status

**Lifecycle:** AUTHORITATIVE
**Scope:** the Matrix Options and Matrix Map / Option C lane ONLY. This file does NOT claim global
project status; that stays in `docs/INDEX.md`. One bounded exception, flagged here so it does not
read as scope creep: section 5 is a COORDINATION RECORD for the adjacent Wiki-KB / Graphify lane. It
makes no status claim about that lane on this file's own authority -- it relays that lane's supplied
wording, chiefly to record which adjacent claims must NOT be made -- and that lane's authority
remains `docs/WIKI_KB_OPERATIONS_2026_07.md`.

**Declared deviation from `current_status_claims_policy`, stated plainly rather than
reinterpreted.** That policy reads: "Only docs/INDEX.md may claim global 'current project status'
or host volatile metrics." This file complies with the first clause -- it makes no global
current-status claim -- but it DOES deviate from the second: sections 1.1, 2 and 2.1 host volatile
lane metrics. The deviation is deliberate, because a lane status document that cannot state its own
figures is not usable. It is bounded by three conditions: the manifest `facts` block remains the
CANONICAL store and this file defers to it on any disagreement; every figure here carries a
verification date; and the co-update rule in item 4 below names every site that must move together.
If the owner prefers, the durable fix is a lane-scoped carve-out added to
`current_status_claims_policy` itself -- that is a manifest policy change and was not made
unilaterally here.
**Baseline verification for sections 1-3.4 and 4-7:** Correction 001 working-tree candidate based on HEAD
`f609b8ebc4ac3a6732bafb1d5caf409879805017`
**Baseline verification date:** 2026-08-28. Section 3.5 records its dated v0.9.91 history;
section 3.6 carries its own dates (2026-11-20 scope and ledger facts; 2026-11-22 merge, deployment,
activation and smoke record) and is not a claim that the earlier baseline sections were reverified
then. Section 1.6, the re-derived migration figure and forward-consequence paragraph in section
1.4, and item 5 of sections 7.1 and 8.2 carry their own 2026-12-09 date (S8 admin-only staging
branch), updated 2026-12-11 for the production application of that migration (section 1.6) and
2026-12-12 for the Total PCB owner routing convention and loader hardening (section 1.6, and item 5
of sections 7.1 and 8.2), and 2026-12-13 for the first held S8 load (one canary record), the
active full-dataset mission and the N1 source-position coverage design (not applied) (section 1.6, and item 5 of sections 7.1 and 8.2), and
likewise do not reverify the baseline.
**Supersedes for CURRENT status:** the dated Matrix Options status snapshots listed in section 6.

---

## 0. How to use this file

This is the SINGLE current-status entrypoint for the Matrix Options lane. It exists because the
lane had accumulated many dated snapshots whose claims had drifted apart and, in several cases,
had been overtaken by shipped code.

Rules:

1. This file states lane state within the verification date and source scope of each section.
2. The dated snapshots in section 6 remain valid as HISTORICAL claim lists tied to their own dates.
   Where they contradict this file, THIS file is current and they are not.
3. Baseline claims were verified from the baseline source state named above, recomputation over
   catalog files, or named evidence. Section 3.6 has its own dated release evidence. Claims
   that could not be verified are marked as such rather than repeated from prior prose.
4. Do not add volatile project-wide metrics here. Lane facts are recorded CANONICALLY in the
   manifest under `facts.matrix_options_catalog` and `facts.option_c_d2_apply`, with provenance.
   This file states those numerals in its section 1 and section 2 tables and, where a passage
   exists to EXPLAIN a figure, in that passage too (sections 1.1, 1.2, 1.3, 1.4, 2, 2.1, 7.2 and
   7.4 -- note section 2 carries the pathway record split in PROSE as well as in its table, and
   7.2 item 2 names the superseded-source count).
   Section 1.4's migration-count denominator is the most volatile figure in this document -- it
   moves on the very next migration added -- so treat it as the first thing to re-derive. That is
   deliberate
   but it means the numerals are NOT single-occurrence within this file: **when a catalog or Option
   C figure changes, update the manifest AND every table and passage here together.** Do not add new
   restatements of LIVE-STATUS figures, and do not copy live figures into other markdown files, per
   the manifest `facts_policy` ban on hardcoding volatile counts across multiple markdown files.

   Two deliberate exceptions:
   - **`docs/INDEX.md`** may carry these figures. The manifest `current_status_claims_policy`
     names it as the ONE file permitted to claim current status and host volatile metrics, so its
     restatement is sanctioned by policy rather than excused by this rule.
   - **Dated historical restatements of a past event** -- the 2026-08-01 acceptance figures
     recounted in the `docs/LESSONS.md` entry, and the counts named in the supersession banners on
     the dated snapshots and in the pre-apply runbook banner -- are permitted, because they record
     what was measured on a specific date and do NOT purport to track current state. They must stay
     date-pinned and must NEVER be updated to track live values; if a figure changes, the historical
     restatement stays exactly as it was.

**Evidence-path caveat (important).** The mission-control evidence artifacts cited below live under
`.tmp/`, which is git-ignored (`/.tmp/` in `.gitignore`) and exists only in the PRIMARY checkout
`C:\Projects\SSTAC-Dashboard`, not in a fresh clone and not in this or any other worktree. They are
untracked local scratch. The durable, in-repository record of the figures they support is the
manifest `facts.option_c_d2_apply` block, which is what survives scratch cleanup. Treat the `.tmp/`
paths as provenance pointers for as long as that scratch exists, not as permanently retrievable
citations.

---

## 1. Matrix Map / Option C -- database and lifecycle state

### 1.1 What is done

The Option C "D2" schema WAS APPLIED SUCCESSFULLY to the live project on 2026-08-01.

**Naming collision, read this first.** "D2" in this section means the Option C LIVE SQL APPLY owner
decision. It is UNRELATED to the catalog owner-decision series D1-D4 (dioxin TEQ promote, BaP
anchor, PCB Option A, BC remap) that appears in the 2026-07 Matrix Options documents. Resolving
Option C D2 resolved NOTHING in the catalog series. Do not restate the catalog series' status here:
its per-item OPEN/CLOSED state, with merge SHAs and per-item verification markers, is the register
in section 8.1. Read that register rather than any prose summary.

- Apply path: one-shot fail-closed pooler controller against the session pooler
  (`aws-1-ca-central-1.pooler.supabase.com:5432`), project `qyrhsieynzfgyuqzznap`.
- Apply receipt status: `GREEN_APPLIED_AND_POSTFLIGHT_VERIFIED`, advisory lock acquired, apply
  attempted once and returned successfully. No retry, no remediation, no migration-history action.
- Evidence:
  `.tmp/mission-control/option-c-d2-readiness-20260731/D2_POOLER_CONTROLLER/receipts/option-c-d2-live-20260801-01.json`
  and `.../D2_POOLER_CONTROLLER/D2_FINAL_ACCEPTANCE_20260801.md`.

**Three lifecycle tables** exist and passed postflight, in schema `matrix_map`:

1. `matrix_map.site_aggregate_publications`
2. `matrix_map.site_aggregate_publication_audit`
3. `matrix_map.site_aggregate_candidate_audit`

**All 15 required function signatures** passed postflight: `expected_signatures: 15`,
`matching_signatures: 15`, `missing: []`, `unexpected_overloads: []`. Note that these 15 are the
full set of required functions, not 15 client-callable RPCs: several are internal helpers and
trigger functions. The 15, all in schema `matrix_map`:

`apply_candidate_audit_publication_id_invariant(text, text)`,
`assert_conforming_dra_cluster_index(text, text, regclass)`,
`blank_trim(text)`,
`canonical_five_decimal_cluster(double precision, double precision)`,
`current_site_aggregate_snapshot(uuid, text)`,
`enforce_site_aggregate_publication_via_rpc()`,
`fetch_admin_site_aggregate_live_preview(uuid, text, integer)`,
`fetch_admin_site_aggregate_publications(uuid, integer, integer)`,
`fetch_published_site_aggregates(integer, integer)`,
`fetch_site_aggregate_candidate_audit(uuid)`,
`fetch_site_aggregate_publication_audit(uuid)`,
`flip_site_aggregate_public(uuid, boolean, uuid, text, timestamp with time zone)`,
`lock_site_aggregate_publication_sources()`,
`site_aggregate_count_bucket(integer)`,
`upsert_site_aggregate_candidate(uuid, text, double precision, double precision, text, uuid, text)`.

**Production admin preview** (admin-shaped projection) showed:

| Measure | Value |
|---|---|
| Aggregate sites | 118 |
| Samples represented | 4418 |
| Distinct coordinates | 118 |
| Map markers | 118 |
| Aggregate-table rows | 118 |

Evidence:
`.tmp/mission-control/option-c-d2-readiness-20260731/D2_POOLER_CONTROLLER/EXECUTOR_TO_MC/0009-final-independent-census.md`.

### 1.2 What has NOT happened

- **Member aggregate publication remains ZERO.** Member-facing evidence recorded published
  aggregate markers 0, Site Aggregates legend count 0, and aggregate-summary match count 0.
- **No candidate has been created and no publication has occurred.** Postflight publications:
  `published: 0, total: 0`. No lifecycle control (create / refresh / publish / unpublish) has been
  invoked against production.
- Schema application is NOT publication. The apply grants no lifecycle-write authority; candidate
  creation, refresh, publish, and unpublish each remain separately owner-gated.

### 1.2a Publication-semantics decision status

The two Option C owner sub-decisions are NOT in the same state, and documentation must not treat
them as a single open question:

- **Publication semantics: RESOLVED IN IMPLEMENTATION.** Shape (b) -- independent aggregate
  publication WITHOUT exposing samples -- is implemented and DEPLOYED as part of the 2026-08-01 D2
  apply. The deployed member path serves published aggregates from
  `site_aggregate_publications` and never touches `dras.public` or `samples.public`. However, shape
  (b) has NOT been EXERCISED: no candidate has been created and no publication has occurred, so
  the deployed path has never actually served a published aggregate.
- **`matrix_map.samples.public` disposition: REMAINS OPEN.** Deploying shape (b) did not decide it.
  Shape (b) is specifically the design that makes aggregate publication independent of that
  disposition, which is why the disposition can still be settled separately.

The dated packet `docs/MATRIX_MAP_OPTION_C_OWNER_DECISION_PACKET_2026-07-20.md` describes both as
open. That is correct FOR ITS DATE and the packet has deliberately not been edited; this section is
the current position.

### 1.3 Why the member aggregate layer is empty

Two independent reasons, and it is important not to confuse them:

1. **By design and currently operative:** the member path calls
   `matrix_map.fetch_published_site_aggregates`, which filters `WHERE is_published = true`.
   `site_aggregate_publications.is_published` defaults to `false` and there are zero publication
   rows, so the member layer returns nothing.
2. **Fail-closed fallback (not currently triggered):** if the member RPC were absent, the loader
   detects PostgREST `PGRST202` and fails closed, returning empty plus a `member_rpc_unavailable`
   error kind rather than dropping back to the wider legacy RLS computation. See the block marked
   "D1(c) FAIL_CLOSED - owner-approved 2026-07-27" in
   `src/lib/matrix-map/fetch-site-aggregates-server.ts`. Because postflight confirmed all 15
   required function signatures are live, this fallback is NOT the current cause of emptiness.

### 1.4 Repository-versus-database drift (IMPORTANT, unresolved)

The Option C tables and RPCs are LIVE in the database but have NO committed migration that creates
them. Re-derived 2026-12-09 on the S8 admin-staging branch (unchanged at origin/main 11d37bfb on
2026-12-11): 1 of the 51 files under `supabase/migrations/` references `site_aggregate`, and it is
the S8 release-control migration (section 1.6; applied to production 2026-12-11), whose only such
references are a guard trigger on, and an existence check
against, the live `site_aggregate_publications` table; it creates no Option C schema. The schema
exists in the repo only as draft SQL at
`docs/design/matrix-map/OPTION_C_PHASE2_SITE_AGGREGATE_PUBLICATIONS_DRAFT_2026_07_24.sql`.

Consequence: a fresh environment provisioned from `supabase/migrations/` alone would NOT have the
Option C lifecycle schema, and the repository does not by itself record what is deployed. This is a
real drift between deployed state and version-controlled state. Reconciling it is an OWNER decision
(section 8.2, item 1) because writing a migration file that claims to create already-existing objects
has its own migration-history implications, and `supabase/migrations/` is append-only and
protected.

The drift now has a forward consequence as well (2026-12-09): the S8 migration presupposes that
live-only table, so it could not be applied to an environment provisioned from
`supabase/migrations/` alone. (Production, where the table exists, received it on 2026-12-11.) Its local replica tests run against a live-shape bootstrap
(`scripts/matrix-map/s8/replica/bootstrap_live_shape.sql`) whose objects are transcribed from live
state, which covers this table among the others the migration touches.

### 1.5 R20/R20-C1 controller workstream -- FROZEN, NOT A PRODUCTION PREREQUISITE

The R20 and R20-C1 evidence roots are frozen. No C2, R21, READY marker, or accepted-review receipt
is authorized.

- The final R20-C1 comprehensive review is RED with P0=0, P1=1, P2=0.
- Two AGY process-capable receipts report mechanically consistent 308/308 runs, but they do not
  record the controller or suite hashes at execution time.
- Exact-R20-byte execution provenance is therefore **UNPROVEN**. Post-hoc co-binding does not repair
  that causal gap.
- R20 is not a production prerequisite, is not canary authority, and must not be used in place of
  the attended application path.

Historical R16-R20 artifacts remain evidence for their own bounded runs, not production authority.

### 1.6 S8 admin-only staging release control -- APPLIED 2026-12-11; ONE HELD CANARY RECORD LOADED 2026-12-13; S8 NOT COMPLETE (first written 2026-12-09)

(The first held load, C1, was later performed on 2026-12-13 from branch `feat/s8-c1-final-prep-20261212`;
see "Held canary load" below.) Branch `feat/s8-admin-staging-20261208` prepares, but does NOT perform,
admin-only staging of the
Aquatic S8 cohort inside the EXISTING Database surfaces (the Matrix Options Interactive Map tab and
the standalone map). It adds no new page, view or mode.

What the branch contains:

- An append-only migration (applied to production 2026-12-11; see "Production application" below),
  `supabase/migrations/20261208120000_matrix_map_s8_release_control.sql`. It adds permanent
  release control for designated DRAs (release-control reference, consumer-hold marker, statistics
  mode, caveat), nullable source keys and provenance columns, a release-registration table bound to
  a content hash, and a guarded replacement of `flip_dra_public`: a release-controlled DRA
  publishes only for its registered publisher, against an open registration that matches the
  current content hash, under a per-DRA advisory lock. Triggers block private grants, site
  aggregates and hard deletes on release-controlled DRAs, guard content writes to their samples,
  events and measurements (serialized with substance writes), freeze their metadata, freeze
  deletion fields while they are public, and void open registrations on soft delete or on hold
  re-arm. It adds an explicit `unlocated` sample state: `samples.geometry`, `bnrrm_station_id` and
  `coordinate_quality_tier` become nullable TABLE-WIDE, guarded by coordinate-state consistency and
  station-identity CHECKs. It also adds release-aware read RPCs (including
  `fetch_unlocated_samples`) and replaces `fetch_samples_with_hidden_summary` so that members'
  hidden sample and DRA counts and hidden DRA ids exclude release-controlled DRAs, and the member
  `data_snapshot_version` ignores samples of release-controlled DRAs that are not public; for every
  caller, `data_snapshot_version` also gains an `|rc:` release-control digest suffix. Apart from
  that table-wide nullability and that suffix, ordinary DRAs keep their existing behaviour.
- A dry-run-default planner and loader under `scripts/matrix-map/s8/`, with synthetic-fixture unit
  tests and Docker replica suites. No held data, source payload or credential is in the repository.
- Frontend changes within the existing surfaces (no new page, route, view or mode), with supporting
  hooks, a store and a notice component: release-snapshot handling in the measurement table,
  statistics inputs and selection export route, an unlocated-sample list, a selection-size cap,
  and a user-switch guard (auth sync epoch) so a page served for one user is never rendered for
  another.

Production application (2026-12-11, owner-approved exact operation under the Supabase write gate):
the exact committed bytes (SHA256 `31826e49...a876`) were applied once through a session-pooler
applier as role `postgres` (the file owns its transaction), and one migration-history row was
recorded with the repository version and name (`20261208120000`,
`matrix_map_s8_release_control`), so for this migration the provider ledger and the repository
agree (contrast LESSONS 2026-11-20). The applier's postflight and an independent read-only
postflight were GREEN (all created objects, function fingerprints, grants and RLS as reviewed; row
counts unchanged; zero release-controlled DRAs and registrations), and the member hidden-summary
suppression is live. MCP `apply_migration` was not used. A signed-in admin smoke (auth session
created and revoked; no application write) was owner-classified FUNCTIONAL_GREEN with one invalid
harness assertion: the new release-aware RPCs answer 200, no S8 UI renders, and database counts
were identical before and after.

Held canary load (2026-12-13, owner-approved exact write under the Supabase write gate): the single
candidate C1 (one Total PCB point) was loaded ONCE, held, through the reviewed loader at commit `20b5e7bd` of branch `feat/s8-c1-final-prep-20261212`
(PR #839, unmerged at load time). The write packet's review receipt is GREEN: Opus Leg 1a and Leg 1b
and codex `gpt-5.6-luna` rounds on earlier packet revisions, and the final codex `gpt-5.6-sol` xhigh
round on the executed packet bytes. Three disclosed residuals were accepted at P3: a parent-table
update race (detectable by the postflight write-counter check, which passed); the overlap query had
not been exercised inside a locked write transaction beforehand (cost or timeout risk only; it fails
safe); and a compensation sentinel could stay claimed if its helper exited (compensation was not run). The load created one new
release-controlled, non-public DRA (statistics mode S3, consumer hold and basis caveat set, no site)
with one unlocated sample, one event and one measurement plus its audit row; readback matched. The
fresh preflight and the matrix_map write counter matched before the write. Postflight was GREEN:
every decisive field matched the packet; the tested admin account sees the one unlocated record
(matrix_admin passes the same visibility gate by design but was not separately tested); for the
tested member account the read RPCs and direct reads of the DRA, sample and measurement tables
returned nothing of it, and the member hidden sample/DRA counts did not change (held DRAs stay
suppressed); no other session held a matrix_map write lock, and the write counters moved by exactly
the five own inserts. The pre-approved compensation (soft delete) was not needed and was not run.
A signed-in check of the record in the Database UI has NOT been run (separate owner gate).

What has NOT happened: no catalog entry, grant, release registration, publication, member
exposure or subsequent hold change has occurred (the load created the DRA with its hold set); no other
S8 record has been loaded.

Full-dataset mission (ACTIVE since 2026-12-13; the C1 load is a canary, NOT completion): the goal is
that ALL 374 retained S8 table positions are truthfully represented through the existing Database
backend and frontend, verified end to end and ready for owner review. Accounting at 2026-12-13:
represented 1, pending 373, against the 374 retained positions counted in Aquatic's authenticated
remaining-cohort record of 2026-12-13 (private lane evidence; the per-category breakdown stays there). Each
further load is its own exact owner-approved write under the S8 plan's representation rules: nothing
is stored as anything other than what the source prints, and new catalog rows are owner and Aquatic
gated.

Source-position coverage (N1; branch `feat/s8-n1-coverage-20261213`; code and a DRAFT migration, NOT applied, no data):
table positions that are not numeric measurements (printed not-analyzed cells, and printed less-than values whose
detection-limit meaning is not established) get a separate, non-measurement store. The new append-only migration
`supabase/migrations/20261214120000_matrix_map_s8_source_positions.sql` adds `matrix_map.source_positions`: one row per
recorded source position of a release-controlled DRA (MEASURED, linked to its measurement; NOT_ANALYZED, with the
verbatim printed text and no value; PRINTED_LESS_THAN, with the printed threshold, never a detection limit). It has no
value, detection-limit, qualifier or censoring column, is readable only through a new release-aware RPC
(`fetch_coverage_with_release_state`, same visibility as the other S8 read RPCs, server-side filters, bounded pages),
and is bound into the release content hash and the publication guard; DRAs without positions keep byte-identical hashes.
Guards keep S8 measurements, their source positions and their parents consistent (deferred linkage checks, no
reparenting, no publication of a release-controlled DRA whose S8 measurements lack their positions). In the existing
Database right panel a `Measurements` / `Coverage` switch shows, for the selected samples, each recorded position as
"Measured", "Not analyzed (source NA)" or "Printed less-than (detection-limit meaning not established)", with status and
analyte-column filters and an admin-only coverage CSV; positions never enter the measurement table, its filters, its CSV or
the statistics. The switch is not rendered while the RPC does not exist (before the migration is applied). The S8 loader
writes positions only with Aquatic permission references per kind, writes a MEASURED position for every S8 measurement,
and locks every table its overlap re-check reads. Applying the migration is a separate owner-approved Supabase write;
after it, the earlier loader commit can no longer write S8 measurements.

Load readiness (2026-12-11, updated 2026-12-12; SUPERSEDED for C1 on 2026-12-13, see the held canary
load above): the smallest exact held candidate ("C1") is a single Total PCB point from the Aquatic S8
evidence. At that time it was not loadable: Aquatic load permission (C1-Q6) was then false; Aquatic
later granted evidence-side load permission for that exact record and the exact reviewed candidate
bytes in its C1-Q6 R2 response (not a write authorization; the write was separately owner-approved). On 2026-12-11 the catalog mapping was
NOT_ESTABLISHED: two live catalog keys (`total_pcb`, `total_pcbs`) are both label-compatible, no
tracked code or document defines Total PCB or routes it to one of them, and both keys are mechanical
slugs of differing source labels from the BN-RRM ETL, whose `alias_overrides` is empty and which
never merges keys. On 2026-12-12 Aquatic recorded an owner-selected routing CONVENTION for held S8
reported Total PCB (relayed through HQ; the exact choice time is not established): route it to the
existing key `total_pcbs`, as AQ-S8-TOTAL-PCB-OWNER-ROUTING-20261212 (SHA256 931fbbf6...). It is
routing only: no synonymy with `total_pcb`, no method equivalence, comparability or background
eligibility, no recalculation (the summation basis is not established in retained evidence), no
catalog-wide canonical status and no change to `total_pcb`. It applies prospectively and does not extend silently: every occurrence needs
its own exact binding. No catalog row changed. Correction: the 2026-12-11 text said the Matrix
Options PCB key-consolidation brief "awaits an owner ruling". That was stale. The brief concerns the
Matrix Options library catalog, not `matrix_map`; it was ruled 2026-07-13 to 2026-07-16 (D3 row of
the catalog owner-decision register, section 8.1), with the cosmetic Total-PCBs re-key deferred
behind QP and exact-write gates. It is context only and grants no `matrix_map` identity.

The loader refuses any unresolved `AQUATIC_PENDING` placeholder or draft status (finding P2-1 of
the C1 preparation review; branch `feat/s8-c1-loader-pending-refusal-20261211`). Since 2026-12-12
(branch `feat/s8-c1-final-prep-20261212`) it also requires:

- a per-occurrence catalog binding (mapping reference, decision SHA256, route key equal to the
  substance map key, qualification text), written into each loaded row's notes, so the routing
  decision stays resolvable from the stored row; an occurrence without a binding is rejected;
- a non-blank reference (form checked) whenever the interchange grants load permission, naming the
  Aquatic disposition that grants it;
- a manifest pin of a fresh read-only overlap rerun (an earlier overlap screen is not evergreen; the
  loader checks the pin's form, and its freshness is verified by the builder and the write-packet
  review);
- the overlap query itself, as a separate file pinned by `overlap_recheck_sha256` in the manifest
  (kept out of the repository). Dry-run and apply re-run it, the apply inside its write transaction
  after the measurement-table lock and before any insert, in a read-only savepoint. Either refuses
  unless the result, minus its timestamp and snapshot fields, hashes to the pinned
  `overlap_substantive_sha256`, so a row committed after the preflight cannot slip in as a duplicate.
  The loader also refuses an autocommit database connection;
- the running loader modules to be byte-identical (blob ids computed from the raw bytes) to the
  reviewed commit pinned as `loader_git_sha`, with no extra entry in the loader directory, checked
  before any database read; the per-occurrence bindings are checked for consistency even while load
  permission is withheld, and in the offline validate mode.

A dry-run still refuses while load permission is withheld; there is no preview mode that plans
around that guard. The migration
file's own header still reads "DRAFT. NOT APPLIED"; that header is historical and the file is not
edited (applied migrations are append-only).

Review record for the committed bytes: Opus Leg 1a GREEN, codex `gpt-5.6-luna` with no findings,
and the final codex `gpt-5.6-sol` xhigh round GREEN (no verified P0/P1/P2). The overlap re-check
(2026-12-12, follow-up commit on the same branch) has its own review record: Opus Leg 1a GREEN
(P3s applied), codex `gpt-5.6-luna` with no findings, and the final codex `gpt-5.6-sol` xhigh round
GREEN (no P0/P1/P2).

Remaining gates, each separately OWNER-GATED and none pre-authorized by merging the branch:

1. DONE 2026-12-11: applying the migration under the Supabase write gate (exact bytes, codex
   GREEN on the exact operation, explicit owner approval; MCP `apply_migration` not used).
2. Any S8 load (the first, C1, DONE 2026-12-13; every further load is its own gate), which also
   needs the Aquatic deliverables: a hash-pinned HELD staging interchange
   (explicitly not a consumer-release typed export),
   station-identity and overlap adjudication, document provenance, bound semantics, a catalog
   mapping, statistics and release dispositions, load permission, and an issued release-control
   reference for the cohort.
3. Registering a member release: an owner-approved write that binds the cohort's content hash and
   publisher and records its statistics mode.
4. Publication, by the owner in-app only.

Known low-severity residuals accepted for staging (P3, not defects blocking the branch): a
registration written concurrently with a soft delete can survive it; a hold re-arm under
REPEATABLE READ or SERIALIZABLE isolation can miss a racing registration; a re-arm can deadlock
against publication, which fails closed; a sign-out that stalls also delays a refresh started
during it.

---

## 2. Input catalog

The Matrix Options input catalog is **repository-local structured JSON**, NOT a Supabase-backed
catalog. It is imported statically at build time by
`src/lib/matrix-options/provenance/catalog.ts` from `matrix_research/reference_catalog/`
(`parameter_values.json`, `human_health_trv_values.json`, `eco_values.json`, `sources.json`,
`equations.json`). No database client, fetch, or Supabase table is involved on the read path.

Metrics recomputed from the actual catalog files at the pinned SHA on 2026-08-03 (canonical store:
manifest `facts.matrix_options_catalog`):

| Measure | Value |
|---|---|
| Parameter records (total) | 1783 |
| Distinct substances | 561 |
| Pathways | 4 |
| `qa_status` approved | 1312 |
| `qa_status` needs_review | 422 |
| `qa_status` superseded | 49 |
| Current defaults (`default_status = current_default`) | 84 |
| Sources (total) | 43 |
| Sources current | 27 |
| Sources needing currentness review | 15 |
| Sources superseded | 1 |
| Equation records | 5 |
| Equation records still `needs_review` | 5 (all) |

The four pathway identifiers are `human-health-direct` (988 records), `human-health-food` (690),
`eco-direct-eqp` (55), and `eco-food-bsaf` (50).

Every one of these figures was independently recomputed rather than copied forward, and each
matched the previously reported value.

### 2.1 Default coverage (use these figures, not a record-to-substance comparison)

The 84 `current_default` RECORDS must not be compared directly against the 561 distinct substances:
those are different units and the comparison overstates the gap. A default is designated per
substance/pathway/input slot, so the slot count is the correct denominator.

| Granularity | Total | With a current default | Without |
|---|---|---|---|
| Distinct (substance, pathway) pairs | 1104 | 47 | 1057 |
| Distinct (substance, pathway, input_key) slots | 1386 | 84 | 1302 |

**Coverage claim:** 84 of 1386 substance/pathway/input slots (about 6 percent) have a designated
current default; 1302 do not. `input_key` is present on all 1783 records. Both figures were
independently recomputed, and the identities 47 + 1057 = 1104 and 84 + 1302 = 1386 were verified.
Canonical store: manifest `facts.matrix_options_catalog.default_coverage_input_slots`.

---

## 3. Calculators

All nine calculator and evidence surfaces below EXIST in source and are WIRED into the UI in the
current candidate. The Matrix Options route is `src/app/(dashboard)/matrix-options/page.tsx`, rendering
`src/components/MatrixDashboard.tsx`, which owns the tab registry.

| Surface | State | Primary implementation |
|---|---|---|
| Eco-Direct EqP | Implemented, wired | `src/components/matrix-options/EcoDirectEqPCalculator.tsx` |
| Eco-Food BSAF | Implemented, wired | `src/components/matrix-options/EcoFoodBSAFCalculator.tsx` |
| Human Health Direct Contact | Implemented, wired | `src/components/matrix-options/HHDirectContactCalculator.tsx` |
| Human Health Food Web | Implemented, wired | `src/components/matrix-options/HHFoodWebCalculator.tsx` |
| Human Health Inhalation | Implemented, wired, fail-closed by design | `src/components/matrix-options/HHInhalationCalculator.tsx` + `src/lib/matrix-options/inhalation/calculator.ts` |
| Cumulative TEQ / BaP-equivalent | Implemented, wired, standalone | `src/components/matrix-options/CumulativeEffectsCalculator.tsx` + `src/lib/matrix-options/cumulative.ts` |
| Background adjustment | Implemented, wired | `src/components/matrix-options/BackgroundAdjustment.tsx` |
| Provenance / value search; References and Values | Implemented, wired | `CalculatorValueSearchPanel.tsx`, `EvidenceLibrary.tsx`, `CalculatorProvenancePanel.tsx` |
| SSD Workbench | Implemented, wired (own top-level tab) | `src/components/matrix-options/SsdWorkbench.tsx` |

### 3.0 PR #791 Frontend Enablement Event (HISTORICAL; SUPERSEDED IN PART)

On 2026-08-23, PR #791 merged into `main` (`1602652be817ae78feeb37af380a2d4aa80f5e2f`, final reviewed
head `af930c2ca6d4be4b9ccd8dc03f9c2a8d0abb3bd2`) as an accepted frontend enablement event supporting
Phase 2 / L2 across 53 tracked paths. That merge remains a historical fact, but current source
supersedes its navigation and Methodology-restoration state: `MatrixDashboard.tsx` now has seven
top-level views and no Methodology by pathway view. The continuity record remains unchanged as the
record of what PR #791 delivered at merge time.

At merge time, PR #791 delivered these frontend features and polish:
- **Restored full 8-tab top-level registry** in `MatrixDashboard.tsx`: Guide, Modernizing Schedule 3.4,
  Methodology by pathway (`Jurisdictional Frameworks`), TWG Review, Database (`Interactive Map`),
  Calculator, SSD Workbench, and Catalogue (`References & Values`). This registry is historical and
  is superseded by the current seven-view registry.
- **Restored Methodology by pathway vertical side tabs**: EqP & AVS, Food Web (BSAF), and Human
  Health Pathways, with automatic keyboard activation and `demoteLeadingH1(...)` case-study
  rendering. This restoration is historical and superseded; the current UI has no Methodology view.
- **Full-fidelity print stylesheets**: Unclipped printing across prose and calculator tabs.
- **Evidence Library QA/QC & Candidate defaults control**: Restored the `Candidate defaults` quick
  review button with explicit `>=44px` two-axis touch targets (`min-h-[44px] min-w-[44px] justify-center`),
  and hardened QA/QC review persistence and deterministic state reduction.
- **Catalogue left-panel toggle**: Corrected toggle logic to evaluate `catalogLeftRailOverride` against
  `prev ?? showLeftPanel` with `showLeftPanel` in the dependency list.
- **A11y and code quality**: Minimum 44px touch targets, verified contrast, pure ASCII character sets,
  and complete six-gate verification suite.

Preserved historical continuity record:
`docs/continuity/qaqc-polish-pr791/PR791_FRONTEND_COMPLETION_2026_08_23.md`.

### 3.1 Human Health Inhalation is NOT scaffold-only and NOT parked

This corrects a claim repeated across several dated snapshots. `HHInhalationCalculator.tsx` is a
full calculator backed by `deriveInhalationStandards` in
`src/lib/matrix-options/inhalation/calculator.ts`, implementing the EPA/540/R-96/018 Eq. 5/8
VF+PEF combined-transport-factor approach with non-cancer (RfC / HQ) and cancer (IUR / target-risk)
derivation, and provenance wiring to exact catalog `parameter_value_id`s. It renders
unconditionally in the Calculator tab: no disabled state, no placeholder, no feature flag.

What IS true, and is a deliberate design contract rather than an unfinished implementation: per an
owner ruling dated 2026-07-17, VF (volatilization factor) and PEF (particulate emission factor) are
ALWAYS user-supplied and are never seeded, defaulted, or hardcoded. The pathway returns a blocked
state until a required transport factor is provided. Describe this as "implemented, fail-closed
pending user-supplied VF/PEF" -- never as "scaffold" or "parked".

### 3.2 The cumulative TEQ / BaP-equivalent UI IS implemented

This corrects the "A3b cumulative UI unimplemented / blocked" claim.
`CumulativeEffectsCalculator.tsx` is a rendered UI card in the Calculator tab with two sub-tools:
carcinogenic PAHs / BaP-equivalent (`computeBaPeq`, `computeBaPeqLifetime`, with an optional
lifetime ADAF-weighting toggle) and dioxin-like congener TEQ (`computeTEQ`). It provides the
per-congener and per-PAH INPUT GRIDS that A3b was scoped to deliver, including add-row and
remove-row controls and a selectable TEF edition.

The remaining half of the old A3b description is superseded rather than outstanding: registering
`computeTEQ` / `computeBaPeq` in `equationDispatch.ts` was deliberately NOT done. Per the recorded
"Decision D0", these reducers are intentionally not registered in the dispatch table and do not
extend the `ProvenancePathway` union; the component calls them directly. Verified: no reference to
either reducer exists in `src/lib/matrix-options/equationDispatch.ts`.

Consequence to document accurately: the cumulative tool is a STANDALONE screening tool. It does not
participate in the shared `CalculatorProvenancePanel` / frame-variant wiring that the other
calculators use. That is a design choice, not a gap.

### 3.3 Screening-only qualification (PRESERVE THIS)

Calculator outputs are screening-level and this qualification is rendered in the UI at two levels.
Both must be preserved in any documentation:

- Tab-level guide copy in `src/components/MatrixDashboard.tsx`, including
  "Calculator outputs remain screening-only until the full methodology package and validation gates
  are complete" and "Screening-only outputs still require professional judgment".
- Per-calculator result-panel copy, for example "Screening-grade value for options analysis" in
  `HHDirectContactCalculator.tsx` and `HHInhalationCalculator.tsx`.

Implementation completeness of a calculator does NOT imply methodology completeness. See section 7
for the methodology, default, and equation-validation work that remains.

### 3.4 Owner-approved v1 release boundary

The owner approved the following v1 definition on 2026-08-04:

- existing baseline screening calculators only; frame-specific calculator parity is not promised;
- desktop/tablet support at 768px or wider;
- PR-MAP-6, PR-MAP-7, and the mobile read-only summary deferred but retained after v1;
- aggregate publication excluded from v1; and
- any future publication blocked until repository-versus-database migration reconciliation and a
  separate owner-gated publication sequence are complete.

The Cohort 0 baseline-v1 reachability census is recorded in
`docs/design/matrix-options/COHORT0_BASELINE_V1_REACHABILITY_CENSUS_2026_08_04.md`. It covers all
426 selectable substances because no smaller v1 substance set has been selected. It performs no
regulatory-value selection or promotion.

### 3.5 Options Paper -- Working Draft + My Review longform UX (M1 + M2)

**Historical v0.9.91 milestone (2026-10-15): v0.9.91 was the default paper in production; reading,
review saving, submission and the admin review view are LIVE. The review backend (the three
`matrix_paper_review_*` tables and the save-draft / submit functions) was applied to the live
database on 2026-10-15 under exact owner approvals (activation plus a submit-body corrective), and
the one-shot production canary passed (GREEN). Record:
`docs/apply-drafts/MATRIX_PAPER_REVIEW_V0991_APPLIED_RECORD_2026_10_15.md`. Only v0.9.91 collects
responses; every earlier draft (including the predecessor 1.0.11) is read-only and does not
collect responses. R5 is not offered in the version selector (its registry entry and historical
read-only contracts are preserved). Open owner decision: the live migration ledger has no entry for
these objects (applied through `execute_sql`, not a migration), so preview branches and migration
replays do not contain them.**

This is a distinct sub-lane from the Matrix Options calculators (sections 2-3 above): a longform
reader/review workspace for the Options Paper itself, under
`src/app/(dashboard)/matrix-options/paper/**`, `src/components/matrix-options/paper/**`, and
`src/lib/matrix-options/paper/**`. The Working Draft (M1) and My Review (M2) workspaces are merged
and deployed. The server-side pieces (M3 persistence/save/submit/autosave and M5 admin view plus
CSV export at `/admin/matrix-options-paper-reviews`) are live since the database activation above;
the production canary package that proved them is `e2e/canary/CANARY_PACKAGE.md` (excluded from default e2e; run once on 2026-10-15, run ID
`canary-20261014-2849`; do not re-run it: its local marker refuses a rerun only in the worktree
that ran it, and the spec's no-prior-row precondition now stops any rerun before its first write).

**Paper environment flags** (names and meaning only; values are set in the deployment, never
committed; see the commented block in `.env.example`):
- `MATRIX_OPTIONS_PAPER_WORKSPACE`: master gate for the paper workspace; off redirects to the
  legacy TWG Review view.
- `MATRIX_OPTIONS_PAPER_REVIEW_NAVIGATION`: second gate; with the workspace flag also on it
  resolves `REVIEW_NAVIGATION` and the review routes are served (otherwise they answer 404).
- `MATRIX_OPTIONS_PAPER_NATIVE_DELIVERY`: set to `reviewed` to serve the owner-reviewed native
  figure model for v0.9.91 (anything else keeps native delivery off).
- `MATRIX_OPTIONS_PAPER_NATIVE_MODEL_SHA256` and `MATRIX_OPTIONS_PAPER_NATIVE_MODEL_BYTES`: the
  expected SHA-256 and byte size of the native figure model; delivery fails closed if they do not
  match the file.
- `MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR`: absolute path of a local private paper-asset root;
  honoured only in development/test (production reads private storage).
- `MATRIX_OPTIONS_NATIVE_FIGURE_CANDIDATE`: set to `local` to enable the local native-figure
  candidate path; honoured only in development/test.
- `MATRIX_PAPER_PRIVATE_FIXTURE`: test-harness mode (`required` or `skip`) for the private-fixture
  suites; `skip` is mandatory in GitHub Actions. Not read by the app at runtime.

- **Feature flags** (both read server-side from `process.env`, gated in this order):
  - `MATRIX_OPTIONS_PAPER_WORKSPACE` (`isMatrixOptionsPaperWorkspaceEnabled` /
    `resolveMatrixOptionsPaperReviewNavigationGate`, `src/lib/matrix-options/navigation.ts`): off ->
    the paper layout and legacy resolver redirect to the legacy TWG Review view
    (`/matrix-options?view=TWG%20Review`, gate `LEGACY_TWG_REVIEW`).
  - `MATRIX_OPTIONS_PAPER_REVIEW_NAVIGATION`: with the workspace flag on but this flag off, the gate
    resolves `PAPER_RESOLVER` and the legacy `TWGReviewPortal` still renders at
    `/matrix-options/paper/v/<version>`. With both flags on, the gate resolves `REVIEW_NAVIGATION`
    and every entry route redirects (307, never `permanentRedirect`) to the canonical Working Draft
    URL.
- **Routes** (`src/app/(dashboard)/matrix-options/paper/`):
  - `layout.tsx`: shared header/nav shell for the whole paper tree; redirects to legacy TWG Review
    when the workspace flag is off.
  - `page.tsx` and `v/[documentVersion]/page.tsx`: resolver pages that redirect per the gate above.
  - `publication/v/[documentVersion]/page.tsx`: the actual Working Draft / My Review workspace page.
    Validates `documentVersion` against `REVISED_PAPER_VERSION` (404 otherwise), parses and
    canonicalizes URL state (`parsePaperUrlState`; a 307 redirect to the canonical URL on an alias,
    missing mode, or unknown/repeated query value), authenticates cohort portions against the
    reviewer guide contract, and fail-closes to a reason-coded 404 on any recognized contract/
    validation failure (`URL_CONTEXT_UNAVAILABLE`, `GUIDE_AUTHENTICATION_FAILED`,
    `COHORT_RELEASE_MISMATCH`, `COHORT_PORTIONS_UNAVAILABLE`, `PAPER_DOCUMENT_UNAVAILABLE`) while
    rethrowing anything unrecognized.
  - `publication/v/[documentVersion]/nodes/[canonicalNodeId]/page.tsx` and
    `.../questions/[questionId]/page.tsx`: child routes that `redirect()` (307) to the canonical URL
    with `section=<anchor>`; unknown ids 404.
  - `review/v/[documentVersion]/**`: assignment/packet/review-item routes (My Review scaffolding).
- **Working Draft label and mode alias.** "Working Draft" replaces "Publication" in UI/aria/tests.
  URL state is `?mode=working-draft` (My Review is `?mode=my-review`); `mode=publication` is accepted
  as a legacy alias and canonicalized to `working-draft` via `PAPER_MODE_ALIASES`
  (`src/lib/matrix-options/paper/url-state.ts`). The `publication/` URL path segment itself is
  retained unchanged.
- **Rails (left Navigation, right Review Comments / Download Files).** Match the existing
  Catalogue/Calculator rail model in `src/components/MatrixDashboard.tsx` (no modal, no overlay, at
  any width); class parity is pinned by a drift test
  (`src/components/matrix-options/paper/__tests__/PaperRailDrift.test.ts`). Navigation opens by
  default at every width. At `lg` and up the shell is a flex row with independently scrolling rails
  (left `lg:w-80` collapsing to `lg:w-0`, right `lg:w-96`); below `lg` the rails stack in DOM order,
  a closed rail is `max-h-0 p-0 border-b-0` and `inert`, and opening a rail scrolls its content into
  view and moves focus to its heading, while closing one returns focus to its toggle. Rails are
  `print:hidden` and respect `motion-reduce:transition-none`.
- **Section focus and deep links.** Each chunk renders as
  `<section id="<anchor>" tabIndex={-1} aria-labelledby=...>`; a Navigation click scrolls to and
  focuses the section and updates `section` in the URL. The active section is tracked by
  `IntersectionObserver` and marked `aria-current="location"`. An S1 incremental section window
  (`src/lib/matrix-options/paper/section-window.ts`) serves only the initial (or deep-linked)
  depth-1 section server-side; every other section ships as an ordered placeholder descriptor
  (label and size only) and is fetched on demand from the guarded per-section API route (see
  `docs/API_REFERENCE.md`).
- **Centralized scroll authority and its guard.** Every scroll the workspace performs passes
  through `src/lib/matrix-options/paper/scroll-authority.ts` (AMENDMENT-M1-SCROLL-AUTHORITY-001):
  one ownership state, one activation-observation rule, one reveal lifecycle, one pin policy, and
  one arbitration predicate (`revealIsEntitled`), keyed to a causal activation identity rather than
  timers. It is framework-agnostic (no React import) and is the ONLY module in the paper tree
  allowed to call a raw scroll API; `src/lib/matrix-options/paper/__tests__/scroll-authority-guard.test.ts`
  fails the build of any other paper-tree file that calls one directly.

**My Review (M2), local-buffer only -- no server save, no submit, no autosave; those arrive in
M3.**
- **Left rail: cohort review navigation** (`CohortReviewNav.tsx`). Five collapsible cohort
  disclosures (`aria-expanded`); an expanded cohort lists both its authenticated portions and its
  review questions. Selecting a question updates `cohort`/`q` in URL state and moves focus to the
  question; the active question is `aria-current`.
- **Document column: stacked portions, not paginated.** The selected cohort's authenticated
  portions render all at once (`cohort-paper-stack` / `cohort-paper`), each with an "Open in
  Working Draft" canonical link (`mode=working-draft&section=<anchor>`, built from the existing
  `paperWorkspaceHref`/`serializePaperUrlState`). Unavailable portions are shown truthfully (no
  link, existing unavailable-state text); M1's single-portion "Paper portion N of M" pager is gone
  from this mode.
- **Right rail: Review Comments panel** (`ReviewCommentsPanel.tsx`), `lg:w-96`, open by default.
  One question at a time; the prompt renders as clean text via the existing `MathRenderer`/
  clean-text path (no raw markdown markers, no stray `$`). Textarea has a 16rem minimum that grows,
  a visible character count (limit 20000, enforced on both write and on read-back via
  `REVIEW_LOCAL_BUFFER_TEXT_LIMIT`; the count's `aria-live` is present only once remaining
  characters drop to <= 1000, so it does not re-announce every keystroke). Previous/Next are
  adjacent and equal width (`grid grid-cols-2`); "Jump to topic" is a full-width `<select>` below a
  divider. Progress text reads exactly "Question N of 12 - X drafted - Y submitted - Z changed
  since submit": X is computed from the local buffer (`countReviewLocalDrafted`); Y and Z are 0 in
  M2, computed by named functions (`computeSubmittedCount`, `computeChangedSinceSubmitCount`) that
  M3 fills in without changing the progress-string call site. A saved-questions list shows one
  status chip per question, in cohort order (12 total, spanning all 5 cohorts), and resumes any
  question directly. No control in this rail is a `<select>`, checkbox, radio, or `<label>`
  requesting a scroll-authority reveal; question navigation only moves focus (`preventScroll`),
  never a raw scroll API -- `scroll-authority.ts` itself is unmodified by M2.
- **Local-only draft buffer** (`src/lib/matrix-options/paper/review-local-buffer.ts`). Browser
  `localStorage`, every access wrapped in try/catch (unavailable storage degrades to an empty/no-op
  buffer, never breaks the UI). Key: `mtwg-paper-review:<userKey>:<documentVersion>:<questionId>`.
  No authenticated user id reaches `RevisedPaperWorkspace` through its existing props today, so
  `userKey` is the literal string `local` for every reader on a given browser/profile -- **not
  per-user, not synced across devices, and not cleared by anything in M2** (no clear-on-sign-out;
  that is M3 scope, per PLAN-R4 6.A). "Drafted" means non-empty buffered text. M3's eventual key
  scheme (`<userId>:<version>:<questionId>`, cleared on sign-out, replaced by real save/submit/
  autosave) supersedes this buffer; it is a reload-survival convenience only, not persistence.
- **URL state with Back support.** Cohort/question/section are reflected in the URL and restored
  on reload via the existing `url-state.ts` (unmodified by M2 -- no gap was proven against it).
  New in M2: a question change now calls `history.pushState` (PLAN-R4 6.C: "pushState on question
  change so Back works"); every other My Review URL change (cohort, portion) still uses
  `replaceState`. A `popstate` handler (added to `RevisedPaperWorkspace.tsx`, scoped to
  `mode=my-review`) re-parses the restored URL through the existing `parsePaperUrlState` and
  updates the visible cohort/question/progress state without requesting any scroll-authority
  reveal or scroll; it moves focus to the response section only if focus was already inside the
  Review Comments rail before Back was pressed, otherwise focus is left alone.

Documentation coverage for the M1 candidate follows PLAN-R4 section 10.4's manual checklist; see
`.tmp/mission-control/MATRIX-TWG-FRONTEND-RUN-001/m1/docs-r12/DOCS_CHECKLIST_M1.md`. The M2
checklist is `.tmp/mission-control/MATRIX-TWG-FRONTEND-RUN-001/m2/docs/DOCS_CHECKLIST_M2.md`.

### 3.6 Guided R2 review completion (updated 2026-11-22)

Architecture authority (read before ANY change to the Guided R2 page, routes, Supabase objects,
admin view or CSV): `docs/design/matrix-options/GUIDED_R2_REVIEW_ARCHITECTURE.md`. Content
revisions change content and configuration inside that system; they never authorize rebuilding
it, replacing its storage or disconnecting the admin/export paths.

Release (recorded 2026-11-22): PR #833 (head `1634662c17f540ead663cf021bfb025b46fa5633`, branch
`feat/matrix-r2-guided-completion-20261120`) MERGED to `main` at 2026-11-22T14:38:25Z as merge
commit `a125006786463964c3872296e5caf709ca78195c`. It carries four commits on base `45f3c080`:
`93780ab9` Save all, recovery and conflicts; `95733518` full-stack preview tooling; `0ec2afe2`
status, handoff and archives; `1634662c` the architecture authority. DEPLOYED and production ready:
the Vercel production deployment status for `a1250067` was success at 2026-11-22T14:41:40Z, and a
read-only, unauthenticated post-deploy smoke passed (10 of 10 probes).

Activation (2026-11-22): Guided R2 writes are ENABLED in production since 2026-11-22T17:10:53Z. The
`public.matrix_guided_r2_activation` row for `phase2-review-2026-11-fa356b89` (guided manifest
`25e9a8cf...b9ab576`, review manifest `da22c5f0...b1a75e`) is `true`. The enable was an exact,
codex-reviewed, owner-approved Supabase write, preceded by a read-only preflight (structure, grants
and baselines). The owner's approved disposition was `KEEP ENABLED ONLY IF SMOKE GREEN, ELSE 03 |
MAX WINDOW 60 MIN TO GREEN` (03 = the data-preserving disable below); the smoke was GREEN inside
the window, so the release stays enabled. The operator packet that ran it stays in ignored local
scratch and is not committed.

Authenticated production smoke (2026-11-22, GREEN, 22 of 22 checks, finished 17:12:15Z), using the
E2E test reviewer and E2E administrator accounts: the reviewer page opened writable with no
read-only notice; a disposable marker comment was saved (`Saved.`), survived a reload, and Finish
recorded a completion (`Review finished.`, `Last finished`); the administrator default view stayed
legacy v0.9.91 and the legacy CSV export returned 200; the `?view=guided` tab showed exactly one
row carrying the smoke marker (whole-paper comment, submitted); the guided CSV contained exactly one
marker row with `completionDigest` populated. A read-only database check after the smoke counted 1
guided entry, 1 completion and 2 events (1 save, 1 complete), and legacy v0.9.91 stayed at 2
responses / 12 events at every checkpoint. This establishes administrator visibility after a
reviewer save and real persistence through sign-in, RLS and the SECURITY DEFINER RPCs, which the
in-memory preview could not. The smoke data was then removed by an exact, reviewed, owner-approved
delete scoped to the marker; the read-only postflight afterwards (2026-11-22, about 17:22Z) showed
activation `true`, guided entries / completion / events 0/0/0, no marker row, table / policy /
function / grant structure checks true, and legacy v0.9.91 at 2 responses / 12 events.

Rollback and kill-switch boundaries. Each path is a separate Supabase write under the `CLAUDE.md`
write gate (exact SQL, codex GREEN, explicit owner approval); none is authorized here and none has
been run:
- Data-preserving disable: set the pinned activation row `enabled = false`. Grants are kept; every
  later save or finish returns read-only; the release can be re-enabled later.
- Stronger containment: the committed kill switch
  `docs/apply-drafts/MATRIX_GUIDED_R2_KILL_SWITCH_2026_11_16.sql` (sha256 `a33dfb62...9beea`) also
  revokes EXECUTE on the two write RPCs from `authenticated`; re-enabling after it also needs an
  exact re-grant of those two privileges.
- Neither path deletes entries, completions, events, functions or migration history.

Owner preview (2026-11-22): accepted on the non-Docker preview (`PREVIEW ACCEPTED`). Owner
evidence: the reviewer could type and save comments successfully.

Provider facts (ledger recorded 2026-11-20; the activation-row, row-count and structure facts are
from the 2026-11-22 activation above):
- The reviewer-to-admin parity work merged in PR #832 (merge `45f3c080`). Its admission migration
  is APPLIED to production: the ledger records it as version `20261120060356`, while the repo file
  is `supabase/migrations/20261118000001_matrix_guided_r2_all_users_write_admission.sql` (same
  bytes, sha256 `06f55a31...5555`). Do not repair the ledger; anyone using the Supabase CLI against
  production should expect that version mismatch.
- Production activation is `true` (since 2026-11-22T17:10:53Z). Snapshot at the cleanup
  postflight (2026-11-22, about 17:22Z): guided entries/completion/events 0/0/0; legacy v0.9.91 2
  responses / 12 events. Writes are open to reviewers, so later counts will differ.
- The merged release (PR #833) removes the `MATRIX_R2_GUIDED_REVIEW_WRITES` route flag. The
  database activation row is the single write switch: both write RPCs check it first, and it
  already covered direct PostgREST callers, which the route flag never did. Removing the flag drops
  one route-layer defense-in-depth key; the replacement evidence is two-sided route tests and the
  SQL source-guard tests. The disposable local full stack's direct-RPC and activation-ACL checks
  were never run end to end (that route is retired, below); production grant and structure checks
  passed in the 2026-11-22 activation preflight and postflight, and the authenticated smoke above
  exercised the production RPC write path.
- Reviewers get "Save all unsaved changes" and "Save all and finish". The queue saves one target at
  a time, never resends a saved target, waits for `Retry-After` (60 s) on the RPC's 24-events-per-
  minute limit (or the route rate limiter's 429, normalized to the same outcome) and resumes with
  only the remaining targets, and stops on any conflict. Each tab keeps its own base revision for
  every draft, so a stale draft stays a blocked conflict until the reviewer chooses Keep or Use saved.
  Browser recovery copies are kept per page instance (two tabs never replace or delete each other's
  copy); a reload adopts the tab's own previous instance first, and long-dead copies are cleaned up
  only after a bounded age (`src/lib/matrix-options/paper/guided-r2-local-drafts.ts`).
- The admin destination still opens on legacy v0.9.91; Guided R2 is the `?view=guided` tab.
- `docs/apply-drafts/MATRIX_GUIDED_R2_PROVIDER_PACKET_2026_11_16.md` (hash-pinned, not edited) still
  describes the route flag as separately required; that wording is superseded by this section. The
  Vercel `MATRIX_R2_GUIDED_REVIEW_WRITES` key no longer has any effect and was not removed
  in this release; removing it needs its own owner approval, so nobody mistakes it for a kill switch.

Scope (owner-approved scope reduction, 2026-11-20): the merged release restores Guided R2 product
parity (reviewer and administrator experience, legacy v0.9.91 read-only history) and adds a
disposable local full-stack preview (tooling retained, but RETIRED as a preview route; below). It
commits NO production go-live packet and no activation or canary tooling; the 2026-11-22 activation
above used a separately reviewed, owner-approved operator packet that is not committed.

Accepted preview (non-Docker, 2026-11-22): `scripts/matrix-options/run-r2-guided-preview.ps1
-SourceRoot <R2 source>` (`next dev` on 127.0.0.1:49232, `MATRIX_R2_REVIEW_PREVIEW=1`, dead Supabase
URL). Reviewer `/r2-guided-fixture` renders the real `R2GuidedReview` over the real paper and
figures (byte and SHA-256 checked against the release); administrator `/r2-guided-admin-fixture`
renders the real `GuidedAdminClient`; CSV `/api/matrix-options/paper/preview-r2?admin=csv`. Storage
is the in-memory preview service (anonymous per-browser sessions, lost when the server stops). It
proves frontend interaction and the shared admin and CSV components; it does NOT prove sign-in,
RLS, the SECURITY DEFINER RPCs, activation, admission, private-storage delivery or account
deletion. Production persistence was proven separately by the 2026-11-22 authenticated production
smoke recorded above.

RETIRED (2026-11-22, Mission Control correction): the Docker-based disposable full-stack preview
(`scripts/matrix-options/r2-fullstack-preview.ps1` with `r2-fullstack-bootstrap/`,
`playwright.r2-fullstack.config.ts`, `e2e/matrix-options-paper-r2-fullstack.spec.ts`) is no longer
an owner preview route and is not required for page operation. Its `up` was never run for this
candidate (the read-only prerequisite audit stopped on the Docker loopback and engine state); no
run, port reservation, container or volume was created. The files remain in the repository
unchanged. The external owner launcher `C:\Users\jasen\.codex\p\matrix-r2-preview.ps1` is retired
and must not be regenerated or used.

The superseded parity record is `docs/continuity/matrix-r2-parity-20261119/PARITY_CANDIDATE_RECORD.md`.

---

## 4. Interactive map

| Surface | State | Evidence |
|---|---|---|
| Standalone desktop map | Exists | `src/app/(dashboard)/matrix-map/page.tsx` -> `MatrixMapLoader.tsx` -> `MatrixMap.tsx` |
| Embedded map in Matrix Options | Exists (Interactive Map tab, server-fetched initial data) | `src/app/(dashboard)/matrix-options/page.tsx` |
| Filters | substance_ids, mediums, qa, date_from / date_to, classification, plus a view-only surveyed_only toggle | `src/stores/matrix-map/filterStore.ts`, `MatrixMapRightPanel.tsx` |
| Selection statistics | Exists | `MatrixMapStatsShell.tsx` -> `MatrixMapSelectionStats.tsx` |
| Measurement workbench | Exists (right panel) | `MatrixDashboard.tsx`, `MatrixMapRightPanel.tsx` |
| Overlays | Base: streets, satellite, topo, terrain. Overlay: parks, conservancy, watersheds, wetlands, ecoregions, bec | `MatrixMap.tsx` `OVERLAY_LAYERS` |
| Option C preview | Exists, admin-gated to roles `admin` and `matrix_admin`, fail-closed on role-query error | `src/app/(dashboard)/admin/matrix-map/site-aggregates/page.tsx` |

### 4.1 Admin preview versus member aggregate layer

These are two different projections and must not be conflated in documentation:

- **Admin preview** exposes raw DRA ids and titles and exact per-tier counts, plus the candidate
  lifecycle controls, through audited SECURITY DEFINER RPCs. It never touches `dras.public` or
  `samples.public`. Its wider admin-shaped projection must never be served to members.
- **Member path** calls `fetch_published_site_aggregates`, which returns opaque ids, neutral
  labels, BUCKETED sample counts (`1`, `2-9`, `10-99`, `100+`), and coordinates rounded to three
  decimals. This bucketing and rounding is the aggregate-oracle mitigation and must be preserved.

### 4.2 Known limitations

- **The member aggregate layer is empty until publication occurs.** See section 1.3. Nothing is
  broken; there are zero publication rows by design.
- **The mobile Matrix Options map still uses a fallback banner, not a map.** Below a 768px
  breakpoint, `MatrixMapMobileFallback.tsx` renders in place of the map with the text
  "Interactive Map needs a wider viewport" / "Use a desktop or tablet (768px or wider) for the full
  interactive map", noting that the other Matrix Options tabs remain fully usable. The component
  documents itself as a temporary shim (PR-MAP-17a), explicitly not the planned mobile experience.
- **The planned read-only mobile summary remains unfinished.** It is specified in
  `docs/design/matrix-map/PLAN_V3_4_2.md` ("Mobile: read-only summary view below 768px viewport")
  and deferred in code to "PR-MAP-17b". A repository-wide search found NO implementation file: it
  does not exist even partially.

---

## 5. Wiki-KB / Graphify

**What this section is, and is not.** It is a COORDINATION RECORD, not a status claim about the
Wiki-KB / Graphify lane. This file does not own, verify, or govern that lane; its authority is
`docs/WIKI_KB_OPERATIONS_2026_07.md`, which this docs lane does not edit. The section exists so that
a reader of the Matrix Options lane knows which adjacent claims are NOT safe to make, and it is
bounded to the four "must NOT be claimed" items below plus the merged-state quotation.

**Source and its durability limit.** The statements below come from that lane's own documentation
handoff, received and integrity-verified on 2026-08-03: SHA-256
`2c93c44fc57f7427eadebadc915c34070645e404884bd56ab9313f00274310c4`, at
`.tmp/mission-control/cross-lane-update-docs-20260803/WIKI_TO_MATRIX_OPTIONS/0002-wiki-response.md`.
That path is UNTRACKED scratch under the git-ignored `/.tmp/` and exists only in the primary
checkout, so the hash is verifiable only for as long as that scratch survives -- the same limitation
recorded for the Option C evidence in section 0. Nothing in this section is load-bearing for the
Matrix Options lane's own status; if the source becomes unavailable, treat this section as expired
and re-request a handoff rather than trusting it. The wording is that lane's own, not a paraphrase.

**Merged state:**

> Wiki-KB/Graphify production hardening through PRs #765 and #766 is merged. It adds exact-root
> process-identity safety, fail-red release/readback and residue evidence, bounded wrapper
> regressions, and documentation-governance coverage. These merged safeguards do not themselves
> rebuild or admit a canonical runtime, enable the nightly scheduler, start a reliability streak, or
> authorize AutoCommit.

Per that lane, relayed and NOT independently verified here: Phase 4-7 Wiki/Graphify infrastructure,
activation-readiness preflight, runtime activation fail-closed checks, Contract A registration
controls, and stale-graph rebuild controls are on `main`; and PRs #765 and #766 each passed the
complete final-tip six-gate suite and GitHub CI before merge. The verification performed here was
of the handoff document's INTEGRITY (SHA-256, encoding), which establishes that the wording is
theirs -- not that the claims are true.

**Unmerged and owner-gated:**

> Wiki/Graphify hardening through PRs #765 and #766 is merged, while runtime admission and
> deterministic-nightly enablement remain a separate unmerged and owner-gated lane.

> The intended first scheduled mode is deterministic-only (`-SkipLabeling -SkipSemantic`). Semantic
> labeling/extraction and AutoCommit are separate later decisions.

The seven-path runtime-admission and deterministic-nightly candidate is uncommitted and under
independent correction/review; it is NOT documentation-authoritative production state.

**Claims that must NOT be made** (last sealed operational state per that lane):

- The Wiki nightly schedule is NOT active. It was last sealed as registered but disabled and never
  run; enablement remains an owner gate after merge-pinned runtime admission and attended proof.
- The Phase-7 reliability streak is NOT underway. The counted natural-night streak remains zero.
- The canonical runtime is NOT live or admitted. One merge-pinned runtime rebuild and admission
  remain pending.
- AutoCommit is NOT enabled or approved; it remains separately owner-gated.

As of 2026-08-03 the Wiki runtime-admission branch was UNMERGED, so this section is bound to
`9e501267`: the claims above describe state merged as of that SHA, or are explicitly labelled as
the unmerged candidate. Re-check this section after that branch merges.

---

## 6. Superseded status snapshots

The following dated files remain valid as historical claim lists but are NOT current status. Where
they conflict with this file, this file is current.

- `docs/MATRIX_OPTIONS_FINALIZATION_STATUS_2026_07_10.md` -- calls inhalation a "fail-closed
  scaffold" and the cumulative A3b input UI a gated deliverable. Both are superseded by sections
  3.1 and 3.2.
- `docs/MATRIX_OPTIONS_COMPLETION_STATUS_2026_07_11.md` -- states "Inhalation: still scaffold-only"
  and lists "A3b cumulative UI" as remaining owner-gated work. Superseded by sections 3.1 and 3.2.
- `docs/MATRIX_OPTIONS_LIVE_STATUS_2026_07_13.md` -- marks inhalation PARKED and the cumulative UI
  OWNER-GATED / blocked. Superseded by sections 3.1 and 3.2.
- `docs/MATRIX_MAP_STATUS_2026_07_11.md` -- predates the Option C D2 apply entirely.

**EXACTLY THREE** priority-queue documents rank inhalation in a "Tier 7 -- deprioritized / parked"
bucket, verified 2026-08-03 by grepping for the HEADING `### Tier 7 -- inhalation`. (A bare
`Tier 7` grep also matches `docs/MATRIX_OPTIONS_LIVE_STATUS_2026_07_13.md`, which CITES the Top-50
bucket rather than hosting it, and which is handled separately above with its own banner.) The
three:
`docs/MATRIX_OPTIONS_TOP50_PRIORITY_TASKS_2026_07_13.md`,
`docs/SSTAC_TOP50_PRIORITY_TASKS_2026_07_14.md`, and
`docs/SSTAC_TOP50_RECONCILED_2026_07_15.md`. That RANKING is historical: the work it deferred has
since shipped. Those three were left unedited because they are dated priority snapshots rather than
implementation-status authorities; treat their inhalation rows as closed.

The LATER TOP50 documents do NOT carry that ranking and need no correction:

- `docs/SSTAC_TOP50_RECONCILED_2026_07_20.md` contains no "Tier 7" bucket and already records the
  opposite -- "07-17 doc '#31 inhalation calculator BUILD IN PROGRESS' -- shipped in `dc26f858`
  (#673)". Merge `d721ce26` and commit `dc26f858` are both ancestors of the base `9e501267`.
- `docs/TOP50_CONTINUATION_STATUS_2026-07-21.md` and
  `docs/TOP50_CONTINUATION_STATUS_2026-07-22.md` do not mention inhalation at all.

---

## 7. Remaining work

Grouped as requested. Items marked OWNER-GATED are decisions, not tasks this lane may take.

### 7.1 Database

1. Reconcile the repository-versus-database drift in section 1.4 before any publication
   (OWNER-GATED). Publication is excluded from v1.
2. Supabase security and performance advisors were unavailable during the D2 acceptance and were
   NOT substituted; no advisor result is claimed. Advisor collection remains an explicit
   pre-publication follow-up once a project-scoped advisor surface is configured.
3. One attended, unpublished application canary may be considered through a separate exact owner
   gate. Candidate creation, lifecycle Refresh Candidate, publish, and unpublish remain distinct
   actions and must not be combined or pre-authorized.
4. R20/R20-C1 is frozen and is not a production prerequisite or a future live gate (section 1.5).
5. S8 release control (section 1.6, dated 2026-12-09; migration applied 2026-12-11; first held load
   2026-12-13): any S8 load,
   registering a member release, and any publication are separate OWNER-GATED steps. The first load
   (candidate C1, one record, Total PCB routed to `total_pcbs` by owner convention) was loaded, held, on
   2026-12-13 (visible to the tested admin account; matrix_admin passes the same gate by design but was
   not separately tested; the tested member account did not see it). 373 of 374 positions remain pending; each further load
   needs Aquatic permission for its exact records and its own exact owner approval.

### 7.2 Catalog

Numerals for all four items are in section 2 and, canonically, in manifest
`facts.matrix_options_catalog`. They are deliberately NOT restated here.

1. A substantial minority of parameter records remain `needs_review`, and a small number are
   `superseded`.
2. A third of sources still need a currentness review, and one is superseded.
3. Every equation record is still `needs_review` -- see 7.4.
4. Default coverage is thin at the substance/pathway/`input_key` slot level (section 2.1).
5. Cohort 0 now narrows the release question to baseline-v1 reachable inputs without selecting or
   promoting values. Its exact counts and Cohort 1 decision inputs are in
   `docs/design/matrix-options/COHORT0_BASELINE_V1_REACHABILITY_CENSUS_2026_08_04.md`.

### 7.3 Map

1. Mobile read-only summary (PR-MAP-17b) is unimplemented; the fallback banner is the accepted v1
   limitation below 768px, not a summary view.
2. PR-MAP-6, PR-MAP-7, and the mobile summary are deferred from v1 by the 2026-08-04 owner decision.
   They remain retained post-v1 roadmap work in the amended
   `docs/design/matrix-map/PLAN_V3_4_2.md`.
3. Member aggregate publication has not occurred, is excluded from v1, and is blocked pending
   migration reconciliation plus a separate owner-gated publication sequence.

### 7.4 Calculator

1. Methodology validation is incomplete. All 5 equation records remaining `needs_review` is ONE
   CONCRETE INDICATOR of that, not the whole of it and not by itself the cause of the screening-only
   contract. The contract stated in the UI is broader and stands independently: outputs remain
   screening-only until the FULL methodology package and validation gates are complete
   (section 3.3). Clearing the 5 equation records would therefore not, on its own, lift it.
2. Default-value coverage is thin at the substance/pathway/`input_key` SLOT level (sections 2.1 and
   7.2 item 4). Never state this coverage against the substance count -- records and substances are
   different units.
3. Methodology completeness, not implementation completeness, is the remaining gap across the
   pathways. Implementation being present must not be documented as methodology being settled.
4. The cumulative tool's deliberate standalone status (Decision D0, section 3.2) should be
   revisited only if the owner wants it inside the shared provenance-dispatch machinery; it is not
   currently a defect.

### 7.5 Documentation

1. The Wiki-KB / Graphify documentation handoff has been RECEIVED, integrity-verified, and
   INCORPORATED into section 5 using that lane's own supplied wording. It is not outstanding. What
   remains is on the Wiki lane's side, not this one: it retains exclusive ownership of its seven
   uncommitted paths, including `docs/WIKI_KB_OPERATIONS_2026_07.md`, and its unmerged
   runtime-admission and deterministic-nightly candidate remains separately owner-gated. A
   post-activation documentation update to that runbook is expected later but is not authorized or
   planned in its current branch.
2. Many Matrix Options documents on disk are unregistered in `docs/_meta/docs-manifest.json`. Only
   a small subset is registered. Bulk registration was NOT attempted here.
3. THREE dated TOP50 priority documents still carry the historical "inhalation parked" Tier 7
   ranking (named and verified in section 6). The later TOP50 documents do not and need no
   correction.
4. Catalog D2 and D3 and calculator T33 and T34 are now re-verified and CLOSED as the original owner
   decisions. Their narrower future follow-ups remain separate and do not reopen them (section 8.1).
5. The repository has NO registered current session-to-session continuity anchor. The prior
   `continuity.current_handoff` entry was reclassified to historical REFERENCE in this pass and no
   successor was registered. Tracked in manifest
   `known_issues.no_registered_current_continuity_anchor`. Separately, the 2026-07-30 root handoff
   FILE still asserts that the Option C SQL is unapplied, that D2 is blocked, and that an
   authenticated retest is outstanding -- all resolved by the 2026-08-01 apply. Correcting that file
   was outside this candidate's reviewed scope.
6. **No docs gate covers the Matrix Options source paths.** `src/app/(dashboard)/matrix-options/**`
   (the lane's entry route), `src/lib/matrix-options/**`, `src/components/matrix-options/**`, and
   `matrix_research/reference_catalog/**` appear in no bundle's triggers, so a calculator or catalog
   change activates no documentation gate. Separately,
   `docs-gate.mjs` only checks that required documents EXIST -- it performs no freshness or content
   check, so registration prevents deletion but not staleness. Tracked in manifest
   `known_issues.matrix_options_paths_have_no_docs_gate` with a proposed fix. Widening gate triggers
   changes what future PRs must satisfy, so it is an owner decision, not a documentation change.

### 7.6 Next L2 backend continuation

The PR #791 frontend enablement event is historical, and its Methodology restoration is superseded
by the current seven-view registry. The durable Phase 2 / L2 backend-data goal remains ACTIVE. A
future L2 session resuming this workstream must:

1. **Reauthenticate live state:** Read `docs/sediment-standards-phase2/PROJECT_PLAN_PHASE_2.md` and
   this status file to verify the current standing of Phase 2 Task 3 Streams A and B.
2. **Identify the first authorized incomplete backend/data unit:** Inspect Tasks 3.1-3.9 in the Phase 2
   project plan to select the next authorized incomplete unit (e.g., Task 3.1 report identification,
   Task 3.3 database structure review, or Task 3.7 input-parameter scope definition). Do not invent
   which subtask is first if current live evidence does not establish it.
3. **Continue backend/data compilation:** Execute the database schema, data compilation, or input-parameter
   work from that defined starting point.
4. **Preserve current frontend deliverables:** Avoid reopening or rewriting still-current PR #791
   frontend components or selectors unless an explicit, reproducible regression is verified. Do
   not use its historical Methodology-restoration record to reintroduce the removed view.

---

## 8. Decision register and remaining owner gates

### 8.1 Carried forward from superseded documents -- catalog and calculator lane

This file supersedes the dated snapshots in section 6, which means their open items would otherwise
fall off the queue entirely. They are carried forward here so they stay visible.

**Verification status is per-item and is stated explicitly.** Carrying an item forward is not an
assertion that it is still open: CLOSED rows stay visible so later readers do not reopen stale
snapshot claims.

#### Catalog owner-decision register (CATALOG D-series -- unrelated to the Option C "D2" apply)

Two consecutive reviews of this pass each found one already-CLOSED item being carried forward as
open, because the status was being restated in prose from four dated snapshots. This register
replaces that prose. **Check the named current evidence, do not re-read the snapshots.** The
verification date and basis are stated per row.

| Item | Status | Evidence | Verified |
|---|---|---|---|
| D1 -- dioxin TEQ promote | **CLOSED** | Applied + merged PR #627, merge `e4253693`, ancestor of base. Source records it "DONE". | 2026-08-03 |
| D2 -- BaP anchor | **CLOSED** | `docs/STAGE1_DECISION_LOG_2026_07_15.md` records the owner ruling to keep EPA 2.0 with embedded lifetime ADAF; no value write was needed. HC 1.289 future eligibility under a separately reviewed ADAF contract does not reopen D2. | 2026-08-04 |
| D3 -- PCB Option A | **CLOSED** | The same decision log records Option A plus relabel. Later default and dual-screen/TEQ work shipped. Cosmetic Total-PCBs re-key/catalog-row migration remains separately deferred behind QP and exact-write gates; it does not reopen D3. | 2026-08-04 |
| D4 -- BC PAH scheme remap | **CLOSED** | `docs/MATRIX_OPTIONS_COMPLETION_STATUS_2026_07_11.md` records "RESOLVED 2026-07-11d (verified in code) ... No longer an open owner decision. D1-D3 remain open." Shipped PR #541, merge `96f22648`, ancestor of base. | 2026-08-03 |
| IRIS / copper / Protocol 28 arbitration | OPEN (as recorded 2026-07-13) | Same source sentence as D2/D3: "Remaining: D2/D3/IRIS/copper/P28 arbitration." | NOT re-verified |
| PRs #628, #629, #630 | **CLOSED** | All merged in base history (`16e9dd3e`, `995c5ded`, `a463020e`). Also mislabelled as catalog PRs in the source: #628 is security hardening, #629 a DRA coord-extraction harness draft, #630 DL-PCB card copy. | 2026-08-03 |

CLOSED rows are listed deliberately: they are recorded here so the superseded snapshots' stale
"open" rows are not carried forward as live work by a future reader.

#### Calculator task closures

- **T33 unit-basis settle -- CLOSED in implementation.** The calculator contract consumes IUR per
  mg/m3; catalog per-ug/m3 values are multiplied by 1000 exactly once at data wiring, with
  unit-basis tests. Future catalog additions must preserve that contract.
- **T34 inhalation model decision -- CLOSED as the original architecture decision.** The owner
  selected user-supplied VF/PEF. The shipped calculator never seeds or hardcodes either transport
  factor and fails closed until one is supplied. A future intake-based model is separate scope.

### 8.2 Remaining owner action -- database, catalog, and historical documentation

Grouping label only. Some items were newly surfaced here; others were already recorded elsewhere and
are re-confirmed. Provenance is stated per item.

1. **Repository-versus-database drift for Option C.** The lifecycle schema is live but absent from
   `supabase/migrations/`. Decide how to record deployed state without violating the append-only
   migration contract. This reconciliation is required before publication, which is excluded from
   v1.
2. **The `matrix_map.samples.public` disposition.** Still OPEN. Publication semantics is NOT open in
   the same sense: shape (b) is implemented and deployed, though not yet exercised (section 1.2a).
   The dated packet `docs/MATRIX_MAP_OPTION_C_OWNER_DECISION_PACKET_2026-07-20.md` describes both as
   open, which was correct for its date.
3. **Cohort 1 workflow and substances.** Select one baseline workflow and 3-5 owner/QP-chosen
   substances, then bind receptor, endpoints, primary source/version, units, worked example,
   acceptance tolerance, alternate treatment, and fail-closed behavior. The Cohort 0 census makes
   no regulatory selection.
4. **Whether the historical TOP50 "inhalation parked" Tier 7 ranking should be formally retired**
   in the THREE dated files that actually carry it (named and verified in section 6), or left as a
   historical record. The later TOP50 documents do not carry it and are not affected.
5. **S8 release control (dated 2026-12-09; migration applied 2026-12-11; Total PCB routing
   2026-12-12; first held load 2026-12-13).** Any S8 load,
   registering a member release, and publication are separate owner gates. The Total PCB mapping
   for held S8 records was settled 2026-12-12 as an owner routing convention to `total_pcbs`:
   routing only, never a synonym designation, and each occurrence is bound separately. The first
   held load (one canary record) was made 2026-12-13; the full-dataset mission (374 positions) is
   active and NOT complete; see sections 1.6 and 7.1 item 5.

---

## 9. Authorities for this lane

- `docs/design/matrix-map/PLAN_V3_4_2.md` -- owner-amended v1 scope authority; retained roadmap
  details remain locked except where the 2026-08-04 amendment explicitly defers them.
- `docs/design/matrix-options/COHORT0_BASELINE_V1_REACHABILITY_CENSUS_2026_08_04.md` -- frozen
  source-derived release-reachability census; no regulatory-value selection or promotion.
- `docs/design/matrix-map/OPTION_C_SITE_AGGREGATE_DESIGN_2026-07-20.md` -- Option C architecture
  authority, including the aggregate-oracle hazard. Architecture only; not an implementation-status
  page.
- `docs/MATRIX_MAP_OPTION_C_OWNER_DECISION_PACKET_2026-07-20.md` -- dated owner decision packet.
  Of its two sub-decisions, only the `matrix_map.samples.public` disposition is still open
  (section 1.2a).
- `docs/design/matrix-map/OPTION_C_PREAPPLY_RUNBOOK_2026_07_26.md` -- owner-run pre-apply
  procedure. It carries a 2026-08-03 status-update banner recording that the apply it governs
  completed on 2026-08-01; the procedure below that banner is the preserved historical record and
  its "unapplied" / "BLOCKED" / "NOT AUTHORIZED" statements describe the pre-resolution state.
  The procedure still authorizes no lifecycle write.
- This file -- current implementation and deployment status for the lane.
