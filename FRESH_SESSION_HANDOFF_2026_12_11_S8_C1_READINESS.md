# Fresh-session handoff -- S8 migration applied; C1 load readiness (2026-12-11)

**Lane:** Matrix Map S8 admin-only staging (L2). Other active lane anchors are unchanged, for example
`FRESH_SESSION_HANDOFF_2026_11_20_MATRIX_R2_GUIDED.md` for Guided R2.
**Authority for lane status:** `docs/MATRIX_OPTIONS_STATUS.md` section 1.6 (this file only routes).
**Gate discipline:** `docs/GATE_MODE_SOP.md`. Supabase writes: CLAUDE.md Supabase Protocol rule 2.

## State (verified 2026-12-11)
- PR #837 merged as `11d37bfb` and deployed; production `/api/health` reports `11d37bfb`.
- Migration `20261208120000_matrix_map_s8_release_control.sql` is APPLIED to production and recorded
  in the provider ledger under the repository version and name. Applier postflight and an
  independent read-only postflight were GREEN; database counts were unchanged; zero
  release-controlled DRAs and zero release registrations exist; member hidden-summary suppression
  is live.
- Signed-in admin smoke: owner-classified FUNCTIONAL_GREEN (one harness assertion invalid; auth
  session created and revoked; no application write).
- No S8 row, catalog entry, grant, registration, publication or hold change exists.

## Load readiness: candidate C1 (NOT loadable, NO load authorized)
- C1 is the smallest exact held candidate: one Total PCB point from the Aquatic S8 evidence. The
  Aquatic C1 evidence response (`AQ-S8-C1-EVIDENCE-20261211`) confirms the record bindings, gives the
  overlap, fidelity, staging-policy and staging-disposition references, and amends the DRA title and
  citation to document level, but keeps load permission FALSE.
- BLOCKER: the Total PCB catalog mapping is NOT_ESTABLISHED. Two live keys (`total_pcb`,
  `total_pcbs`) are both label-compatible and no tracked code or document defines Total PCB or routes
  it to one key (status section 1.6 records the search). This needs a catalog / owner decision
  (designate the key, or document them as synonyms with an intended key); it must not be inferred
  from labels, counts, pluralization or units, and no catalog mutation is authorized.
- The loader (`scripts/matrix-map/s8/s8_load_plan.py`) now refuses any unresolved `AQUATIC_PENDING`
  placeholder (value or key, any depth, case-insensitive) or a `draft_status` starting with DRAFT,
  in both the interchange and the manifest (branch `feat/s8-c1-loader-pending-refusal-20261211`).
- The draft interchange, manifest, overlap list and receipts are git-ignored run artifacts of the
  S8 lane worktree (`s8-admin-staging-20261208`, `.tmp/s8-staging-run/`); they are not in the
  repository by design (held evidence and private comparison data).

## Next steps (each separately owner-gated)
1. Catalog decision for Total PCB (owner / catalog authority). Then Aquatic re-evaluates load
   permission for C1.
2. With both resolved: rebuild with the builder's final mode (`build_s8_candidate_c1.py --final`,
   a git-ignored run artifact in `.tmp/s8-staging-run/` of the S8 lane worktree), run the loader dry-run read-only,
   and prepare the exact write packet (held DRA + one sample/event/measurement, plan hash,
   permanent document-level DRA identity, rollback consequence) for review and owner approval.
3. Any later cohort from the same source document must be a superset loaded into the same DRA.

## Do not
- Write to Supabase, mutate the catalog, load data, register a release, publish, release a hold,
  or use MCP `apply_migration` without the exact owner approval for that operation.
- Treat this file as status authority; update `docs/MATRIX_OPTIONS_STATUS.md` instead.
