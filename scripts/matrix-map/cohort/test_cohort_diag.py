"""Standard-library unittest suite for cohort_diag.py (synthetic fixtures only; no Docker, database or network).

Run from the repository root, with bytecode writes disabled:
    python -B -I -m unittest discover -s scripts/matrix-map/cohort -t scripts/matrix-map/cohort -p "test_cohort_diag.py"

Section 15 acceptance cases -> tests (case numbers follow the plan's table order):
  1 valid S8 and retained PRE ............ ValidPre
  2 three missing S8 refs ................. MissingRefs
  3 six token classes ..................... TokenClasses
  4 medium cases .......................... Medium
  5 location cases ........................ Locations
  6 event cases ........................... Events
  7 freshness ............................. Freshness
  8 reuse / recheck ....................... Reuse
  9 1 of 374, partial and unknown receipts StatusReceipts
 10 digest mismatch and parse refusals .... InputRefusals
 11 byte-identical repeat ................. Determinism
 12 side effects .......................... SideEffects (and OutputSafety)
 13 structural oracle agreement ........... OracleAgreement
"""
from __future__ import annotations

import ast
import builtins
import contextlib
import copy
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import cohort_diag as D  # noqa: E402
import synthetic_fixtures as X  # noqa: E402

# A whole JSON string equal to any of these would be an authority or pass statement (none may appear).
AUTHORITY_TOKENS = re.compile(r'"(GREEN|PASS|PASSED|GRANTED|APPROVED|ACCEPTED_BY_OWNER|ELIGIBLE|COMPLETE|LOAD_AUTHORIZED)"')


def digest(path: str) -> str:
    with open(path, "rb") as fh:
        return X.sha(fh.read())


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix=f"cohortdiag-{X.MARK}-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0

    def put(self, data: bytes, name: str = "") -> str:
        self.n += 1
        p = os.path.join(self.tmp, f"{self.n:03d}-{name or 'input'}.json")
        with open(p, "xb") as fh:
            fh.write(data)
        return p

    def main(self, argv: list) -> tuple:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = D.main(argv)
        for text in (out.getvalue(), err.getvalue()):
            self.assertNotIn(X.MARK, text, "a private marker reached the output")
            for ident in X.PRIVATE_IDS:
                self.assertNotIn(ident, text, "a private identifier reached the output")
            self.assertNotIn(self.tmp, text, "a private path reached the output")
            text.encode("ascii")
        return rc, out.getvalue(), err.getvalue()

    def check(self, dialect: str, files: dict, *extra: str, as_of: str = X.AS_OF) -> dict:
        argv = ["check", "--dialect", dialect]
        for role, data in files.items():
            argv += [f"--{role.replace('_', '-')}", data if isinstance(data, str) else self.put(data, role)]
        rc, out, _err = self.main(argv + ["--as-of", as_of, *extra])
        self.assertEqual(rc, 0)
        report = json.loads(out)
        self.assert_no_authority(out)
        return report

    def status(self, index: bytes, *extra: str, as_of: str = X.AS_OF) -> dict:
        rc, out, _err = self.main(["status", "--evidence-index", self.put(index, "index"), "--as-of", as_of, *extra])
        self.assertEqual(rc, 0)
        self.assert_no_authority(out)
        return json.loads(out)

    def assert_no_authority(self, out: str) -> None:
        self.assertIsNone(AUTHORITY_TOKENS.search(out))
        r = json.loads(out)
        self.assertIn(r["result"], (D.EXCEPTIONS_LISTED, D.NO_EXC_DECISIONS_PENDING, D.NO_EXC_PERMISSION_NOT_EVALUATED))
        self.assertEqual(r["diagnostic_only"], D.DIAGNOSTIC_ONLY)
        self.assertEqual(r["statistical_eligibility"], "NOT_ASSESSED")

    @staticmethod
    def f(report: dict, state: "str | None" = None) -> dict:
        return {(x["check_id"], x["locator"]): x["count"] for x in report["findings"]
                if state is None or x["state"] == state}

    @staticmethod
    def stage(report: dict, name: str) -> dict:
        return {o["stage"]: o for o in report["oracle"]}[name]

    @staticmethod
    def no_disagreement(report: dict) -> bool:
        return all(o["state"] != "DISAGREES" for o in report.get("oracle", []))

    def s8_files(self, e: "dict | None" = None, **man_over) -> dict:
        i, m = X.s8_pair(e, **man_over)
        return {"interchange": i, "manifest": m}


# ---------------------------------------------------------------------------------------------------------------------
class ValidPre(Base):
    """Case 1: structurally valid S8 and retained PRE; later permission or plan pin awaiting/UNEVALUABLE."""

    def test_s8_pre_awaiting_permission(self):
        r = self.check("s8", self.s8_files())
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual(r["result"], D.NO_EXC_PERMISSION_NOT_EVALUATED)
        self.assertEqual(r["permission"]["state"], "AWAITING_PERMISSION")
        self.assertEqual(r["permission"]["pre_state"], "VALID_PRE_AWAITING_PERMISSION")
        self.assertTrue(all(o["state"] == "AGREES" for o in r["oracle"]), r["oracle"])
        # No affirmative S8 medium evidence: POINTs are deferred pending evidence, never supported measurements.
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)
        self.assertEqual(r["counts"]["deferred_by_reason"], {"MEDIUM_NOT_ESTABLISHED": 2})

    def test_s8_referenced_permission_is_decisions_pending_not_a_grant(self):
        e = X.s8_interchange()
        e["approvals"].update(load_permission=True, load_permission_ref=X.txt("PERM"))
        r = self.check("s8", self.s8_files(e))
        self.assertEqual(r["result"], D.NO_EXC_DECISIONS_PENDING)
        self.assertEqual(r["permission"]["state"], "REFERENCED")

    def test_retained_pre_without_and_with_permission(self):
        p = X.Retained().pack()
        r = self.check("retained", p)
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual(r["result"], D.NO_EXC_PERMISSION_NOT_EVALUATED)
        self.assertEqual(r["permission"]["pre_state"], "VALID_PRE_AWAITING_PERMISSION")
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 1)  # printed sediment medium
        R = X.Retained()
        p = R.pack()
        r = self.check("retained", {**p, "permission": R.permission(p)})
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual(r["permission"]["state"], "UNEVALUABLE")
        self.assertIn(("PERMISSION.CANDIDATE_PLAN_PIN", "permission.candidate.candidate_plan_sha256"),
                      self.f(r, "UNEVALUABLE"))

    def test_raw_and_canonical_identity_are_separate(self):
        i, m = X.s8_pair()
        r = self.check("s8", {"interchange": i, "manifest": m})
        man = {x["role"]: x for x in r["inputs"]}["manifest"]
        self.assertEqual(man["byte_sha256"], X.sha(m))
        self.assertEqual(man["canonical_sha256"], hashlib.sha256(m.rstrip(b"\n")).hexdigest())
        self.assertIsNone({x["role"]: x for x in r["inputs"]}["interchange"]["canonical_sha256"])


class MissingRefs(Base):
    """Case 2: three actionable gaps in one report; independent checks report; dependent checks UNEVALUABLE."""

    def test_three_gaps_together(self):
        e = X.s8_interchange()
        for r_ in e["records"][:2]:
            del r_["adjudication_ref"]
        raw = X.dump(e)
        m = X.s8_manifest(raw, e)
        del m["staging_disposition"]["ref"]
        del m["overlap_disposition_ref"]
        r = self.check("s8", {"interchange": raw, "manifest": X.dump(m)})
        issues = self.f(r, "ISSUE")
        self.assertEqual(issues[("SCOPE.RELEASE_REF", "manifest.staging_disposition.ref")], 1)
        self.assertEqual(issues[("PROVENANCE.ADJUDICATION_REF", "interchange.records[*].adjudication_ref")], 2)
        self.assertEqual(issues[("OVERLAP.DISPOSITION_REF", "manifest.overlap_disposition_ref")], 1)
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)
        ok = self.f(r, "OK")
        self.assertEqual(ok[("LOCATION.EXPLICIT_UNLOCATED", "interchange.stations[*].location")], 2)
        self.assertIn(("CAPACITY.COHORT_STATIONS", "interchange.stations"), ok)
        self.assertIn(("CROSS.BINDINGS_AND_COVERAGE_REFS", "manifest.occurrence_bindings"), self.f(r, "UNEVALUABLE"))
        self.assertEqual(self.stage(r, "cross_bindings")["state"], "NOT_APPLICABLE")
        # The two faulty records, plus the coverage-only record: no positive outcome without a valid pair.
        self.assertEqual(r["destinations"]["classes"]["UNEVALUABLE"], 3)
        self.assertEqual(r["destinations"]["classes"]["PERMISSIBLE_COVERAGE_ONLY"], 0)
        self.assertTrue(self.no_disagreement(r))


class TokenClasses(Base):
    """Case 3: six distinct token counts; a role without a dialect destination is counted and deferred, not coerced."""

    def test_s8_dialect(self):
        e = X.s8_interchange()
        e["records"] += [
            X.s8_record("U1", "EV-1", "UNINTERPRETED", None, "AN-C", 5, col=3, text="--"),
            X.s8_record("U2", "EV-1", "UNINTERPRETED", None, "AN-D", 6, col=4, text="<0,5*"),
            X.s8_record("U3", "EV-2", "UNINTERPRETED", None, "AN-E", 7, col=5, text="12", unit=None)]
        del e["records"][3]  # keep one POINT
        r = self.check("s8", self.s8_files(e))
        want = {"POINT": 1, "PRINTED_BOUND": 1, "NOT_ANALYZED": 1, "UNINTERPRETED_DASH": 1, "UNPARSED_LESS_THAN": 1,
                "NO_UNIT_TOKEN": 1, "UNRECOGNIZED_ROLE": 0}
        self.assertEqual(r["tokens"], want)
        self.assertEqual(r["counts"]["deferred_by_reason"]["ROLE_NOT_IN_DIALECT"], 3)
        self.assertEqual(self.f(r, "ISSUE")[("FIELDS.ROLE_NOT_IN_DIALECT", "interchange.records[*].role")], 3)

    def test_retained_dialect(self):
        R = X.Retained()
        R.inter["records"] += [
            X.r_record("o4", "ev2", "UNINTERPRETED", "<0,5*", None, "AN-D", 4, col=4),
            X.r_record("o5", "ev2", "UNINTERPRETED", "12", None, "AN-E", 5, col=5, unit=None),
            X.r_record("o6", "ev2", "NOT_ANALYZED", "NA", None, "AN-F", 6, col=6)]
        r = self.check("retained", R.pack())
        self.assertEqual(sorted(k for k, v in r["tokens"].items() if v == 1),
                         sorted(["POINT", "PRINTED_BOUND", "NOT_ANALYZED", "UNINTERPRETED_DASH", "UNPARSED_LESS_THAN",
                                 "NO_UNIT_TOKEN"]))
        self.assertEqual(r["counts"]["deferred_by_reason"]["ROLE_NOT_IN_DIALECT"], 1)

    def test_author_total_is_an_ordinary_point(self):
        R = X.Retained()
        R.inter["records"][0]["printed_analyte"] = X.txt("Total of invented analytes")
        r = self.check("retained", R.pack())
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 1)
        self.assertEqual(r["tokens"]["POINT"], 1)


class Medium(Base):
    """Case 4: null medium, conflicting medium and printed non-sediment."""

    def test_null_medium_point_deferred_bound_coverage_only(self):
        R = X.Retained()
        R.inter["events"][0]["medium_printed"] = None
        r = self.check("retained", R.pack())
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual(r["counts"]["deferred_by_reason"], {"MEDIUM_NOT_ESTABLISHED": 1})
        self.assertEqual(r["destinations"]["classes"]["PERMISSIBLE_COVERAGE_ONLY"], 2)
        self.assertEqual(r["destinations"]["medium"]["coverage_only_medium_not_affirmative"], 1)

    def test_conflicting_medium_deferred_and_counted(self):
        p = X.Retained().pack()
        target = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        note = X.attributed_note("medium claim")
        idx = X.evidence_index(target, X.OP_R, [X.index_entry("medium", self.put(note), note, target=target,
                                                               scope=X.OP_R, dialect="invented-medium/v1",
                                                               medium="porewater")])
        r = self.check("retained", {**p, "evidence_index": idx})
        self.assertEqual(r["counts"]["deferred_by_reason"], {"MEDIUM_CONFLICT": 1})
        self.assertEqual(self.f(r, "UNKNOWN")[("MEDIUM.CONFLICT", "interchange.events[*].medium")], 1)
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)

    def test_printed_non_sediment_is_a_verified_refusal(self):
        R = X.Retained()
        R.inter["events"][0]["medium_printed"] = "porewater"
        r = self.check("retained", R.pack())
        self.assertIn(("MEDIUM.PRINTED_NOT_SEDIMENT", "interchange.events[*].medium_printed"), self.f(r, "ISSUE"))
        self.assertEqual(r["destinations"]["classes"]["VERIFIED_REFUSAL"], 2)
        self.assertEqual(self.stage(r, "interchange_structure")["state"], "AGREES")


class Locations(Base):
    """Case 5: missing evidence, evidence-backed unlocated, authenticated approximate centroid."""

    def test_s8(self):
        i, m, c = X.s8_location_case()
        r = self.check("s8", {"interchange": i, "manifest": m, "location_correction": c})
        self.assertEqual(self.f(r, "ISSUE")[("LOCATION.UNRESOLVED", "interchange.stations[*].location")], 1)
        self.assertEqual(self.f(r, "OK")[("LOCATION.EXPLICIT_UNLOCATED", "interchange.stations[*].location")], 1)
        self.assertEqual(self.f(r, "NOT_ESTABLISHED")[("LOCATION.APPROXIMATE_CENTROID",
                                                       "interchange.stations[*].location")], 1)
        self.assertEqual(r["locations"]["station_coordinate_established"], 0)
        self.assertEqual(self.stage(r, "location_resolution")["state"], "AGREES")

    def test_s8_pinned_correction_missing_makes_stations_unevaluable(self):
        i, m, _c = X.s8_location_case()
        r = self.check("s8", {"interchange": i, "manifest": m})
        self.assertIn(("LOCATION.CORRECTION_FILE_MISSING", "input.location_correction"), self.f(r, "ISSUE"))
        self.assertEqual(r["locations"]["UNEVALUABLE"], 3)  # any station could be bound by the unread correction

    def test_retained_forms(self):
        R = X.Retained()
        R.inter["stations"].append(X.r_station("st3", "APPROVED_CENTROID_BINDING"))
        R.inter["events"].append(X.r_event("ev3", "st3"))
        R.inter["records"].append(X.r_record("o4", "ev3", "POINT", "3.0", "3.0", "AN-A", 4, col=1))
        r = self.check("retained", R.with_binding(["st3"]).pack())
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual((r["locations"]["AUTHENTICATED_COORDINATES"], r["locations"]["UNLOCATED_DISPOSITION"],
                          r["locations"]["APPROVED_CENTROID_BINDING"]), (1, 1, 1))
        self.assertEqual(r["locations"]["station_coordinate_established"], 1)
        R = X.Retained()
        R.inter["stations"][1]["location"] = {"form": "NONE"}
        r = self.check("retained", R.pack())
        self.assertIn(("LOCATION.UNRESOLVED", "interchange.stations[*].location"), self.f(r, "ISSUE"))


class Events(Base):
    """Case 6: undated, duplicate, S8 missing depth, retained all-null depth."""

    def test_undated_event_defers_its_records(self):
        e = X.s8_interchange()
        e["events"][1] = X.s8_event("EV-2", "ST-2", iso=None)
        r = self.check("s8", self.s8_files(e))
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual(self.f(r, "NOT_ESTABLISHED")[("EVENT.SOURCE_BACKED_EXACT_DATE",
                                                       "interchange.events[*].iso_date")], 1)
        self.assertEqual(r["counts"]["deferred_by_reason"]["NO_SOURCE_BACKED_EXACT_DATE"], 2)

    def test_duplicate_event_and_missing_s8_depth(self):
        e = X.s8_interchange()
        dup = copy.deepcopy(e["events"][0])
        dup["event_key"] = "EV-3"
        e["events"].append(dup)
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("EVENT.DUPLICATE_IDENTITY", "interchange.events[*]"), self.f(r, "ISSUE"))
        e = X.s8_interchange()
        e["events"][0] = X.s8_event("EV-1", "ST-1", depth=False)
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("EVENT.DEPTH_MISSING", "interchange.events[*].depth_top_printed"), self.f(r, "ISSUE"))
        self.assertTrue(self.no_disagreement(r))

    def test_retained_all_null_depth_is_supported_absence(self):
        r = self.check("retained", X.Retained().pack())
        self.assertEqual(self.f(r, "SUPPORTED_ABSENCE")[("EVENT.DEPTH_NOT_PRINTED",
                                                         "interchange.events[*].depth_top_printed")], 2)


class Freshness(Base):
    """Case 7: missing, stale, fresh, inconsistent, future and malformed evidence; threshold and limit handling."""

    def index(self, entries_spec: list) -> bytes:
        raw = X.s8_counting_interchange(3)
        target = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entries = []
        for n, (role, observed) in enumerate(entries_spec):
            note = X.attributed_note(f"{role}-{n}")  # distinct bytes: one receipt observed twice is INCONSISTENT
            entries.append(X.index_entry(role, self.put(note), note, target=target, scope=X.OP_S8,
                                         observed_at=observed, dialect="invented-note/v1"))
        return X.evidence_index(target, X.OP_S8, entries)

    def rows(self, report: dict) -> list:
        return [(e["role"], e["freshness"], e["freshness_reason"]) for e in report["evidence"]["entries"]]

    def test_states(self):
        r = self.status(self.index([]))
        self.assertEqual(r["evidence"]["freshness"]["overlap"]["state"], "NOT_ESTABLISHED")
        self.assertEqual(r["evidence"]["freshness"]["overlap"]["freshness"], "NOT_EVALUATED")
        r = self.status(self.index([("overlap", "2026-12-21T06:00:00Z"), ("capacity", "2026-12-19T00:00:00Z"),
                                    ("capacity", "2026-12-22T00:00:00Z"), ("overlap", "2026-02-30T00:00:00Z")]),
                        "--max-age-hours", "24")
        self.assertEqual(self.rows(r), [("overlap", "FRESH", None), ("capacity", "STALE", None),
                                        ("capacity", "INVALID_TIMESTAMP", "FUTURE"),
                                        ("overlap", "INVALID_TIMESTAMP", "MALFORMED")])
        for role in ("overlap", "capacity"):  # attributed only: freshness never makes a live claim
            self.assertEqual(r["evidence"]["freshness"][role]["state"], "NOT_ESTABLISHED")
            self.assertEqual(r["evidence"]["freshness"][role]["reason"], "ATTRIBUTED_ONLY_NO_LIVE_CLAIM")
        r = self.status(self.index([("overlap", "2026-12-21T06:00:00Z")]))
        self.assertEqual(self.rows(r), [("overlap", "NOT_EVALUATED", "NO_THRESHOLD")])

    def test_inconsistent_observation_of_one_receipt(self):
        raw = X.s8_counting_interchange(3)
        target = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        note = X.attributed_note("overlap")
        path = self.put(note)
        entries = [X.index_entry("overlap", path, note, target=target, scope=X.OP_S8, observed_at=t,
                                 dialect="invented-note/v1") for t in ("2026-12-21T06:00:00Z", "2026-12-20T06:00:00Z")]
        r = self.status(X.evidence_index(target, X.OP_S8, entries), "--max-age-hours", "48")
        self.assertEqual({x[1:] for x in self.rows(r)}, {("INVALID_TIMESTAMP", "INCONSISTENT")})

    def test_invalid_limits_and_as_of_are_refused(self):
        idx = self.put(self.index([]))
        for extra in (["--max-age-hours", "0"], ["--max-age-hours", "-5"], ["--max-age-hours", "abc"],
                      ["--max-age-hours", "999999"]):
            self.assertEqual(self.main(["status", "--evidence-index", idx, "--as-of", X.AS_OF, *extra])[0], 2)
        for as_of in ("2026-12-21T12:00:00", "2026-02-30T00:00:00Z", "2026-12-21 12:00:00Z"):
            self.assertEqual(self.main(["status", "--evidence-index", idx, "--as-of", as_of])[0], 2)


class Reuse(Base):
    """Case 8: same planned rows with a changed dependency needs a recheck; unchanged is only a reuse candidate."""

    def prior(self, files: dict) -> str:
        r = self.check("s8", files)
        return self.put(X.dump(r), "prior")

    def test_dependencies(self):
        e = X.s8_interchange()
        prior = self.prior(self.s8_files(e))
        r = self.check("s8", {**self.s8_files(e), "prior_report": prior})
        self.assertEqual(r["reuse"]["state"], D.REUSE_CANDIDATE_NOT_A_GRANT)
        cases = {
            "overlap": self.s8_files(e, overlap_disposition_ref=X.txt("OVL2")),
            "catalog": self.s8_files(e, catalog_mapping_ref=X.txt("CAT2")),
            "audience": self.s8_files(e, staging_disposition={
                "ref": X.txt("STAGE2"), "audience": "admin_staging", "statistics_mode": "S3",
                "member_hidden_metadata": "DENIED_MUST_SUPPRESS_BEFORE_LOAD"}),
        }
        e2 = X.s8_interchange()
        e2["records"][0]["adjudication_ref"] = X.txt("ADJ changed")
        cases["scientific_role"] = self.s8_files(e2)
        for dep, files in cases.items():
            r = self.check("s8", {**files, "prior_report": prior})
            self.assertEqual((r["reuse"]["state"], r["reuse"]["recheck_required"]), (D.RECHECK_REQUIRED, [dep]), dep)
            self.assertEqual(self.f(r, "NOT_ESTABLISHED")[("REUSE.RECHECK_REQUIRED", "prior_report")], 1)

    def test_unknown_terms_and_changed_rows(self):
        files = self.s8_files()
        prior_doc = self.check("s8", files)
        prior_doc["reuse"]["fingerprints"]["catalog"] = None
        r = self.check("s8", {**files, "prior_report": X.dump(prior_doc)})
        self.assertEqual((r["reuse"]["state"], r["reuse"]["unknown_terms"]), (D.TARGETED_DECISION_REQUIRED,
                                                                                ["catalog"]))
        e = X.s8_interchange()
        e["records"][0]["number"] = "9.9"
        e["records"][0]["printed_text"] = "9.9"
        r = self.check("s8", {**self.s8_files(e), "prior_report": self.prior(files)})
        self.assertEqual(r["reuse"]["state"], "NOT_REUSABLE")


class StatusReceipts(Base):
    """Case 9: 1 of 374 from an apply receipt; then no counting evidence; bare, partial, unknown, mismatched."""

    def setUp(self) -> None:
        super().setUp()
        self.raw = X.s8_counting_interchange(374)
        self.target = {"dialect": "s8", "interchange_sha256": X.sha(self.raw)}

    def entry(self, role: str, data: bytes, dialect: "str | None", **kw) -> dict:
        return X.index_entry(role, self.put(data), data, target=self.target, scope=X.OP_S8, dialect=dialect, **kw)

    def stages(self, r: dict) -> dict:
        return {s["stage"]: (s["state"], s["value"]) for s in r["stages"]}

    def test_one_of_374_then_unknown_denominator(self):
        apply = X.s8_apply_receipt(self.target["interchange_sha256"], inserted=1, deferred=373)
        total = self.entry("evidence_total", self.raw, "s8-held-staging-interchange/v1")
        applied = self.entry("loader_apply", apply, "s8_aquatic_load:apply")
        front = {"role": "frontend", "path": self.put(X.attributed_note("frontend"))}  # bare pointer
        owner = self.entry("owner_acceptance", X.attributed_note("owner"), "invented-acceptance/v1",
                           stage="owner_hitl_accepted", counts={"owner_hitl_accepted": 374})
        r = self.status(X.evidence_index(self.target, X.OP_S8, [total, applied, front, owner]))
        st = self.stages(r)
        self.assertEqual(st["evidence_total"], ("ESTABLISHED", 374))
        self.assertEqual(st["backend_represented"], ("ESTABLISHED", 1))
        self.assertEqual(st["backend_verified"], ("ESTABLISHED", 1))
        self.assertEqual(st["frontend_verified"], ("NOT_ESTABLISHED", None))
        self.assertEqual(st["owner_hitl_accepted"], ("NOT_ESTABLISHED", None))
        self.assertEqual(r["lane"], {"denominator": "ESTABLISHED", "backend_represented_of_total": "1/374",
                                     "lane": "INCOMPLETE"})
        reasons = [e["reason"] for e in r["evidence"]["entries"]]
        self.assertEqual(reasons[2:], ["BARE_POINTER_OR_INCOMPLETE_ENTRY", "ATTRIBUTED_UNSUPPORTED_RECEIPT"])
        r = self.status(X.evidence_index(self.target, X.OP_S8, [self.entry("loader_apply", apply,
                                                                           "s8_aquatic_load:apply")]))
        self.assertEqual(r["lane"], {"denominator": "UNKNOWN", "backend_represented_of_total": None, "lane": "UNKNOWN"})
        self.assertEqual(self.stages(r)["evidence_total"], ("NOT_ESTABLISHED", None))

    def test_partial_unknown_scope_target_disputed_and_dry_run(self):
        sha_ = self.target["interchange_sha256"]
        cases = [
            (X.s8_apply_receipt(sha_, readback=False), "s8_aquatic_load:apply", {}, "PARTIAL_RECEIPT"),
            (X.s8_apply_receipt(sha_), "invented-receipt/v9", {}, "ATTRIBUTED_UNSUPPORTED_RECEIPT"),
            (X.s8_apply_receipt(sha_, operation_key="OP-OTHER"), "s8_aquatic_load:apply", {}, "SCOPE_MISMATCH"),
            (X.s8_apply_receipt("f" * 64), "s8_aquatic_load:apply", {}, "TARGET_MISMATCH"),
            (X.s8_apply_receipt(sha_), "s8_aquatic_load:apply", {"counts": {"backend_represented": 2}},
             "CLAIM_DISPUTED_BY_RECEIPT"),
            (X.dry_run_receipt(), "s8_aquatic_load:dry-run", {}, "TARGET_NOT_IN_RECEIPT"),
        ]
        for data, dialect, kw, reason in cases:
            role = "loader_dry_run" if dialect.endswith(":dry-run") else "loader_apply"
            r = self.status(X.evidence_index(self.target, X.OP_S8, [self.entry(role, data, dialect, **kw)]))
            self.assertEqual(r["evidence"]["entries"][0]["reason"], reason)
            self.assertNotEqual(self.stages(r)["backend_represented"][0], "ESTABLISHED", reason)
        mismatched = self.entry("loader_apply", X.s8_apply_receipt(sha_), "s8_aquatic_load:apply")
        mismatched["scope"] = "OP-OTHER"
        r = self.status(X.evidence_index(self.target, X.OP_S8, [mismatched]))
        self.assertEqual((r["evidence"]["entries"][0]["reason"], r["evidence"]["entries"][0]["hash_state"]),
                         ("TARGET_OR_SCOPE_MISMATCH", "NOT_READ"))

    def test_intake_result_receipt(self):
        data = X.intake_result(self.target["interchange_sha256"])
        r = self.status(X.evidence_index(self.target, X.OP_S8, [self.entry("intake", data, "s8-intake-contract-result/v1")]))
        self.assertEqual(self.stages(r)["intake_location_gate"], ("ESTABLISHED", "RECEIPT_REPORTS_PASS"))


class InputRefusals(Base):
    """Case 10: expected digest refused before parsing; malformed, duplicate-key, unknown role or version."""

    def test_digest_mismatch_never_parses(self):
        i, _m = X.s8_pair()
        bad = b'{"schema": "s8-load-manifest/v2", "a": 1, "a": 2'  # malformed AND duplicate-key, never parsed
        seen: list = []
        real = D.strict_parse
        with mock.patch.object(D, "strict_parse", side_effect=lambda raw: (seen.append(raw), real(raw))[1]):
            r = self.check("s8", {"interchange": i, "manifest": bad}, "--expect-sha256", "manifest=" + "0" * 64)
        self.assertNotIn(bad, seen)
        man = {x["role"]: x for x in r["inputs"]}["manifest"]
        self.assertEqual((man["hash_state"], man["parse_state"]), ("MISMATCH", "NOT_PARSED"))
        self.assertIn(("INPUT.EXPECTED_SHA256_MISMATCH", "input.manifest"), self.f(r, "ISSUE"))
        self.assertEqual(self.stage(r, "interchange_structure")["state"], "AGREES")  # independent input still checked
        self.assertIn(("LOCATION.EXPLICIT_UNLOCATED", "interchange.stations[*].location"), self.f(r, "OK"))
        self.assertIn(("CROSS.BINDINGS_AND_COVERAGE_REFS", "manifest.occurrence_bindings"), self.f(r, "UNEVALUABLE"))

    def test_parse_refusals_and_unsupported_inputs(self):
        i, _m = X.s8_pair()
        for data, state in ((b"{not json", "REJECTED_MALFORMED"),
                            (b'{"schema": "s8-load-manifest/v2", "a": 1, "a": 2}', "REJECTED_DUPLICATE_KEY"),
                            (b'{"schema": "s8-load-manifest/v2", "a": NaN}', "REJECTED_NONSTANDARD_CONSTANT")):
            r = self.check("s8", {"interchange": i, "manifest": data})
            man = {x["role"]: x for x in r["inputs"]}["manifest"]
            self.assertEqual(man["parse_state"], state)
            self.assertFalse(any(k[1].startswith("manifest.") for k in self.f(r, "ISSUE")), "no object was consumed")
        r = self.check("s8", {"interchange": i, "manifest": X.dump({"schema": "s8-load-manifest/v9"})})
        self.assertEqual(self.f(r, "ISSUE")[("INPUT.UNSUPPORTED_VERSION", "input.manifest")], 1)
        r = self.check("s8", {"interchange": i, "manifest": b"[]"})
        self.assertEqual({x["role"]: x for x in r["inputs"]}["manifest"]["schema_state"], "NOT_AN_OBJECT")
        opened: list = []
        real_open = builtins.open
        with mock.patch("builtins.open", side_effect=lambda p, *a, **k: (opened.append(str(p)), real_open(p, *a, **k))[1]):
            perm_path = self.put(b"{}", "permission")
            opened.clear()
            r = self.check("s8", {"interchange": i, "manifest": _m, "permission": perm_path})
        self.assertIn(("INPUT.ROLE_NOT_IN_DIALECT", "input.permission"), self.f(r, "ISSUE"))
        self.assertNotIn(perm_path, opened)
        r = self.check("s8", {"interchange": i, "manifest": _m}, "--expect-sha256", "binding_proposal=" + "0" * 64)
        self.assertIn(("INPUT.EXPECTED_ROLE_NOT_SUPPLIED", "input.binding_proposal"), self.f(r, "ISSUE"))
        argv = ["check", "--dialect", "s8", "--interchange", self.put(i), "--as-of", X.AS_OF]
        self.assertEqual(self.main(argv + ["--expect-sha256", "nonsense=" + "0" * 64])[0], 2)
        self.assertEqual(self.main(argv + ["--dialect", "other"])[0], 2)


class Determinism(Base):
    """Case 11: byte-identical JSON and text for the same bytes and as-of; inputs identified only by role and hash."""

    def test_repeat(self):
        i, m = X.s8_pair()
        pi, pm = self.put(i), self.put(m)
        first = {}
        for fmt in ("json", "text"):
            outs = [self.main(["check", "--dialect", "s8", "--interchange", pi, "--manifest", pm, "--as-of", X.AS_OF,
                               "--format", fmt])[1] for _ in range(2)]
            self.assertEqual(outs[0], outs[1])
            first[fmt] = outs[0]
        files = [os.path.join(self.tmp, f"report-{k}.json") for k in (1, 2)]
        for f in files:
            self.assertEqual(self.main(["check", "--dialect", "s8", "--interchange", pi, "--manifest", pm,
                                        "--as-of", X.AS_OF, "--out", f])[0], 0)
        with open(files[0], "rb") as a, open(files[1], "rb") as b:
            self.assertEqual(a.read(), b.read())
        other = self.main(["check", "--dialect", "s8", "--interchange", pi, "--manifest", pm,
                           "--as-of", "2026-12-22T12:00:00Z"])[1]
        self.assertNotEqual(other, first["json"])  # the as-of is an input, never the clock


class SideEffects(Base):
    """Case 12: no network, process, shell, directory scan or clock; no executor or driver import; inputs unchanged;
    only the requested new report file is created."""

    FORBIDDEN_MODULES = ("psycopg2", "psycopg", "s8_aquatic_load", "retained_aquatic_load", "socketserver",
                         "http.client", "urllib.request", "ssl")

    def test_interception(self):
        i, m, c = X.s8_location_case()
        paths = {"interchange": self.put(i), "manifest": self.put(m), "location_correction": self.put(c)}
        before = {p: digest(p) for p in paths.values()}
        listing = sorted(os.listdir(self.tmp))
        out = os.path.join(self.tmp, "report.json")
        mods_before = set(sys.modules)
        opened: list = []
        real_open = builtins.open

        def guarded_open(p, mode="r", *a, **k):
            opened.append((os.path.normcase(os.path.realpath(str(p))), mode))
            return real_open(p, mode, *a, **k)

        def boom(*_a, **_k):
            raise AssertionError("forbidden call")

        patches = [mock.patch.object(socket, n, boom) for n in ("socket", "create_connection", "getaddrinfo")]
        patches += [mock.patch.object(subprocess, n, boom) for n in ("Popen", "run", "call", "check_output")]
        patches += [mock.patch.object(os, n, boom) for n in ("system", "popen", "listdir", "scandir", "walk",
                                                             "startfile", "execv", "spawnv")
                    if hasattr(os, n)]
        patches += [mock.patch.object(time, n, boom) for n in ("time", "time_ns", "localtime", "gmtime")]
        patches.append(mock.patch("builtins.open", guarded_open))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            rc, _o, _e = self.main(["check", "--dialect", "s8", *sum([[f"--{k.replace('_', '-')}", v]
                                                                      for k, v in paths.items()], []),
                                    "--as-of", X.AS_OF, "--out", out])
        self.assertEqual(rc, 0)
        self.assertEqual({p: digest(p) for p in paths.values()}, before)
        self.assertEqual(sorted(os.listdir(self.tmp)), sorted(listing + ["report.json"]))
        keys = {os.path.normcase(os.path.realpath(p)) for p in paths.values()}
        self.assertEqual({(p, md) for p, md in opened if md == "rb"}, {(k, "rb") for k in keys})
        self.assertEqual([md for p, md in opened if md != "rb"], ["xb"])
        for name in set(sys.modules) - mods_before:  # nothing forbidden is imported by the diagnostic
            self.assertFalse(any(name == f or name.startswith(f + ".") for f in self.FORBIDDEN_MODULES), name)
        for name in sys.modules:  # no executor or database driver is loaded anywhere in this process
            self.assertNotIn("aquatic_load", name)
            self.assertFalse(name.startswith("psycopg"), name)
        self.assertTrue(sys.dont_write_bytecode)
        for name in ("_cohort_diag_s8_planner", "_cohort_diag_intake_contract"):  # audited pure modules may load
            self.assertIn(name, sys.modules)

    def test_source_has_no_forbidden_imports_or_clock_calls(self):
        bad_imports = {"socket", "subprocess", "urllib", "http", "psycopg2", "psycopg", "time", "shutil", "glob"}
        bad_calls = {"now", "utcnow", "today", "system", "popen", "Popen", "listdir", "scandir", "walk", "glob",
                     "connect", "build_plan", "candidate_plan"}
        for name in ("cohort_diag.py", "synthetic_fixtures.py"):
            tree = ast.parse((HERE / name).read_text(encoding="ascii"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertFalse({a.name.split(".")[0] for a in node.names} & bad_imports, name)
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], bad_imports, name)
                elif isinstance(node, ast.Call):
                    fn = node.func
                    called = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
                    self.assertNotIn(called, bad_calls, name)

    def test_planner_folders_hold_no_bytecode(self):
        for d in ("s8", "retained", "s8_intake"):
            self.assertFalse((HERE.parent / d / "__pycache__").exists(), d)


class OutputSafety(Base):
    def test_out_refusals(self):
        i, m = X.s8_pair()
        pi, pm = self.put(i), self.put(m)
        base = ["check", "--dialect", "s8", "--interchange", pi, "--manifest", pm, "--as-of", X.AS_OF]
        existing = self.put(b"keep")
        self.assertEqual(self.main(base + ["--out", existing])[0], 2)
        with open(existing, "rb") as fh:
            self.assertEqual(fh.read(), b"keep")
        self.assertEqual(self.main(base + ["--out", pi])[0], 2)
        self.assertEqual(self.main(base + ["--out", os.path.join(self.tmp, "missing-dir", "r.json")])[0], 2)
        ghost = os.path.join(self.tmp, "named-but-absent.json")  # an input path that does not exist yet
        rc = self.main(["check", "--dialect", "s8", "--interchange", pi, "--manifest", pm,
                        "--location-correction", ghost, "--as-of", X.AS_OF, "--out", ghost])[0]
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(ghost))


class OracleAgreement(Base):
    """Case 13: equivalent structural predicates agree with the existing validators on single-fault inputs; semantic
    findings use their own expectations; a missing later stage is never a PRE failure."""

    def s8_mutations(self) -> list:
        def rec(i, **kw):
            def f(e, _m):
                e["records"][i].update(kw)
                for k, v in list(kw.items()):
                    if v is DEL:
                        del e["records"][i][k]
            return f

        def man(**kw):
            def f(_e, m):
                for k, v in kw.items():
                    if v is DEL:
                        del m[k]
                    else:
                        m[k] = v
            return f

        return [
            ("hold", lambda e, m: e["hold"].update(consumer_hold="RELEASED")),
            ("audience", lambda e, m: e["boundaries"].update(audience=["admin"])),
            ("b4", lambda e, m: e["approvals"].update(b4="MAYBE")),
            ("perm_flag", lambda e, m: e["approvals"].update(load_permission="yes")),
            ("perm_ref", lambda e, m: e["approvals"].update(load_permission=True)),
            ("placeholder", lambda e, m: e["approvals"].update(staging_policy_ack_ref="AQUATIC_PENDING_X")),
            ("draft", lambda e, m: e.update(draft_status="DRAFT r1")),
            ("dup_station", lambda e, m: e["stations"].append(copy.deepcopy(e["stations"][0]))),
            ("loc_state", lambda e, m: e["stations"][0]["location"].update(state="nearby")),
            ("event_station", lambda e, m: e["events"][0].update(station_key="ST-9")),
            ("depth_inverted", lambda e, m: e["events"][0].update(depth_top_printed="0.5")),
            ("depth_unit", lambda e, m: e["events"][0].update(depth_unit="cm")),
            ("dup_occurrence", lambda e, m: e["records"].append(copy.deepcopy(e["records"][0]))),
            ("origin", rec(0, origin="S9_NEW")),
            ("original_role", rec(0, original_role="BOUND")),
            ("no_adjudication", rec(0, adjudication_ref=DEL)),
            ("line", rec(0, original_line_number=0)),
            ("line_sha", rec(0, original_line_sha256="XYZ")),
            ("number", rec(0, number="-1")),
            ("bound_kind", rec(1, bound_kind="GREATER")),
            ("na_value", rec(2, number="1")),
            ("reused", rec(3, derivative_line_sha256=DEL)),
            ("raw_basis", rec(0, raw_basis="dry")),
            ("position", lambda e, m: e["records"][0]["source_position"].update(page=0)),
            ("cell", lambda e, m: e["records"][1]["source_position"].update(physical_column_index=1, row_index=1)),
            ("staging_ref", lambda e, m: m["staging_disposition"].pop("ref")),
            ("overlap_ref", man(overlap_disposition_ref=DEL)),
            ("loader_sha", man(loader_git_sha="abc")),
            ("caveat", lambda e, m: m["dra"].update(release_caveat="none")),
            ("dra_id", lambda e, m: m["dra"].update(id="X")),
            ("bounds", lambda e, m: m["bound_semantics"].update(load_bounds_authorized="no")),
            ("binding_shape", lambda e, m: m["occurrence_bindings"].update(x={"route_to_key": ""})),
            ("rerun_pin", man(overlap_recheck_sha256="0")),
            ("coverage_mirror", man(d1_destination_ref=X.txt("other"))),
            ("route", lambda e, m: next(iter(m["occurrence_bindings"].values())).update(route_to_key="synthetic_z")),
            ("missing_binding", man(occurrence_bindings={})),
            ("threshold", rec(1, printed_text="<0.06")),
        ]

    def test_s8_single_faults(self):
        S = D.planner("s8")
        for name, mut in self.s8_mutations():
            e = X.s8_interchange()
            raw0 = X.dump(e)
            m = X.s8_manifest(raw0, e)
            mut(e, m)
            raw = X.dump(e)
            m["export_sha256"] = X.sha(raw)
            r = self.check("s8", {"interchange": raw, "manifest": X.dump(m)})
            refused = any(D.oracle_refuses(fn, *args) for fn, args in (
                (S.validate_export, (e,)), (S.validate_manifest, (m,)), (S.validate_bindings, (e, m))))
            self.assertTrue(refused, f"{name}: the mutation must be a structural fault")
            self.assertTrue(self.no_disagreement(r), f"{name}: {r['oracle']}")
            self.assertEqual(r["result"], D.EXCEPTIONS_LISTED, name)
            self.assertNotIn(("ORACLE.DISAGREEMENT", "stage.interchange_structure"), self.f(r), name)

    def test_retained_single_faults(self):
        P = D.planner("retained")
        muts = [
            ("extra_key", lambda R: R.inter.update(note=X.txt("extra"))),
            ("medium", lambda R: R.inter["events"][0].update(medium_printed="air")),
            ("point_text", lambda R: R.inter["records"][0].update(printed_text="1.6")),
            ("axis", lambda R: R.inter["records"][0]["source_position"].update(analyte_axis="diag")),
            ("evidence_dup", lambda R: R.inter["evidence_only"].append(copy.deepcopy(R.inter["evidence_only"][0]))),
            ("depth_unit", lambda R: R.inter["events"][0].update(depth_top_printed="0.1", depth_bottom_printed="0.2",
                                                                 depth_unit="cm", depth_reference="x")),
            ("manifest_key", lambda R: R.man.pop("permission_root")),
            ("unit_rule", lambda R: R.man["unit_rules"][0].update(factor="2")),
            ("mapped_and_deferred", lambda R: R.man["deferred_analytes"].update({"AN-A": "WHY"})),
            ("unclassified", lambda R: R.man["substance_map"].pop("AN-B")),
            ("scope", lambda R: R.inter["records"][0].update(disposition_scope="S9")),
            ("location", lambda R: R.inter["stations"][0]["location"].pop("srid")),
            ("audience", lambda R: R.inter["boundaries"].update(audience={"admin": 1, "matrix_admin": 1})),
        ]
        for name, mut in muts:
            R = X.Retained()
            mut(R)
            p = R.pack()
            r = self.check("retained", p)
            e, m = json.loads(p["interchange"]), json.loads(p["manifest"])
            refused = (D.oracle_refuses(P.validate_export, e) or D.oracle_refuses(P.validate_manifest, m)
                       or D.oracle_refuses(P.validate_cross, e, m))
            self.assertTrue(refused, name)
            self.assertTrue(self.no_disagreement(r), f"{name}: {r['oracle']}")
            self.assertEqual(r["result"], D.EXCEPTIONS_LISTED, name)

    def test_semantic_findings_do_not_use_the_oracle_and_later_stages_are_not_pre_failures(self):
        R = X.Retained()
        R.inter["events"][0]["medium_printed"] = None  # semantic deferral only; the validator accepts it
        r = self.check("retained", R.pack())
        self.assertEqual(self.stage(r, "interchange_structure")["oracle"], "ACCEPTED")
        self.assertEqual(self.f(r, "ISSUE"), {})
        self.assertEqual(r["permission"]["state"], "AWAITING_PERMISSION")


class ReviewR1Regressions(Base):
    """Leg 1a round 1: crash classes, role binding, unverified denominators, hash-first medium, manifest-bound intake,
    attributed sediment, intake-only refusal."""

    def test_parseable_malformed_inputs_still_report(self):
        e = X.s8_interchange()
        e["approvals"]["disposition_scopes"] = {"S8": {"source_tables": [{"page": 1, "table": "x"}]}, "R1": {}}
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("SCOPE.DISPOSITION_SCOPES", "interchange.approvals.disposition_scopes"), self.f(r, "ISSUE"))
        e = X.s8_interchange()
        e["records"][0]["analyte_id"] = ["AN-A"]
        raw = X.dump(e)
        r = self.check("s8", {"interchange": raw, "manifest": X.dump(X.s8_manifest(raw, X.s8_interchange()))})
        self.assertIn(("FIELDS.ANALYTE_ID_TYPE", "interchange.records[*].analyte_id"), self.f(r, "ISSUE"))
        files = self.s8_files()
        prior = self.check("s8", files)
        prior["reuse"] = 5
        r = self.check("s8", {**files, "prior_report": X.dump(prior)})
        self.assertEqual(r["reuse"]["state"], "UNEVALUABLE")
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = X.index_entry("evidence_total", "bad\x00path", raw, target=t, scope=X.OP_S8,
                              dialect="s8-held-staging-interchange/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "UNREADABLE")

    def test_an_unexpected_stage_failure_is_listed_and_never_clean(self):
        with mock.patch.object(D, "s8_cross", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(self.f(r, "ISSUE")[("DIAGNOSTIC.STAGE_FAILED", "stage.cross_bindings")], 1)
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)
        self.assertIn(("LOCATION.EXPLICIT_UNLOCATED", "interchange.stations[*].location"), self.f(r, "OK"))

    def test_role_must_match_receipt_dialect(self):
        raw = X.s8_counting_interchange(3)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        data = X.s8_apply_receipt(t["interchange_sha256"])
        entry = X.index_entry("overlap", self.put(data), data, target=t, scope=X.OP_S8, dialect="s8_aquatic_load:apply")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]), "--max-age-hours", "24")
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "ROLE_DIALECT_MISMATCH")
        self.assertEqual(r["evidence"]["freshness"]["overlap"]["state"], "NOT_ESTABLISHED")
        self.assertEqual({s["stage"]: s["state"] for s in r["stages"]}["backend_represented"], "NOT_ESTABLISHED")

    def test_unverified_denominators_stay_unknown(self):
        R = X.Retained()
        R.inter["evidence_only"] = "not a list"
        r = self.check("retained", R.pack(fix_denominator=False))
        self.assertEqual(r["counts"]["evidence_total"]["state"], "UNKNOWN")
        self.assertEqual(r["counts"]["excluded_evidence_only"]["state"], "UNKNOWN")
        p = X.Retained().pack()
        inter = json.loads(p["interchange"])
        inter["denominator"]["total"] = 99
        raw = X.dump(inter)
        man = json.loads(p["manifest"])
        man["export_sha256"] = X.sha(raw)
        r = self.check("retained", {**p, "interchange": raw, "manifest": X.dump(man)})
        self.assertIn(("DENOMINATOR.DECLARED", "interchange.denominator"), self.f(r, "ISSUE"))
        self.assertEqual(r["counts"]["evidence_total"]["state"], "UNKNOWN")

    def test_medium_claims_need_a_hash_match_and_never_establish(self):
        p = X.Retained().pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        note = X.attributed_note("medium")
        entry = X.index_entry("medium", self.put(note), b"other bytes", target=t, scope=X.OP_R,
                              dialect="invented-medium/v1", medium="porewater")
        r = self.check("retained", {**p, "evidence_index": X.evidence_index(t, X.OP_R, [entry])})
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 1)  # mismatched bytes: no conflict
        i, m = X.s8_pair()
        t = {"dialect": "s8", "interchange_sha256": X.sha(i)}
        entry = X.index_entry("medium", self.put(note), note, target=t, scope=X.OP_S8, dialect="invented-medium/v1",
                              medium="sediment")
        r = self.check("s8", {"interchange": i, "manifest": m, "evidence_index": X.evidence_index(t, X.OP_S8, [entry])})
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)
        self.assertEqual(r["counts"]["deferred_by_reason"], {"MEDIUM_NOT_ESTABLISHED": 2})

    def test_intake_receipt_must_name_the_supplied_manifest_in_check(self):
        i, m = X.s8_pair()
        t = {"dialect": "s8", "interchange_sha256": X.sha(i)}
        good = X.intake_result(X.sha(i), manifest_sha256=X.sha(m))
        other = X.intake_result(X.sha(i), manifest_sha256="f" * 64)
        entries = [X.index_entry("intake", self.put(d), d, target=t, scope=X.OP_S8,
                                 dialect="s8-intake-contract-result/v1") for d in (good, other)]
        r = self.check("s8", {"interchange": i, "manifest": m, "evidence_index": X.evidence_index(t, X.OP_S8, entries)})
        self.assertEqual([x["reason"] for x in r["evidence"]["entries"]], [None, "MANIFEST_MISMATCH"])

    def test_intake_only_refusal_is_named(self):
        e = X.s8_interchange()
        e["stations"][0]["station_key"] = 7
        e["events"][0]["station_key"] = 7
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("LOCATION.INTAKE_INPUT_REFUSED", "stage.location_resolution"), self.f(r, "ISSUE"))
        self.assertEqual(self.stage(r, "location_resolution")["state"], "NOT_APPLICABLE")


class ReviewR2Regressions(Base):
    """Leg 1a round 2: per-record failures listed, record counts never ZERO without enumerated records, string
    records refused, index/locations stage failures not shown as absence or zeros, intake binding needs a manifest."""

    RECORD_COUNTS = ("selected", "deferred", "verified_refusal", "unevaluable")

    def assert_record_counts_unknown(self, r):
        self.assertEqual({k: r["counts"][k]["state"] for k in self.RECORD_COUNTS},
                         {k: "UNKNOWN" for k in self.RECORD_COUNTS})
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)

    def test_a_record_destination_failure_is_listed(self):
        with mock.patch.object(D, "_destination", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(self.f(r, "ISSUE")[("DIAGNOSTIC.STAGE_FAILED", "stage.destinations")], 1)
        self.assert_record_counts_unknown(r)
        self.assertIsNone(r["counts"]["deferred_by_reason"])

    def test_an_enumeration_failure_leaves_record_counts_unknown(self):
        with mock.patch.object(D, "s8_interchange", side_effect=RuntimeError("boom")):
            self.assert_record_counts_unknown(self.check("s8", self.s8_files()))
        with mock.patch.object(D, "r_interchange", side_effect=RuntimeError("boom")):
            self.assert_record_counts_unknown(self.check("retained", X.Retained().pack()))

    def test_string_records_are_refused_not_iterated(self):
        e = X.s8_interchange()
        e["records"] = "nope"
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("FIELDS.RECORDS", "interchange.records"), self.f(r, "ISSUE"))
        self.assert_record_counts_unknown(r)
        R = X.Retained()
        R.inter["records"] = "nope"
        r = self.check("retained", R.pack(fix_denominator=False))
        self.assertIn(("FIELDS.RECORDS", "interchange.records"), self.f(r, "ISSUE"))
        self.assert_record_counts_unknown(r)

    def test_an_index_stage_failure_is_not_shown_as_no_evidence(self):
        i, m = X.s8_pair()
        t = {"dialect": "s8", "interchange_sha256": X.sha(i)}
        real, calls = D.evaluate_index, []

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return real(*a, **k)
        with mock.patch.object(D, "evaluate_index", side_effect=flaky):
            r = self.check("s8", {"interchange": i, "manifest": m, "evidence_index": X.evidence_index(t, X.OP_S8, [])})
        self.assertEqual(self.f(r, "ISSUE")[("DIAGNOSTIC.STAGE_FAILED", "stage.evidence_index")], 1)
        self.assertEqual((r["evidence"]["target_state"], r["evidence"]["freshness"]["overlap"]["reason"]),
                         ("STAGE_FAILED", "STAGE_FAILED"))
        self.assertEqual(r["counts"]["backend_represented"].get("reason"), "STAGE_FAILED")
        calls.clear()
        with mock.patch.object(D, "evaluate_index", side_effect=flaky):
            r = self.status(X.evidence_index(t, X.OP_S8, []))
        self.assertEqual((r["evidence"]["target_state"],
                          {s["stage"]: s["reason"] for s in r["stages"]}["backend_represented"]),
                         ("STAGE_FAILED", "STAGE_FAILED"))

    def test_a_locations_failure_reports_no_location_counts(self):
        with mock.patch.object(D, "s8_locations", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertIsNone(r["locations"])
        self.assertNotIn(("LOCATION.EXPLICIT_UNLOCATED", "interchange.stations[*].location"), self.f(r, "OK"))
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)

    def test_a_kinds_failure_leaves_record_counts_unknown(self):
        with mock.patch.object(D, "s8_kind", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assert_record_counts_unknown(r)
        self.assertIsNone(r["destinations"])
        with mock.patch.object(D, "r_kind", side_effect=RuntimeError("boom")):
            self.assert_record_counts_unknown(self.check("retained", X.Retained().pack()))

    def test_overlap_held_is_unknown_after_a_destination_failure(self):
        ok = self.check("retained", X.Retained().hold("ev1").pack())
        self.assertEqual(ok["counts"]["overlap_held"]["state"], "ESTABLISHED")  # the guard's other side
        with mock.patch.object(D, "_destination", side_effect=RuntimeError("boom")):
            r = self.check("retained", X.Retained().hold("ev1").pack())
        self.assertEqual(r["counts"]["overlap_held"]["state"], "UNKNOWN")

    def test_an_enumeration_failure_reports_no_shape_derived_values(self):
        with mock.patch.object(D, "s8_interchange", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual((r["locations"], r["tokens"], r["destinations"]), (None, None, None))
        self.assertNotIn(("CAPACITY.COHORT_STATIONS", "interchange.stations"), self.f(r, "OK"))

    def test_check_intake_receipt_without_manifest_is_unbound(self):
        i, _m = X.s8_pair()
        t = {"dialect": "s8", "interchange_sha256": X.sha(i)}
        d = X.intake_result(X.sha(i), manifest_sha256="f" * 64)
        entry = X.index_entry("intake", self.put(d), d, target=t, scope=X.OP_S8, dialect="s8-intake-contract-result/v1")
        r = self.check("s8", {"interchange": i, "evidence_index": X.evidence_index(t, X.OP_S8, [entry])})
        # Without a manifest operation key the index is never read (a missing binding is no wildcard).
        self.assertEqual(r["evidence"]["entries"], [])
        self.assertIn(("EVIDENCE.CANDIDATE_BINDING_UNAVAILABLE", "evidence_index.target"), self.f(r, "UNEVALUABLE"))
        self.assertEqual(r["counts"]["backend_represented"]["reason"], "CANDIDATE_BINDING_UNAVAILABLE")


class CodexR1Regressions(Base):
    """Codex luna round 1: receipt/target dialect binding, incomplete entries never read, blank medium claims."""

    def test_an_s8_receipt_never_establishes_a_retained_target(self):
        p = X.Retained().pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        scope = json.loads(p["manifest"])["operation_key"]
        data = X.s8_apply_receipt(t["interchange_sha256"])
        rec = json.loads(data)
        rec["operation_key"] = scope
        data = X.dump(rec)
        entry = X.index_entry("loader_apply", self.put(data), data, target=t, scope=scope,
                              dialect="s8_aquatic_load:apply")
        r = self.check("retained", {**p, "evidence_index": X.evidence_index(t, scope, [entry])})
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_NOT_FOR_TARGET_DIALECT")
        self.assertEqual(r["counts"]["backend_represented"]["state"], "NOT_ESTABLISHED")

    def test_semantically_incomplete_entries_are_never_read(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        path = self.put(raw)
        base = X.index_entry("evidence_total", path, raw, target=t, scope=X.OP_S8,
                             dialect="s8-held-staging-interchange/v1")
        for bad in ({"role": None}, {"claim": None}, {"receipt_dialect": 5}, {"receipt_dialect": " "}):
            opened = []
            real_read = D.Reader.read

            def spy(self_, p, _real=real_read, _o=opened):
                _o.append(p)
                return _real(self_, p)
            with mock.patch.object(D.Reader, "read", spy):
                r = self.status(X.evidence_index(t, X.OP_S8, [{**base, **bad}]))
            self.assertEqual(r["evidence"]["entries"][0]["reason"], "BARE_POINTER_OR_INCOMPLETE_ENTRY", bad)
            self.assertNotIn(path, opened, bad)

    def test_a_blank_medium_claim_never_conflicts(self):
        p = X.Retained().pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        scope = json.loads(p["manifest"])["operation_key"]
        ok = self.check("retained", p)
        note = X.attributed_note("blank")
        entry = X.index_entry("medium", self.put(note), note, target=t, scope=scope, medium="  ")
        r = self.check("retained", {**p, "evidence_index": X.evidence_index(t, scope, [entry])})
        self.assertEqual(r["counts"]["selected"], ok["counts"]["selected"])
        self.assertEqual(r["destinations"]["medium"]["medium_conflict"], 0)


class CodexR2Regressions(Base):
    """Codex luna round 2: unusable target binds nothing, invalid timestamps never reconcile, records depend on
    station location, inconsistent readback, non-object list elements."""

    def apply_index(self, raw_inter, observed=("2026-12-21T06:00:00Z",), **receipt_over):
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw_inter)}
        rec = json.loads(X.s8_apply_receipt(t["interchange_sha256"]))
        for k, v in receipt_over.items():
            rec[k] = v
        data = X.dump(rec)
        path = self.put(data)
        entries = [X.index_entry("loader_apply", path, data, target=t, scope=X.OP_S8, observed_at=o,
                                 dialect="s8_aquatic_load:apply") for o in observed]
        return t, X.evidence_index(t, X.OP_S8, entries)

    def stage_map(self, r):
        return {s["stage"]: s for s in r["stages"]}

    def test_an_unusable_interchange_binds_no_evidence(self):
        i, m = X.s8_pair()
        bad = i.replace(b"s8-held-staging-interchange/v1", b"s8-held-staging-interchange/v9")
        _t, idx = self.apply_index(bad)
        r = self.check("s8", {"interchange": bad, "manifest": m, "evidence_index": idx})
        self.assertEqual(r["evidence"]["entries"], [])
        self.assertEqual(r["counts"]["backend_represented"]["state"], "NOT_ESTABLISHED")

    def test_invalid_or_inconsistent_timestamps_never_establish(self):
        raw = X.s8_counting_interchange(2)
        ok = self.status(self.apply_index(raw)[1])
        self.assertEqual(self.stage_map(ok)["backend_represented"]["state"], "ESTABLISHED")  # other side
        for obs in (("not-a-time",), ("2099-01-01T00:00:00Z",), ("2026-12-21T06:00:00Z", "2026-12-21T05:00:00Z")):
            r = self.status(self.apply_index(raw, observed=obs)[1])
            self.assertEqual(self.stage_map(r)["backend_represented"]["state"], "NOT_ESTABLISHED", obs)
            self.assertTrue(all(e["reason"].startswith("INVALID_TIMESTAMP") for e in r["evidence"]["entries"]), obs)

    def test_inconsistent_readback_never_establishes(self):
        raw = X.s8_counting_interchange(2)
        base = json.loads(X.s8_apply_receipt(X.sha(raw)))
        for matched in (-1, 10 ** 6):
            rb = dict(base["readback"], replay_counts=dict(base["readback"]["replay_counts"], positions_matched=matched))
            r = self.status(self.apply_index(raw, readback=rb)[1])
            self.assertEqual(r["evidence"]["entries"][0]["reason"], "INCONSISTENT_READBACK", matched)
            self.assertEqual(self.stage_map(r)["backend_verified"]["state"], "NOT_ESTABLISHED")

    def test_records_depend_on_station_location(self):
        ok = self.check("retained", X.Retained().pack())
        self.assertGreater(ok["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)  # the guard's other side
        R = X.Retained()
        R.inter["stations"][0] = X.r_station("st1", "APPROVED_CENTROID_BINDING")  # no binding proposal supplied
        r = self.check("retained", R.pack())
        self.assertEqual(r["locations"]["UNRESOLVED"], 1)
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)
        self.assertGreater(r["counts"]["deferred_by_reason"].get("STATION_LOCATION_UNRESOLVED", 0), 0)

    def test_non_object_list_elements_are_collected_not_crashes(self):
        e = X.s8_interchange()
        e["stations"].append(5)
        e["events"].append("x")
        e["records"].append(None)
        r = self.check("s8", self.s8_files(e))
        issues = self.f(r, "ISSUE")
        self.assertFalse([k for k in issues if k[0] == "DIAGNOSTIC.STAGE_FAILED"], issues)
        for k in (("FIELDS.STATION_KEY", "interchange.stations[*].station_key"),
                  ("FIELDS.EVENT_KEY", "interchange.events[*].event_key"),
                  ("FIELDS.OCCURRENCE_ID", "interchange.records[*].occurrence_id")):
            self.assertIn(k, issues)
        R = X.Retained()
        R.inter["stations"].append(5)
        R.inter["events"].append("x")
        R.inter["records"].append(None)
        r = self.check("retained", R.pack())
        self.assertFalse([k for k in self.f(r, "ISSUE") if k[0] == "DIAGNOSTIC.STAGE_FAILED"], self.f(r, "ISSUE"))


class CodexR3Regressions(Base):
    """Codex luna round 3: malformed retained location is UNEVALUABLE, timestamp reason precedence, unusable index,
    pre_state after oracle findings."""

    apply_index = CodexR2Regressions.apply_index
    stage_map = CodexR2Regressions.stage_map

    def test_malformed_retained_location_is_unevaluable(self):
        R = X.Retained()
        del R.inter["stations"][0]["location"]["srid"]
        r = self.check("retained", R.pack())
        self.assertEqual((r["locations"]["UNEVALUABLE"], r["locations"]["UNRESOLVED"]), (1, 0))
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)
        self.assertGreater(r["destinations"]["classes"]["UNEVALUABLE"], 0)

    def test_invalid_timestamp_reason_wins_over_incomplete_or_mismatch(self):
        raw = X.s8_counting_interchange(2)
        t, _ = self.apply_index(raw)
        data = X.s8_apply_receipt(t["interchange_sha256"])
        good = X.index_entry("loader_apply", self.put(data), data, target=t, scope=X.OP_S8,
                             observed_at="not-a-time", dialect="s8_aquatic_load:apply")
        incomplete = {k: v for k, v in good.items() if k != "path"}
        mismatch = dict(good, scope="other-scope")
        r = self.status(X.evidence_index(t, X.OP_S8, [incomplete, mismatch]))
        self.assertEqual([e["reason"] for e in r["evidence"]["entries"]], ["INVALID_TIMESTAMP_MALFORMED"] * 2)

    def test_an_unusable_index_is_not_no_evidence(self):
        bad = b'{"schema": "cohort-evidence-index/v9", "target": null, "scope": null, "entries": []}'
        r = self.status(bad)
        self.assertEqual(self.stage_map(r)["backend_represented"]["reason"], "INDEX_INPUT_UNUSABLE")
        i, m = X.s8_pair()
        r = self.check("s8", {"interchange": i, "manifest": m, "evidence_index": bad})
        self.assertEqual(r["counts"]["backend_represented"]["reason"], "INDEX_INPUT_UNUSABLE")

    def test_pre_state_counts_oracle_disagreements(self):
        with mock.patch.object(D, "oracle_refuses", return_value=True):
            r = self.check("s8", self.s8_files())
        self.assertTrue([k for k in self.f(r, "ISSUE") if k[0] == "ORACLE.DISAGREEMENT"])
        self.assertEqual(r["permission"]["pre_state"], "PRE_WITH_EXCEPTIONS")


class CodexR4Regressions(Base):
    """Codex luna round 4: structural faults precede refusal/role outcomes; incomplete claims are never read."""

    def test_a_malformed_record_is_never_a_verified_refusal(self):
        R = X.Retained()
        R.inter["events"][0]["medium_printed"] = "water"
        ok = self.check("retained", R.pack())
        self.assertGreater(ok["destinations"]["classes"]["VERIFIED_REFUSAL"], 0)  # the guard's other side
        R = X.Retained()
        R.inter["events"][0]["medium_printed"] = "water"
        for rec in R.inter["records"]:
            if rec["event_key"] == "ev1":
                rec["analyte_id"] = ""
        r = self.check("retained", R.pack())
        self.assertEqual(r["destinations"]["classes"]["VERIFIED_REFUSAL"], 0)

    def test_a_foreign_role_with_other_faults_is_unevaluable(self):
        R = X.Retained()
        R.inter["records"][0]["role"] = "INVENTED_ROLE"
        clean = self.check("retained", R.pack())
        self.assertEqual(clean["counts"]["deferred_by_reason"].get("ROLE_NOT_IN_DIALECT"), 1)  # other side
        R = X.Retained()
        R.inter["records"][0]["role"] = "INVENTED_ROLE"
        R.inter["records"][0]["analyte_id"] = ""
        r = self.check("retained", R.pack())
        self.assertIsNone(r["counts"]["deferred_by_reason"].get("ROLE_NOT_IN_DIALECT"))

    def test_incomplete_claims_are_never_read(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        path = self.put(raw)
        base = X.index_entry("evidence_total", path, raw, target=t, scope=X.OP_S8,
                             dialect="s8-held-staging-interchange/v1")
        for claim in ({}, {"stage": None}, {"counts": {}}, {"stage": "invented", "counts": {}},
                      {"stage": None, "counts": {"evidence_total": -1}}):
            r = self.status(X.evidence_index(t, X.OP_S8, [dict(base, claim=claim)]))
            self.assertEqual(r["evidence"]["entries"][0]["reason"], "BARE_POINTER_OR_INCOMPLETE_ENTRY", claim)
            self.assertEqual(r["evidence"]["entries"][0]["hash_state"], "NOT_READ", claim)


class CodexR5Regressions(Base):
    """Codex luna round 5: an interchange receipt establishes evidence_total only if the existing validator accepts
    it."""

    def test_an_invalid_interchange_receipt_never_establishes_a_denominator(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                              dialect="s8-held-staging-interchange/v1")
        ok = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual({s["stage"]: s for s in ok["stages"]}["evidence_total"]["state"], "ESTABLISHED")
        bad = json.loads(raw)
        bad["records"] = [{}]
        raw = X.dump(bad)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                              dialect="s8-held-staging-interchange/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_INTERCHANGE_INVALID")
        self.assertEqual({s["stage"]: s for s in r["stages"]}["evidence_total"]["state"], "NOT_ESTABLISHED")


class CodexR6Regressions(Base):
    """Codex luna round 6: an unbound interchange/manifest pair supports nothing; non-negative attributed counts;
    a non-string location form is a per-station finding, not a stage failure."""

    def test_an_unbound_pair_supports_nothing(self):
        p = X.Retained().pack()
        ok = self.check("retained", p)
        self.assertGreater(ok["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)  # the guard's other side
        man = json.loads(p["manifest"])
        man["export_sha256"] = "e" * 64
        r = self.check("retained", {**p, "manifest": X.dump(man)})
        self.assertIn(("PROVENANCE.EXPORT_PIN_MISMATCH", "manifest.export_sha256"), self.f(r, "ISSUE"))
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)
        self.assertEqual(self.stage(r, "cross")["state"], "NOT_APPLICABLE")

    def test_rejected_claims_expose_no_negative_counts(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                              dialect="s8-held-staging-interchange/v1", counts={"evidence_total": -1})
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["attributed_counts"], {})

    def test_a_non_string_location_form_is_a_station_finding(self):
        R = X.Retained()
        R.inter["stations"][0]["location"]["form"] = []
        r = self.check("retained", R.pack())
        self.assertIn(("LOCATION.FORM", "interchange.stations[*].location.form"), self.f(r, "ISSUE"))
        self.assertFalse([k for k in self.f(r, "ISSUE") if k[0] == "DIAGNOSTIC.STAGE_FAILED"], self.f(r, "ISSUE"))


class CodexR7Regressions(Base):
    """Codex luna round 7: unusable recheck pins nothing; unevaluable permission has its own pre_state;
    observation inconsistency is per receipt, not per role."""

    def test_unevaluable_permission_is_not_awaiting(self):
        R = X.Retained()
        p = R.pack()
        r = self.check("retained", {**p, "permission": R.permission(p)})
        self.assertEqual(r["permission"]["pre_state"], "VALID_PRE_PERMISSION_UNEVALUABLE")

    def test_an_unusable_recheck_file_pins_nothing(self):
        e = X.s8_interchange()
        rc = X.dump({"schema": "s8-overlap-recheck/v9"})
        files = self.s8_files(e, overlap_recheck_sha256=X.sha(rc))
        r = self.check("s8", {**files, "overlap_recheck": rc})
        self.assertNotIn(("OVERLAP.RECHECK_PIN", "manifest.overlap_recheck_sha256"), self.f(r, "OK"))
        self.assertIn(("OVERLAP.RECHECK_PIN", "manifest.overlap_recheck_sha256"), self.f(r, "UNEVALUABLE"))

    def test_one_receipt_under_two_roles_at_two_times_is_inconsistent(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        path = self.put(raw)
        a = X.index_entry("evidence_total", path, raw, target=t, scope=X.OP_S8, dialect="s8-held-staging-interchange/v1")
        b = X.index_entry("medium", path, raw, target=t, scope=X.OP_S8, observed_at="2026-12-21T05:00:00Z")
        r = self.status(X.evidence_index(t, X.OP_S8, [a, b]))
        self.assertEqual([e["reason"] for e in r["evidence"]["entries"]], ["INVALID_TIMESTAMP_INCONSISTENT"] * 2)
        self.assertEqual({s["stage"]: s for s in r["stages"]}["evidence_total"]["state"], "NOT_ESTABLISHED")


class CodexR8Regressions(Base):
    """Codex luna round 8: manifest pins are checked before a secondary input is parsed; a locations failure leaves
    record counts UNKNOWN; unread index paths are never output aliases; permission contents are validated;
    unsupported evidence roles are named."""

    def test_a_mismatched_pinned_secondary_input_is_never_parsed(self):
        rc = b'{"a": 1, "a": 2}'  # duplicate keys: would be REJECTED_DUPLICATE_KEY if it were parsed
        files = self.s8_files(None, overlap_recheck_sha256="0" * 64)
        r = self.check("s8", {**files, "overlap_recheck": rc})
        inp = {i["role"]: i for i in r["inputs"]}["overlap_recheck"]
        self.assertEqual((inp["hash_state"], inp["parse_state"]), ("MISMATCH", "NOT_PARSED"))
        self.assertIn(("OVERLAP.RECHECK_PIN_MISMATCH", "manifest.overlap_recheck_sha256"), self.f(r, "ISSUE"))

    def test_a_locations_failure_leaves_record_counts_unknown(self):
        with mock.patch.object(D, "s8_locations", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(r["counts"]["selected"]["state"], "UNKNOWN")
        self.assertEqual(r["counts"]["unevaluable"]["state"], "UNKNOWN")

    def test_an_unread_index_path_is_never_an_output_alias(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        target = os.path.join(self.tmp, "never_written.json")
        entry = {k: v for k, v in X.index_entry("evidence_total", target, raw, target=t, scope=X.OP_S8,
                                                dialect="s8-held-staging-interchange/v1").items() if k != "claim"}
        idx = self.put(X.evidence_index(t, X.OP_S8, [entry]), "index")
        rc, _out, _err = self.main(["status", "--evidence-index", idx, "--as-of", X.AS_OF, "--out", target])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(target))

    def test_invalid_permission_contents_are_an_issue(self):
        R = X.Retained()
        p = R.pack()
        perm = json.loads(R.permission(p))
        perm["granted_scope"]["position_classes"] = []
        r = self.check("retained", {**p, "permission": X.dump(perm)})
        self.assertIn(("PERMISSION.CONTENTS", "permission"), self.f(r, "ISSUE"))
        self.assertEqual(r["permission"]["state"], "ISSUE")

    def test_an_unsupported_role_is_named(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = X.index_entry("bogus", self.put(raw), raw, target=t, scope=X.OP_S8)
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "UNSUPPORTED_ROLE")
        self.assertIn(("EVIDENCE.UNSUPPORTED_ROLE", "evidence_index.entries[*].role"), self.f(r, "NOT_ESTABLISHED"))


class CodexR9Regressions(Base):
    """Codex luna round 9: malformed records leave the denominator UNKNOWN; an unknown role is always named;
    a supplied binding proposal is validated without Form B stations."""

    def test_malformed_records_leave_the_denominator_unknown(self):
        ok = self.check("retained", X.Retained().pack())
        self.assertEqual(ok["counts"]["evidence_total"]["state"], "ESTABLISHED")  # the guard's other side
        R = X.Retained()
        R.inter["records"][0]["analyte_id"] = ""
        r = self.check("retained", R.pack())
        self.assertEqual(r["counts"]["evidence_total"]["state"], "UNKNOWN")

    def test_an_incomplete_unknown_role_is_still_named(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = {k: v for k, v in X.index_entry("bogus", self.put(raw), raw, target=t, scope=X.OP_S8).items()
                 if k != "claim"}
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "UNSUPPORTED_ROLE")

    def test_a_supplied_binding_proposal_is_validated_without_form_b(self):
        p = X.Retained().pack()
        r = self.check("retained", {**p, "binding_proposal": b'{"schema": "retained-location-binding-proposal/v1"}'})
        self.assertIn(("LOCATION.BINDING_PROPOSAL_REJECTED", "input.binding_proposal"), self.f(r, "ISSUE"))


class CodexR10Regressions(Base):
    """Codex luna round 10: index entry paths are reserved against --out before any binding or target check."""

    def assert_refused(self, files, target):
        argv = ["check", "--dialect", "s8"]
        for role, data in files.items():
            argv += [f"--{role.replace('_', '-')}", self.put(data, role)]
        rc, _out, _err = self.main(argv + ["--as-of", X.AS_OF, "--out", target])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(target))

    def index_naming(self, target, t):
        raw = X.s8_counting_interchange(2)
        entry = X.index_entry("evidence_total", target, raw, target=t, scope=X.OP_S8,
                              dialect="s8-held-staging-interchange/v1")
        return X.evidence_index(t, X.OP_S8, [entry])

    def test_unbound_candidate_still_reserves_entry_paths(self):
        i, _m = X.s8_pair()
        target = os.path.join(self.tmp, "unbound_out.json")
        self.assert_refused({"interchange": i, "evidence_index": self.index_naming(
            target, {"dialect": "s8", "interchange_sha256": X.sha(i)})}, target)

    def test_target_mismatch_still_reserves_entry_paths(self):
        i, m = X.s8_pair()
        target = os.path.join(self.tmp, "mismatch_out.json")
        self.assert_refused({"interchange": i, "manifest": m, "evidence_index": self.index_naming(
            target, {"dialect": "s8", "interchange_sha256": "f" * 64})}, target)


class CodexR11Regressions(Base):
    """Codex luna round 11: an unsupported-version index still reserves its entry paths; an absent observed_at is
    a bare pointer, not an invalid timestamp."""

    def test_an_unsupported_index_still_reserves_entry_paths(self):
        target = os.path.join(self.tmp, "unsupported_out.json")
        idx = X.dump({"schema": "cohort-evidence-index/v9", "entries": [{"path": target}]})
        rc, _out, _err = self.main(["status", "--evidence-index", self.put(idx, "index"), "--as-of", X.AS_OF,
                                    "--out", target])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(target))

    def test_an_absent_timestamp_is_a_bare_pointer(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = {k: v for k, v in X.index_entry("overlap", self.put(raw), raw, target=t, scope=X.OP_S8).items()
                 if k != "observed_at"}
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]), "--max-age-hours", "24")
        row = r["evidence"]["entries"][0]
        self.assertEqual((row["reason"], row["freshness"]), ("BARE_POINTER_OR_INCOMPLETE_ENTRY", "NOT_EVALUATED"))
        self.assertEqual(r["evidence"]["freshness"]["overlap"]["freshness"], "NOT_EVALUATED")


class CodexR12Regressions(Base):
    """Codex luna round 12: an unhashable index dialect is a finding, not a crash; a non-string unknown role is
    named; dependent oracle comparisons are NOT_APPLICABLE after their stage failed."""

    def test_an_unhashable_index_dialect_reports(self):
        raw = X.s8_counting_interchange(2)
        idx = X.evidence_index({"dialect": [], "interchange_sha256": X.sha(raw)}, X.OP_S8, [])
        r = self.status(idx)
        self.assertIn(("EVIDENCE.INDEX_TARGET_OR_SCOPE", "evidence_index.target"), self.f(r, "ISSUE"))

    def test_a_non_string_unknown_role_is_named(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = dict(X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8), role=5)
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "UNSUPPORTED_ROLE")

    def test_oracle_comparisons_after_a_stage_failure_are_not_applicable(self):
        with mock.patch.object(D, "s8_interchange", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(self.stage(r, "interchange_structure")["state"], "NOT_APPLICABLE")
        with mock.patch.object(D, "s8_locations", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(self.stage(r, "location_resolution")["state"], "NOT_APPLICABLE")
        with mock.patch.object(D, "s8_kind", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(self.stage(r, "kinds")["state"], "NOT_APPLICABLE")
        for rr in (r,):
            self.assertEqual(rr["result"], D.EXCEPTIONS_LISTED)


class CodexR13Regressions(Base):
    """Codex luna round 13: a retained station without an object location reports (no crash); a cross-stage failure
    leaves record counts UNKNOWN."""

    def test_a_retained_station_without_an_object_location_reports(self):
        for loc in (DEL, 5, None):
            R = X.Retained()
            if loc is DEL:
                del R.inter["stations"][0]["location"]
            else:
                R.inter["stations"][0]["location"] = loc
            r = self.check("retained", R.pack())  # asserts exit code 0 and a JSON report
            self.assertEqual(r["result"], D.EXCEPTIONS_LISTED, loc)
            self.assertFalse([k for k in self.f(r, "ISSUE") if k[0] == "DIAGNOSTIC.STAGE_FAILED"], loc)

    def test_a_cross_failure_leaves_record_counts_unknown(self):
        with mock.patch.object(D, "s8_cross", side_effect=RuntimeError("boom")):
            r = self.check("s8", self.s8_files())
        self.assertEqual(r["counts"]["selected"]["state"], "UNKNOWN")
        with mock.patch.object(D, "r_cross", side_effect=RuntimeError("boom")):
            r = self.check("retained", X.Retained().pack())
        self.assertEqual(r["counts"]["selected"]["state"], "UNKNOWN")


class CodexR14Regressions(Base):
    """Codex luna round 14: an intake receipt establishes the gate only in the audited contract's full shape."""

    def test_a_minimal_intake_receipt_establishes_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}

        def run(data):
            entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                                  dialect="s8-intake-contract-result/v1")
            r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
            return r["evidence"]["entries"][0]["reason"], {s["stage"]: s for s in r["stages"]}["intake_location_gate"]
        reason, st = run(X.intake_result(t["interchange_sha256"]))
        self.assertEqual((reason, st["state"]), (None, "ESTABLISHED"))  # the guard's other side
        minimal = X.dump({"schema": "s8-intake-contract-result/v1", "status": "PASS",
                          "interchange_sha256": t["interchange_sha256"]})
        reason, st = run(minimal)
        self.assertEqual((reason, st["state"]), ("RECEIPT_SHAPE", "NOT_ESTABLISHED"))
        bad = json.loads(X.intake_result(t["interchange_sha256"]))
        bad["unresolved"] = ["x"]
        bad["counts"]["unresolved"] = 1
        reason, _st = run(X.dump(bad))  # a PASS with unresolved stations is not the contract's PASS
        self.assertEqual(reason, "RECEIPT_SHAPE")


class FinalOpusRegressions(Base):
    """Final Opus delta: a manifest-named binding proposal that is not supplied is never reported clean."""

    def test_a_named_but_missing_binding_proposal_is_an_issue(self):
        ok = self.check("retained", X.Retained().pack())
        self.assertEqual(self.f(ok, "ISSUE"), {})  # the guard's other side: not named, not supplied, clean
        R = X.Retained()
        R.man["location_binding"] = {"sha256": "a" * 64, "ref": X.txt("BIND")}
        r = self.check("retained", R.pack())
        self.assertIn(("LOCATION.BINDING_PROPOSAL_MISSING", "input.binding_proposal"), self.f(r, "ISSUE"))
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)


class SolRegressions(Base):
    """Codex sol xhigh: pinned binding proposal checked before parse; cross issues make dependent outcomes
    UNEVALUABLE; intake PASS invariants; reuse location/target terms; impossible counts; no partial output."""

    def test_a_mismatched_pinned_binding_proposal_is_never_parsed(self):
        R = X.Retained()
        R.man["location_binding"] = {"sha256": "a" * 64, "ref": X.txt("BIND")}
        p = R.pack()
        r = self.check("retained", {**p, "binding_proposal": b'{"a": 1, "a": 2}'})
        inp = {i["role"]: i for i in r["inputs"]}["binding_proposal"]
        self.assertEqual((inp["hash_state"], inp["parse_state"]), ("MISMATCH", "NOT_PARSED"))

    def test_a_cross_issue_leaves_no_supported_outcome(self):
        p = X.Retained().pack()
        ok = self.check("retained", p)
        self.assertGreater(ok["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)  # the guard's other side
        man = json.loads(p["manifest"])
        man["substance_map"] = {}
        r = self.check("retained", {**p, "manifest": X.dump(man)})
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)

    def test_an_impossible_intake_pass_establishes_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        doc = json.loads(X.intake_result(t["interchange_sha256"]))
        doc["stations"], doc["counts"]["stations"], doc["counts"]["UNLOCATED_DISPOSITION"] = [], 0, 0
        data = X.dump(doc)  # a PASS with zero stations: the contract never emits it
        entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                              dialect="s8-intake-contract-result/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_SHAPE")

    def test_reuse_tracks_target_identity(self):
        files = self.s8_files()
        prior = self.check("s8", files)
        e = X.s8_interchange()
        i, m = X.s8_pair(e)
        man = json.loads(m)
        man["operation_key"] = man["operation_key"] + "-other"
        r = self.check("s8", {"interchange": i, "manifest": X.dump(man), "prior_report": X.dump(prior)})
        self.assertIn("target", r["reuse"]["recheck_required"])

    def test_represented_above_total_is_unknown(self):
        raw = X.s8_counting_interchange(1)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        ap = X.s8_apply_receipt(t["interchange_sha256"], inserted=2)
        idx = X.evidence_index(t, X.OP_S8, [
            X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                          dialect="s8-held-staging-interchange/v1"),
            X.index_entry("loader_apply", self.put(ap), ap, target=t, scope=X.OP_S8, dialect="s8_aquatic_load:apply")])
        r = self.status(idx)
        st = {s["stage"]: s for s in r["stages"]}
        self.assertEqual(st["backend_represented"]["state"], "UNKNOWN")
        self.assertIsNone(r["lane"]["backend_represented_of_total"])
        self.assertIn(("COUNTS.INCONSISTENT", "stage.backend_represented"), self.f(r, "UNKNOWN"))

    def test_a_failed_write_leaves_no_partial_file(self):
        target = os.path.join(self.tmp, "partial.json")
        real_open = builtins.open

        class Failing:
            def __init__(self, fh):
                self.fh = fh

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.fh.close()
                return False

            def fileno(self):
                return self.fh.fileno()

            def write(self, _data):
                raise OSError("disk full")

        def fake_open(p, mode="r", *a, **k):
            fh = real_open(p, mode, *a, **k)
            return Failing(fh) if str(p) == target else fh
        with mock.patch("builtins.open", side_effect=fake_open):
            with self.assertRaises(D.Refused):
                D.write_new(target, b"x", [])
        self.assertFalse(os.path.exists(target))


class SolR2Regressions(Base):
    """Codex sol round 2: an explicit expectation supplements the manifest pin; strict intake PASS; an intake refusal
    blocks positive outcomes; bounded counts; capacity over a malformed station list."""

    def test_an_explicit_expectation_never_overrides_the_manifest_pin(self):
        rc = b'{"schema": "s8-overlap-recheck/v1"}'
        files = self.s8_files(None, overlap_recheck_sha256="0" * 64)
        r = self.check("s8", {**files, "overlap_recheck": rc}, "--expect-sha256", f"overlap_recheck={X.sha(rc)}")
        inp = {i["role"]: i for i in r["inputs"]}["overlap_recheck"]
        self.assertEqual((inp["hash_state"], inp["parse_state"]), ("MISMATCH", "NOT_PARSED"))

    def test_an_unbound_or_evidence_free_intake_pass_establishes_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}

        def reason(doc):
            data = X.dump(doc)
            entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                                  dialect="s8-intake-contract-result/v1")
            return self.status(X.evidence_index(t, X.OP_S8, [entry]))["evidence"]["entries"][0]["reason"]
        good = json.loads(X.intake_result(t["interchange_sha256"]))
        self.assertIsNone(reason(good))  # the guard's other side
        for change in ({"manifest_sha256": None},
                       {"stations": [dict(good["stations"][0], claims=[])]},
                       {"stations": [{k: v for k, v in good["stations"][0].items() if k != "evidence_ref"}]}):
            self.assertEqual(reason({**good, **change}), "RECEIPT_SHAPE", change)

    def test_an_intake_refusal_blocks_positive_outcomes(self):
        e = X.s8_interchange()
        e["stations"][0]["station_key"] = 7
        e["events"][0]["station_key"] = 7
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("LOCATION.INTAKE_INPUT_REFUSED", "stage.location_resolution"), self.f(r, "ISSUE"))
        classes = r["destinations"]["classes"] if r["destinations"] else {}
        self.assertEqual(classes.get("PERMISSIBLE_COVERAGE_ONLY", 0) + classes.get("SUPPORTED_MEASUREMENT", 0), 0)

    def test_deferred_above_total_is_unknown(self):
        raw = X.s8_counting_interchange(1)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        ap = X.s8_apply_receipt(t["interchange_sha256"], inserted=1, deferred=1000)
        idx = X.evidence_index(t, X.OP_S8, [
            X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                          dialect="s8-held-staging-interchange/v1"),
            X.index_entry("loader_apply", self.put(ap), ap, target=t, scope=X.OP_S8, dialect="s8_aquatic_load:apply")])
        st = {s["stage"]: s for s in self.status(idx)["stages"]}
        self.assertEqual(st["deferred"]["state"], "UNKNOWN")

    def test_capacity_is_unevaluable_over_a_malformed_station_list(self):
        e = X.s8_interchange()
        e["stations"].append(5)
        r = self.check("s8", self.s8_files(e))
        self.assertIn(("CAPACITY.COHORT_STATIONS", "interchange.stations"), self.f(r, "UNEVALUABLE"))


class SolR3Regressions(Base):
    """Codex sol round 3: a kinds-oracle disagreement leaves counts UNKNOWN; a consistent FAIL only; retained bad
    stations are UNEVALUABLE; a retained apply receipt carries overlap_held; depth absence needs explicit nulls."""

    def test_a_kinds_oracle_disagreement_leaves_counts_unknown(self):
        real = D.Oracles.agreement

        def disagree(self_, stage, agree, failed=False):
            return real(self_, stage, False if stage == "kinds" else agree, failed)
        with mock.patch.object(D.Oracles, "agreement", disagree):
            for dialect, files in (("s8", self.s8_files()), ("retained", X.Retained().pack())):
                r = self.check(dialect, files)
                self.assertEqual(r["counts"]["selected"]["state"], "UNKNOWN", dialect)
                self.assertIsNone(r["destinations"], dialect)

    def test_an_inconsistent_intake_fail_establishes_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        data = X.dump(dict(json.loads(X.intake_result(t["interchange_sha256"])), status="FAIL"))
        entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                              dialect="s8-intake-contract-result/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_SHAPE")

    def test_a_duplicate_retained_station_is_unevaluable(self):
        R = X.Retained()
        R.inter["stations"].append(X.r_station("st1", "UNLOCATED_DISPOSITION"))
        r = self.check("retained", R.pack())
        self.assertIsNone(r["locations"])  # a duplicate key: no station count is established (round 13)

    def test_a_retained_apply_receipt_without_overlap_held_is_partial(self):
        p = X.Retained().pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        scope = json.loads(p["manifest"])["operation_key"]
        rec = json.loads(X.s8_apply_receipt(t["interchange_sha256"], operation_key=scope))
        rec["rehearsal"] = False
        data = X.dump(rec)  # no counts.overlap_held
        entry = X.index_entry("loader_apply", self.put(data), data, target=t, scope=scope,
                              dialect="retained_aquatic_load:apply")
        r = self.status(X.evidence_index(t, scope, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "PARTIAL_RECEIPT")

    def test_depth_absence_needs_explicit_nulls(self):
        ok = self.check("retained", X.Retained().pack())
        n_ok = self.f(ok, "SUPPORTED_ABSENCE")[("EVENT.DEPTH_NOT_PRINTED", "interchange.events[*].depth_top_printed")]
        R = X.Retained()
        del R.inter["events"][0]["depth_top_printed"]
        r = self.check("retained", R.pack())
        got = self.f(r, "SUPPORTED_ABSENCE").get(("EVENT.DEPTH_NOT_PRINTED",
                                                   "interchange.events[*].depth_top_printed"), 0)
        self.assertEqual(got, n_ok - 1)


class SolR4Regressions(Base):
    """Codex sol round 4: network/device/stream paths are refused before any filesystem call; exact typed intake
    station results; a known-null binding pin is compared; bad stations never set Form B."""

    def test_unsafe_paths_are_refused_before_any_filesystem_call(self):
        for p in ("\\\\server\\share\\r.json", "//server/share/r.json", "\\\\.\\pipe\\x", "\\\\?\\C:\\x.json",
                  "C:\\x\\in.json:report", "in.json:stream", "bad\x00path"):
            self.assertFalse(D.local_path_ok(p), p)
        for p in ("C:\\x\\in.json", "relative\\in.json", "C:/x/in.json", "/tmp/in.json"):
            self.assertTrue(D.local_path_ok(p), p)
        with mock.patch.object(os.path, "realpath", side_effect=AssertionError("resolved")), \
                mock.patch("builtins.open", side_effect=AssertionError("opened")):
            reader = D.Reader()
            self.assertIsNone(reader.read("\\\\server\\share\\r.json"))
            reader.reserve("\\\\server\\share\\r.json")
        i, m = X.s8_pair()
        argv = ["check", "--dialect", "s8", "--interchange", self.put(i, "i"), "--manifest", self.put(m, "m"),
                "--as-of", X.AS_OF, "--out", self.put(b"x", "existing") + ":report"]
        self.assertEqual(self.main(argv)[0], 2)

    def test_forged_intake_station_results_establish_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}

        def reason(doc):
            data = X.dump(doc)
            entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                                  dialect="s8-intake-contract-result/v1")
            return self.status(X.evidence_index(t, X.OP_S8, [entry]))["evidence"]["entries"][0]["reason"]
        good = json.loads(X.intake_result(t["interchange_sha256"]))
        st = good["stations"][0]
        for bad in (dict(st, disposition_ref=[]), dict(st, evidence_ref={}), dict(st, extra=1),
                    dict(st, events=[5]), dict(st, precision="x")):
            self.assertEqual(reason({**good, "stations": [bad]}), "RECEIPT_SHAPE", bad)

    def test_a_known_null_binding_pin_is_compared(self):
        R = X.Retained()
        p = R.pack()
        perm = json.loads(R.permission(p))
        perm["candidate"]["location_binding_proposal_sha256"] = "d" * 64  # the manifest names no proposal
        r = self.check("retained", {**p, "permission": X.dump(perm)})
        self.assertEqual(r["permission"]["reason"], "CANDIDATE_PIN_MISMATCH")

    def test_a_duplicate_form_b_station_never_sets_form_b(self):
        R = X.Retained()
        R.inter["stations"].append(X.r_station("st1", "APPROVED_CENTROID_BINDING"))
        r = self.check("retained", R.pack())
        self.assertNotIn(("LOCATION.BINDING_PROPOSAL_MISSING", "input.binding_proposal"), self.f(r, "ISSUE"))
        self.assertIsNone(r["locations"])  # a duplicate key: no station count is established (round 13)


class SolR5Regressions(Base):
    """Codex sol round 5: scalar records still report; DOS device names are refused; intake reason vocabulary and
    details; reuse tracks disposition scopes and medium evidence."""

    def test_scalar_records_still_report(self):
        i, m = X.s8_pair()
        e = json.loads(i)
        e["records"] = 1  # the fixture builder cannot build a manifest for this; the pair is built directly
        r = self.check("s8", {"interchange": X.dump(e), "manifest": m})
        self.assertIn(("FIELDS.RECORDS", "interchange.records"), self.f(r, "ISSUE"))
        R = X.Retained()
        R.inter["records"] = 1
        r = self.check("retained", R.pack(fix_denominator=False))
        self.assertIn(("FIELDS.RECORDS", "interchange.records"), self.f(r, "ISSUE"))

    def test_dos_device_names_are_refused(self):
        for p in ("NUL", "con", "CONIN$", "COM1", "C:\\dir\\NUL.txt", "dir/lpt9.json", "nul. ", "aux.tar.gz"):
            self.assertFalse(D.local_path_ok(p), p)
        for p in ("null.json", "console.json", "C:\\dir\\com10.json"):
            self.assertTrue(D.local_path_ok(p), p)

    def test_intake_details_and_reason_vocabulary(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}

        def reason(doc):
            data = X.dump(doc)
            entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                                  dialect="s8-intake-contract-result/v1")
            return self.status(X.evidence_index(t, X.OP_S8, [entry]))["evidence"]["entries"][0]["reason"]
        good = json.loads(X.intake_result(t["interchange_sha256"]))
        for bad in ({"details": [5]}, {"details": ["x"]}, {"status": "FAIL", "reasons": ["INVENTED"]}):
            self.assertEqual(reason({**good, **bad}), "RECEIPT_SHAPE", bad)

    def test_reuse_tracks_disposition_scopes(self):
        files = self.s8_files()
        prior = self.check("s8", files)
        man = json.loads(files["manifest"])
        man["disposition_scopes"] = {"S8": {"source_tables": []}}  # a declared scope change only
        r = self.check("s8", {**files, "manifest": X.dump(man), "prior_report": X.dump(prior)})
        self.assertIn("audience", r["reuse"]["recheck_required"])


class SolR6Regressions(Base):
    """Codex sol round 6: reparse points are never followed; retained measurements need a unit rule; apply receipts
    need the loader's printed pins and exact readback; intake FAIL reasons match the result's state."""

    @unittest.skipUnless(hasattr(__import__("_winapi") if os.name == "nt" else object(), "CreateJunction"),
                         "directory junctions need Windows")
    def test_a_junction_is_never_followed(self):
        import _winapi
        real_dir = os.path.join(self.tmp, "real_dir")
        os.mkdir(real_dir)
        with open(os.path.join(real_dir, "in.json"), "wb") as fh:
            fh.write(b"{}")
        link = os.path.join(self.tmp, "junction")
        _winapi.CreateJunction(real_dir, link)
        try:
            self.assertFalse(D.no_reparse(os.path.join(link, "in.json")))
            self.assertIsNone(D.Reader().read(os.path.join(link, "in.json")))
            with self.assertRaises(D.Refused):
                D.write_new(os.path.join(link, "out.json"), b"x", [])
            self.assertTrue(D.no_reparse(os.path.join(real_dir, "in.json")))  # the guard's other side
        finally:
            os.rmdir(link)  # removes the junction itself, never its target

    def test_a_retained_point_without_a_unit_rule_is_deferred(self):
        ok = self.check("retained", X.Retained().pack())
        self.assertGreater(ok["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)  # the guard's other side
        R = X.Retained()
        for rec in R.inter["records"]:
            rec["unit"] = "ppm"
        r = self.check("retained", R.pack())
        self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)

    def test_a_truncated_or_contradictory_apply_receipt_establishes_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        base = json.loads(X.s8_apply_receipt(t["interchange_sha256"]))

        def reason(doc):
            data = X.dump(doc)
            entry = X.index_entry("loader_apply", self.put(data), data, target=t, scope=X.OP_S8,
                                  dialect="s8_aquatic_load:apply")
            return self.status(X.evidence_index(t, X.OP_S8, [entry]))["evidence"]["entries"][0]["reason"]
        self.assertIsNone(reason(base))  # the guard's other side
        no_pins = {k: v for k, v in base.items() if k not in ("manifest_sha256", "plan_sha256")}
        self.assertEqual(reason(no_pins), "PARTIAL_RECEIPT")
        bad_rb = dict(base, readback={"ok": True, "replay_counts": dict(base["readback"]["replay_counts"],
                                                                        positions_insert=3)})
        self.assertEqual(reason(bad_rb), "INCONSISTENT_READBACK")

    def test_a_forged_intake_fail_establishes_nothing(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        data = X.dump(dict(json.loads(X.intake_result(t["interchange_sha256"])), status="FAIL",
                           reasons=["NO_STATIONS"]))
        entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                              dialect="s8-intake-contract-result/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_SHAPE")


class SolR7Regressions(Base):
    """Codex sol round 7: the CLI refuses a junction output before any lexists; check binds an apply receipt to the
    candidate manifest; a printed refusal survives a conflicting claim; rejected supported receipts are exceptions."""

    @unittest.skipUnless(hasattr(__import__("_winapi") if os.name == "nt" else object(), "CreateJunction"),
                         "directory junctions need Windows")
    def test_the_cli_refuses_a_junction_output_before_any_lexists(self):
        import _winapi
        real_dir = os.path.join(self.tmp, "real_out")
        os.mkdir(real_dir)
        link = os.path.join(self.tmp, "out_junction")
        _winapi.CreateJunction(real_dir, link)
        try:
            i, m = X.s8_pair()
            argv = ["check", "--dialect", "s8", "--interchange", self.put(i, "i"), "--manifest", self.put(m, "m"),
                    "--as-of", X.AS_OF, "--out", os.path.join(link, "report.json")]
            with mock.patch.object(os.path, "lexists", side_effect=AssertionError("lexists before refusal")):
                self.assertEqual(self.main(argv)[0], 2)
            self.assertEqual(os.listdir(real_dir), [])
        finally:
            os.rmdir(link)  # the junction itself, never its target

    def test_check_binds_an_apply_receipt_to_the_candidate_manifest(self):
        i, m = X.s8_pair()
        t = {"dialect": "s8", "interchange_sha256": X.sha(i)}
        ap = X.s8_apply_receipt(t["interchange_sha256"])  # names another manifest ("c" * 64)
        entry = X.index_entry("loader_apply", self.put(ap), ap, target=t, scope=X.OP_S8,
                              dialect="s8_aquatic_load:apply")
        r = self.check("s8", {"interchange": i, "manifest": m, "evidence_index": X.evidence_index(t, X.OP_S8, [entry])})
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "MANIFEST_MISMATCH")
        self.assertEqual(r["counts"]["backend_represented"]["state"], "NOT_ESTABLISHED")
        self.assertIn(("EVIDENCE.SUPPORTED_RECEIPT_REJECTED", "evidence_index.entries[*]"), self.f(r, "ISSUE"))

    def test_a_printed_refusal_survives_a_conflicting_claim(self):
        R = X.Retained()
        R.inter["events"][0]["medium_printed"] = "porewater"
        p = R.pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        scope = json.loads(p["manifest"])["operation_key"]
        note = X.attributed_note("medium")
        entry = X.index_entry("medium", self.put(note), note, target=t, scope=scope, medium="sediment")
        r = self.check("retained", {**p, "evidence_index": X.evidence_index(t, scope, [entry])})
        self.assertGreater(r["destinations"]["classes"]["VERIFIED_REFUSAL"], 0)

    def test_a_rejected_supported_receipt_is_an_exception(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        data = X.dump({"schema": "s8-intake-contract-result/v1", "status": "PASS",
                       "interchange_sha256": t["interchange_sha256"]})
        entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                              dialect="s8-intake-contract-result/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertIn(("EVIDENCE.SUPPORTED_RECEIPT_REJECTED", "evidence_index.entries[*]"), self.f(r, "ISSUE"))
        self.assertEqual(r["result"], D.EXCEPTIONS_LISTED)


class SolR8Regressions(Base):
    """Codex sol round 8: every rejection of a supported receipt is an exception; receipt outcomes partition the
    evidence total; trailing-dot/space aliases are refused; the intake builder's causal states hold."""

    def rejected(self, data, **over):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = dict(X.index_entry("loader_apply", self.put(data), data, target=t, scope=X.OP_S8,
                                   dialect="s8_aquatic_load:apply"), **over)
        return self.f(self.status(X.evidence_index(t, X.OP_S8, [entry])), "ISSUE").get(
            ("EVIDENCE.SUPPORTED_RECEIPT_REJECTED", "evidence_index.entries[*]"), 0)

    def test_every_rejection_of_a_supported_receipt_is_an_exception(self):
        self.assertEqual(self.rejected(b"{not json"), 1)
        self.assertEqual(self.rejected(b'{"a": NaN}'), 1)
        self.assertEqual(self.rejected(b"{}", scope="other-scope"), 1)
        self.assertEqual(self.rejected(b"{}", target={"dialect": "s8", "interchange_sha256": "f" * 64}), 1)

    def test_receipt_outcomes_partition_the_evidence_total(self):
        raw = X.s8_counting_interchange(10)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        ap = X.s8_apply_receipt(t["interchange_sha256"], inserted=8, deferred=8)
        idx = X.evidence_index(t, X.OP_S8, [
            X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                          dialect="s8-held-staging-interchange/v1"),
            X.index_entry("loader_apply", self.put(ap), ap, target=t, scope=X.OP_S8, dialect="s8_aquatic_load:apply")])
        r = self.status(idx)
        st = {s["stage"]: s for s in r["stages"]}
        self.assertEqual((st["backend_represented"]["state"], st["deferred"]["state"]), ("UNKNOWN", "UNKNOWN"))
        self.assertIsNone(r["lane"]["backend_represented_of_total"])

    def test_trailing_dot_or_space_aliases_are_refused(self):
        for p in ("C:\\tmp\\candidate.json.", "C:\\tmp\\candidate.json ", "dir.\\x.json"):
            self.assertFalse(D.local_path_ok(p), p)
        self.assertTrue(D.local_path_ok(".\\x.json"))

    def test_a_malformed_input_intake_fail_has_no_station_results(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        doc = dict(json.loads(X.intake_result(t["interchange_sha256"])), status="FAIL", reasons=["MALFORMED_INPUT"],
                   details=["MALFORMED_INPUT: ValueError: x"])
        data = X.dump(doc)
        entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                              dialect="s8-intake-contract-result/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_SHAPE")


class SolR9Regressions(Base):
    """Codex sol round 9: a refused input path blocks any --out; dry-run receipts are attributed only; intake hash
    causality; unique, ordered intake station elements."""

    def test_a_refused_input_path_blocks_any_output_file(self):
        i, m = X.s8_pair()
        out = os.path.join(self.tmp, "candidate.json")
        argv = ["check", "--dialect", "s8", "--interchange", out + ".", "--manifest", self.put(m, "m"),
                "--as-of", X.AS_OF, "--out", out]
        self.assertEqual(self.main(argv)[0], 2)
        self.assertFalse(os.path.exists(out))
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        entry = X.index_entry("evidence_total", out + " ", raw, target=t, scope=X.OP_S8,
                              dialect="s8-held-staging-interchange/v1")
        idx = self.put(X.evidence_index(t, X.OP_S8, [entry]), "index")
        self.assertEqual(self.main(["status", "--evidence-index", idx, "--as-of", X.AS_OF, "--out", out])[0], 2)
        self.assertFalse(os.path.exists(out))

    def test_a_dry_run_receipt_is_attributed_only(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        d = X.dry_run_receipt()
        entry = X.index_entry("loader_dry_run", self.put(d), d, target=t, scope=X.OP_S8,
                              dialect="s8_aquatic_load:dry-run")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "TARGET_NOT_IN_RECEIPT")
        self.assertNotIn(("EVIDENCE.SUPPORTED_RECEIPT_REJECTED", "evidence_index.entries[*]"), self.f(r, "ISSUE"))

    def test_intake_hash_causality_and_unique_station_elements(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}

        def reason(doc):
            data = X.dump(doc)
            entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                                  dialect="s8-intake-contract-result/v1")
            return self.status(X.evidence_index(t, X.OP_S8, [entry]))["evidence"]["entries"][0]["reason"]
        good = json.loads(X.intake_result(t["interchange_sha256"]))
        no_stations = dict(good, status="FAIL", reasons=["NO_STATIONS"], stations=[], manifest_sha256=None,
                           counts=dict(good["counts"], stations=0, UNLOCATED_DISPOSITION=0))
        self.assertEqual(reason(no_stations), "RECEIPT_SHAPE")
        unresolved = {"station_key": "ST-1", "events": ["EV-1"], "reasons": ["MULTIPLE_RESOLUTIONS"],
                      "claims": ["AUTHENTICATED_COORDINATES", "AUTHENTICATED_COORDINATES"],
                      "resolution": "INTAKE_LOCATION_UNRESOLVED"}
        dup = dict(good, status="FAIL", reasons=["INTAKE_LOCATION_UNRESOLVED"], stations=[unresolved],
                   unresolved=["ST-1"], counts=dict(good["counts"], unresolved=1, UNLOCATED_DISPOSITION=0))
        self.assertEqual(reason(dup), "RECEIPT_SHAPE")


class SolR10Regressions(Base):
    """Codex sol round 10: one event belongs to one station in an intake receipt; superscript COM/LPT aliases."""

    def test_an_event_shared_by_two_stations_is_refused(self):
        raw = X.s8_counting_interchange(2)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        good = json.loads(X.intake_result(t["interchange_sha256"]))
        second = dict(good["stations"][0], station_key="ST-2")  # same event as the first station
        doc = dict(good, stations=[good["stations"][0], second],
                   counts=dict(good["counts"], stations=2, UNLOCATED_DISPOSITION=2))
        data = X.dump(doc)
        entry = X.index_entry("intake", self.put(data), data, target=t, scope=X.OP_S8,
                              dialect="s8-intake-contract-result/v1")
        r = self.status(X.evidence_index(t, X.OP_S8, [entry]))
        self.assertEqual(r["evidence"]["entries"][0]["reason"], "RECEIPT_SHAPE")

    def test_superscript_device_aliases_are_refused(self):
        for sup in ("\u00b9", "\u00b2", "\u00b3"):
            for dev in ("COM", "LPT"):
                self.assertFalse(D.local_path_ok(f"C:\\x\\{dev}{sup}.json"), dev + sup)
        target = os.path.join(self.tmp, "COM\u00b9")
        i, m = X.s8_pair()
        argv = ["check", "--dialect", "s8", "--interchange", self.put(i, "i"), "--manifest", self.put(m, "m"),
                "--as-of", X.AS_OF, "--out", target]
        with mock.patch("builtins.open", side_effect=AssertionError("opened")):
            self.assertEqual(D.write_new.__name__, "write_new")  # (open is patched only around the refusal check)
            self.assertFalse(D.local_path_ok(target))
        self.assertEqual(self.main(argv)[0], 2)
        self.assertFalse(os.path.lexists(os.path.join(self.tmp, "COM1")))
        self.assertTrue(D.local_path_ok("C:\\x\\COM10.json"))  # deliberate: COM0-9/LPT0-9 refused, COM10 is not


class SolR11Regressions(Base):
    """Codex sol round 11: a foreign role is decided before location; scalar retained containers are findings;
    both events of a duplicated identity are untrusted."""

    def test_a_foreign_role_at_an_unresolved_station_is_role_deferred(self):
        R = X.Retained()
        R.inter["stations"][0] = X.r_station("st1", "APPROVED_CENTROID_BINDING")  # unresolved: no proposal
        R.inter["records"][0]["role"] = "INVENTED_ROLE"
        r = self.check("retained", R.pack())
        self.assertEqual(r["counts"]["deferred_by_reason"].get("ROLE_NOT_IN_DIALECT"), 1)

    def test_scalar_retained_containers_are_findings(self):
        for key, cid in (("events", "FIELDS.EVENTS"), ("stations", "FIELDS.STATIONS")):
            R = X.Retained()
            R.inter[key] = 5
            r = self.check("retained", R.pack(fix_denominator=False))
            self.assertIn((cid, f"interchange.{key}"), self.f(r, "ISSUE"), key)

    def test_both_events_of_a_duplicated_identity_are_untrusted(self):
        for order in (0, 1):
            R = X.Retained()
            evs = R.inter["events"]
            twin = dict(evs[0], event_key="ev9")
            R.inter["events"] = [evs[0], twin, evs[1]] if order == 0 else [twin, evs[0], evs[1]]
            r = self.check("retained", R.pack())
            self.assertIn(("EVENT.DUPLICATE_IDENTITY", "interchange.events[*]"), self.f(r, "ISSUE"), order)
            self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0, order)


class SolR12Regressions(Base):
    """Codex sol round 12: a retained manifest must be canonical JSON plus LF; medium evidence is fingerprinted by
    its bytes; a scalar stations value is one finding."""

    def test_a_non_canonical_retained_manifest_is_refused(self):
        p = X.Retained().pack()
        self.assertEqual(self.f(self.check("retained", p), "ISSUE"), {})  # the guard's other side
        man = json.loads(p["manifest"])
        for raw in (json.dumps(man, indent=2, sort_keys=True).encode() + b"\n", p["manifest"][:-1]):
            r = self.check("retained", {**p, "manifest": raw})
            self.assertIn(("MANIFEST.NOT_CANONICAL_SERIALIZATION", "input.manifest.serialization"),
                          self.f(r, "ISSUE"))
            self.assertEqual(r["destinations"]["classes"]["SUPPORTED_MEASUREMENT"], 0)

    def test_medium_evidence_is_fingerprinted_by_its_bytes(self):
        p = X.Retained().pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        scope = json.loads(p["manifest"])["operation_key"]

        def run(label, prior=None):
            note = X.attributed_note(label)
            entry = X.index_entry("medium", self.put(note), note, target=t, scope=scope, medium="sediment")
            files = {**p, "evidence_index": X.evidence_index(t, scope, [entry])}
            if prior is not None:
                files["prior_report"] = X.dump(prior)
            return self.check("retained", files)
        first = run("one")
        r = run("two", first)  # same claim, different evidence bytes
        self.assertIn("medium_evidence", r["reuse"]["recheck_required"])

    def test_a_scalar_stations_value_is_one_finding(self):
        R = X.Retained()
        R.inter["stations"] = 5
        r = self.check("retained", R.pack(fix_denominator=False))
        self.assertEqual(self.f(r, "ISSUE")[("FIELDS.STATIONS", "interchange.stations")], 1)


class SolR13Regressions(Base):
    """Codex sol round 13: evidence is reconciled only against a valid pair; unevaluated medium evidence is not a
    confirmed absence; incompletely enumerated stations give no location counts."""

    def test_evidence_needs_a_valid_pair(self):
        p = X.Retained().pack()
        t = {"dialect": "retained", "interchange_sha256": X.sha(p["interchange"])}
        man = json.loads(p["manifest"])
        rec = json.loads(X.s8_apply_receipt(t["interchange_sha256"], operation_key=man["operation_key"]))
        rec["manifest_sha256"], rec["rehearsal"] = X.sha(p["manifest"]), False
        rec["counts"]["overlap_held"] = 0
        data = X.dump(rec)
        entry = X.index_entry("loader_apply", self.put(data), data, target=t, scope=man["operation_key"],
                              dialect="retained_aquatic_load:apply")
        idx = X.evidence_index(t, man["operation_key"], [entry])
        ok = self.check("retained", {**p, "evidence_index": idx})
        self.assertEqual(ok["counts"]["backend_represented"]["state"], "ESTABLISHED")  # the guard's other side
        pretty = json.dumps(man, indent=2, sort_keys=True).encode() + b"\n"
        r = self.check("retained", {**p, "manifest": pretty, "evidence_index": idx})
        self.assertEqual(r["counts"]["backend_represented"]["state"], "NOT_ESTABLISHED")
        self.assertEqual(r["evidence"]["entries"], [])

    def test_unevaluated_medium_evidence_is_not_confirmed_absence(self):
        files = self.s8_files()
        prior = self.check("s8", files)
        r = self.check("s8", {**files, "prior_report": X.dump(prior), "evidence_index": b"{not json"})
        self.assertNotEqual(r["reuse"]["state"], "REUSE_CANDIDATE_NOT_A_GRANT")
        self.assertIn("medium_evidence", r["reuse"]["unknown_terms"])

    def test_incomplete_stations_give_no_location_counts(self):
        for mutate in (lambda R: R.inter.__setitem__("stations", 5),
                       lambda R: R.inter["stations"].append(5),
                       lambda R: R.inter["stations"].append(X.r_station("st1"))):
            R = X.Retained()
            mutate(R)
            r = self.check("retained", R.pack(fix_denominator=False))
            self.assertIsNone(r["locations"])


class SolR14Regressions(Base):
    """Codex sol round 14: an index that fails target/scope/entries validation leaves medium evidence unknown; an
    empty S8 station list gives no location counts."""

    def test_an_index_rejected_before_its_entries_leaves_medium_unknown(self):
        files = self.s8_files()
        prior = self.check("s8", files)
        i = files["interchange"]
        t = {"dialect": "s8", "interchange_sha256": X.sha(i)}
        bad = X.dump({"schema": "cohort-evidence-index/v1", "target": t, "scope": X.OP_S8, "entries": 5})
        r = self.check("s8", {**files, "prior_report": X.dump(prior), "evidence_index": bad})
        self.assertIn("medium_evidence", r["reuse"]["unknown_terms"])
        r = self.check("s8", {**files, "prior_report": X.dump(prior)})  # no index at all: a real empty state
        self.assertNotIn("medium_evidence", r["reuse"]["unknown_terms"])

    def test_an_empty_s8_station_list_gives_no_location_counts(self):
        i, m = X.s8_pair()
        e = json.loads(i)
        e["stations"] = []
        r = self.check("s8", {"interchange": X.dump(e), "manifest": m})
        self.assertIsNone(r["locations"])


class FinalOpus2Regressions(Base):
    """Final Opus delta after sol GREEN: a contradicted partition voids the same receipt's verified count; NT object
    paths are refused from the string."""

    def test_a_contradicted_partition_voids_verified_too(self):
        raw = X.s8_counting_interchange(6)
        t = {"dialect": "s8", "interchange_sha256": X.sha(raw)}
        ap = X.s8_apply_receipt(t["interchange_sha256"], inserted=5, deferred=3)
        idx = X.evidence_index(t, X.OP_S8, [
            X.index_entry("evidence_total", self.put(raw), raw, target=t, scope=X.OP_S8,
                          dialect="s8-held-staging-interchange/v1"),
            X.index_entry("loader_apply", self.put(ap), ap, target=t, scope=X.OP_S8, dialect="s8_aquatic_load:apply")])
        st = {s["stage"]: s for s in self.status(idx)["stages"]}
        self.assertEqual({k: st[k]["state"] for k in ("backend_represented", "backend_verified", "deferred")},
                         {"backend_represented": "UNKNOWN", "backend_verified": "UNKNOWN", "deferred": "UNKNOWN"})

    def test_nt_object_paths_are_refused(self):
        self.assertFalse(D.local_path_ok("\\??\\UNC\\server\\share\\r.json"))
        self.assertFalse(D.local_path_ok("\\??\\C:\\r.json"))


DEL = object()

if __name__ == "__main__":
    unittest.main()
