"""Unit tests for the S8 extraction-batch intake contract (pre-freeze location gate).

Synthetic data only: the fixtures under fixtures/ carry no real stations, samples, sites, coordinates or ids.
  incident_*  -- the incident shape: every station unlocated, no binding, no disposition (must FAIL).
  resolved_*  -- one station per resolution: (a) authenticated coordinates, (b) the hash-pinned centroid
                 binding (resolved_location_correction.json), (c) an evidence-backed unlocated disposition.
Every FAIL case below has a passing control, so each guard is seen on both sides.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
LOADER_DIR = HERE.parent / "s8"  # the module loads s8_load_plan.py from here by explicit file path
sys.path.insert(0, str(HERE))
import s8_intake_contract as ic  # noqa: E402

FIX = HERE / "fixtures"
ZERO_COUNTS = {"stations": 0, "unresolved": 0, "AUTHENTICATED_COORDINATES": 0, "APPROVED_CENTROID_BINDING": 0,
               "UNLOCATED_DISPOSITION": 0}


def _read(name: str) -> bytes:
    return (FIX / name).read_bytes()


def _raw(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolved() -> tuple[dict, dict, dict]:
    """(interchange, manifest, correction) of the resolved fixture, as objects to mutate."""
    return (json.loads(_read("resolved_interchange.json")), json.loads(_read("resolved_manifest.json")),
            json.loads(_read("resolved_location_correction.json")))


def run(e: dict, m: dict, c: "dict | None" = None, *, pin: bool = True) -> dict:
    """Re-pin the (possibly mutated) objects the way a builder would, then run the check."""
    raw_e = _raw(e)
    m = copy.deepcopy(m)
    m["export_sha256"] = _sha(raw_e)
    raw_c = None
    if c is not None:
        raw_c = _raw(c)
        if pin:
            m["location_correction"] = {"sha256": _sha(raw_c), "ref": m["location_correction"]["ref"]}
    return ic.check_intake(raw_e, _raw(m), raw_c)


def station(result: dict, key: str) -> dict:
    return next(s for s in result["stations"] if s["station_key"] == key)


class FixtureIntegrityTests(unittest.TestCase):
    def test_manifests_pin_their_fixture_bytes(self):
        for prefix in ("incident", "resolved"):
            m = json.loads(_read(f"{prefix}_manifest.json"))
            with self.subTest(fixture=prefix):
                self.assertEqual(m["export_sha256"], _sha(_read(f"{prefix}_interchange.json")))
        m = json.loads(_read("resolved_manifest.json"))
        self.assertEqual(m["location_correction"]["sha256"], _sha(_read("resolved_location_correction.json")))
        self.assertNotIn("location_correction", json.loads(_read("incident_manifest.json")))

    def test_fixtures_are_ascii_lf(self):
        for f in sorted(FIX.iterdir()):
            data = f.read_bytes()
            with self.subTest(file=f.name):
                self.assertNotIn(b"\r", data)
                self.assertTrue(all(b < 128 for b in data))
                self.assertTrue(data.endswith(b"\n"))


class IncidentTests(unittest.TestCase):
    def test_incident_shape_fails_listing_every_station(self):
        r = ic.check_intake(_read("incident_interchange.json"), _read("incident_manifest.json"))
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["reasons"], ["INTAKE_LOCATION_UNRESOLVED"])
        self.assertEqual(r["unresolved"], ["ST-1", "ST-2", "ST-3"])
        for s in r["stations"]:
            with self.subTest(station=s["station_key"]):
                self.assertEqual((s["resolution"], s["reasons"]), ("INTAKE_LOCATION_UNRESOLVED",
                                                                   ["NO_LOCATION_RESOLUTION"]))
        self.assertEqual(station(r, "ST-2")["events"], ["EV-2"])

    def test_incident_cli_exits_nonzero_and_names_every_station(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ic.main(["--interchange", str(FIX / "incident_interchange.json"),
                          "--manifest", str(FIX / "incident_manifest.json")])
        self.assertEqual(rc, 1)
        for key in ("ST-1", "ST-2", "ST-3"):
            self.assertIn(f"INTAKE_LOCATION_UNRESOLVED station_key='{key}' ", out.getvalue())
        self.assertIn("INTAKE FAIL", err.getvalue())
        self.assertIn("'ST-1','ST-2','ST-3'", err.getvalue())
        self.assertIn("must NOT be frozen", out.getvalue())

    def test_incident_cli_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = ic.main(["--interchange", str(FIX / "incident_interchange.json"),
                          "--manifest", str(FIX / "incident_manifest.json"), "--json"])
        self.assertEqual(rc, 1)
        doc = json.loads(out.getvalue())
        self.assertEqual((doc["status"], doc["unresolved"], doc["schema"]),
                         ("FAIL", ["ST-1", "ST-2", "ST-3"], "s8-intake-contract-result/v1"))

    def test_incident_cli_as_a_subprocess(self):
        # The way a candidate builder calls it: a separate isolated interpreter, exit status is the verdict.
        with tempfile.TemporaryDirectory() as d:
            for prefix, want in (("incident", 1), ("resolved", 0)):
                args = [sys.executable, "-I", "-B", str(HERE / "s8_intake_contract.py"),
                        "--interchange", str(FIX / f"{prefix}_interchange.json"),
                        "--manifest", str(FIX / f"{prefix}_manifest.json")]
                if prefix == "resolved":
                    args += ["--location-correction", str(FIX / "resolved_location_correction.json")]
                p = subprocess.run(args, capture_output=True, text=True, cwd=d, timeout=120)
                with self.subTest(fixture=prefix):
                    self.assertEqual(p.returncode, want, p.stderr)


class ResolutionTests(unittest.TestCase):
    def test_resolved_fixture_passes_with_each_resolution(self):
        r = ic.check_intake(_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                            _read("resolved_location_correction.json"))
        self.assertEqual((r["status"], r["reasons"], r["unresolved"]), ("PASS", [], []))
        self.assertEqual([(s["station_key"], s["resolution"]) for s in r["stations"]],
                         [("ST-1", "AUTHENTICATED_COORDINATES"), ("ST-2", "APPROVED_CENTROID_BINDING"),
                          ("ST-3", "UNLOCATED_DISPOSITION")])
        b = station(r, "ST-2")
        self.assertEqual((b["source_site_id"], b["binding_ref"], b["binding_sha256"]),
                         (5, "SYN-LOC-1:BINDING", _sha(_read("resolved_location_correction.json"))))
        self.assertEqual(r["counts"], {"stations": 3, "unresolved": 0, "AUTHENTICATED_COORDINATES": 1,
                                       "APPROVED_CENTROID_BINDING": 1, "UNLOCATED_DISPOSITION": 1})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ic.main(["--interchange", str(FIX / "resolved_interchange.json"),
                          "--manifest", str(FIX / "resolved_manifest.json"),
                          "--location-correction", str(FIX / "resolved_location_correction.json")])
        self.assertEqual(rc, 0)
        self.assertIn("S8 intake contract: PASS", out.getvalue())

    def test_each_resolution_alone_passes(self):
        e, m, c = resolved()
        cases = {"a": (0, None), "b": (1, c), "c": (2, None)}
        for name, (i, corr) in cases.items():
            e2 = copy.deepcopy(e)
            keep = e2["stations"][i]["station_key"]
            e2["stations"] = [e2["stations"][i]]
            e2["events"] = [ev for ev in e2["events"] if ev["station_key"] == keep]
            e2["records"] = [x for x in e2["records"] if x["event_key"] in {ev["event_key"] for ev in e2["events"]}]
            m2 = copy.deepcopy(m)
            if corr is None:
                del m2["location_correction"]
            with self.subTest(resolution=name):
                r = run(e2, m2, corr)
                self.assertEqual((r["status"], r["unresolved"]), ("PASS", []))


class BindingTests(unittest.TestCase):
    """(b) is validated by s8_load_plan.location_expectations -- the loader's own check, not a copy."""

    def _without(self, field: str) -> dict:
        e, m, c = resolved()
        del c["station_bindings"][0][field]
        return run(e, m, c)

    def test_binding_without_precision_fails(self):
        self.assertEqual(run(*resolved())["status"], "PASS")  # control
        for field in ("coordinate_quality_tier", "location_kind"):
            with self.subTest(field=field):
                r = self._without(field)
                self.assertEqual(r["status"], "FAIL")
                self.assertIn("LOCATION_BINDING_REJECTED", r["reasons"])
                self.assertEqual(r["unresolved"], ["ST-2"])
                self.assertEqual(station(r, "ST-2")["reasons"], ["NO_LOCATION_RESOLUTION"])

    def test_binding_without_provenance_fails(self):
        for bad in (None, "", "   "):
            e, m, c = resolved()
            if bad is None:
                del c["station_bindings"][0]["provenance_note"]
            else:
                c["station_bindings"][0]["provenance_note"] = bad
            with self.subTest(provenance=bad):
                r = run(e, m, c)
                self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-2"]))
                self.assertIn("LOCATION_BINDING_REJECTED", r["reasons"])
                self.assertTrue(any("provenance_note" in d for d in r["details"]))

    def test_binding_without_registry_site_fails(self):
        e, m, c = resolved()
        c["station_bindings"][0]["source_site_id"] = 6
        r = run(e, m, c)
        self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-2"]))

    def test_binding_sha_mismatch_fails(self):
        raw_e, raw_m = _read("resolved_interchange.json"), _read("resolved_manifest.json")
        raw_c = _read("resolved_location_correction.json")
        self.assertEqual(ic.check_intake(raw_e, raw_m, raw_c)["status"], "PASS")  # control
        for name, corr in (("altered_bytes", raw_c + b" "), ("other_binding", raw_c.replace(b"Synthetic registry",
                                                                                           b"Synthetic Registry"))):
            with self.subTest(case=name):
                r = ic.check_intake(raw_e, raw_m, corr)
                self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-2"]))
                self.assertIn("LOCATION_BINDING_REJECTED", r["reasons"])
                self.assertTrue(any("does not match manifest.location_correction.sha256" in d for d in r["details"]))

    def test_pin_and_file_must_go_together(self):
        raw_e, raw_m = _read("resolved_interchange.json"), _read("resolved_manifest.json")
        r = ic.check_intake(raw_e, raw_m, None)  # pinned, file missing
        self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-2"]))
        self.assertIn("LOCATION_BINDING_REJECTED", r["reasons"])
        e, m, c = resolved()
        del m["location_correction"]
        r = run(e, m, c, pin=False)  # file given, nothing pinned
        self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-2"]))
        self.assertIn("LOCATION_BINDING_REJECTED", r["reasons"])


class DispositionTests(unittest.TestCase):
    def test_disposition_without_evidence_ref_fails(self):
        for bad in (None, "", "  ", 7):
            e, m, c = resolved()
            disp = e["stations"][2]["location"]["unlocated_disposition"]
            if bad is None:
                del disp["evidence_ref"]
            else:
                disp["evidence_ref"] = bad
            with self.subTest(evidence_ref=bad):
                r = run(e, m, c)
                self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-3"]))
                self.assertEqual(station(r, "ST-3")["reasons"], ["EVIDENCE_REF_MISSING"])

    def test_disposition_without_disposition_ref_fails(self):
        e, m, c = resolved()
        del e["stations"][2]["location"]["unlocated_disposition"]["disposition_ref"]
        r = run(e, m, c)
        self.assertEqual(station(r, "ST-3")["reasons"], ["DISPOSITION_REF_MISSING"])
        self.assertEqual(r["status"], "FAIL")

    def test_disposition_must_be_an_object(self):
        for bad in (None, "SYN-UNLOC-DISP-1", ["SYN-UNLOC-DISP-1", "SYN-UNLOC-EVID-1"]):
            e, m, c = resolved()
            e["stations"][2]["location"]["unlocated_disposition"] = bad
            with self.subTest(disposition=bad):
                r = run(e, m, c)
                self.assertEqual(station(r, "ST-3")["reasons"], ["DISPOSITION_INVALID"])
                self.assertEqual(r["status"], "FAIL")


class AuthenticatedCoordinateTests(unittest.TestCase):
    def test_located_station_needs_coordinates_srid_precision_and_provenance(self):
        cases = {
            "no_coordinates": ({"coordinates": None}, "COORDINATES_INVALID"),
            "int_coordinates": ({"coordinates": [-101, 46]}, "COORDINATES_INVALID"),
            "one_coordinate": ({"coordinates": [-101.0]}, "COORDINATES_INVALID"),
            "out_of_range": ({"coordinates": [-101.0, 91.0]}, "COORDINATES_INVALID"),
            "bool_coordinate": ({"coordinates": [True, 46.0]}, "COORDINATES_INVALID"),
            "no_srid": ({"srid": None}, "SRID_INVALID"),
            "other_srid": ({"srid": 3857}, "SRID_INVALID"),
            "no_precision": ({"precision": None}, "PRECISION_MISSING"),
            "blank_precision": ({"precision": " "}, "PRECISION_MISSING"),
            "no_provenance": ({"provenance_ref": None}, "PROVENANCE_REF_MISSING"),
            "blank_provenance": ({"provenance_ref": ""}, "PROVENANCE_REF_MISSING"),
        }
        for name, (patch, code) in cases.items():
            e, m, c = resolved()
            loc = e["stations"][0]["location"]
            for k, v in patch.items():
                if v is None:
                    del loc[k]
                else:
                    loc[k] = v
            with self.subTest(case=name):
                r = run(e, m, c)
                self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-1"]))
                self.assertEqual(station(r, "ST-1")["reasons"], [code])

    def test_nan_coordinate_is_malformed(self):
        raw_e = _read("resolved_interchange.json").replace(b"-101.0", b"NaN", 1)
        m = json.loads(_read("resolved_manifest.json"))
        m["export_sha256"] = _sha(raw_e)
        r = ic.check_intake(raw_e, _raw(m), _read("resolved_location_correction.json"))
        self.assertEqual((r["status"], r["reasons"]), ("FAIL", ["MALFORMED_INPUT"]))


class MixedAndAmbiguousTests(unittest.TestCase):
    def test_mixed_batch_names_only_the_unresolved_station(self):
        e, m, c = resolved()
        e["stations"].append({"station_key": "ST-4", "station_label": "Synthetic station 4",
                              "location": {"state": "unlocated"}})
        e["events"].append(dict(e["events"][0], event_key="EV-4", station_key="ST-4", sample_label="S-4",
                                lab_id="L-4", printed_date="2001-01-04", iso_date="2001-01-04"))
        r = run(e, m, c)
        self.assertEqual((r["status"], r["reasons"], r["unresolved"]),
                         ("FAIL", ["INTAKE_LOCATION_UNRESOLVED"], ["ST-4"]))
        self.assertEqual([s["resolution"] for s in r["stations"]],
                         ["AUTHENTICATED_COORDINATES", "APPROVED_CENTROID_BINDING", "UNLOCATED_DISPOSITION",
                          "INTAKE_LOCATION_UNRESOLVED"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                tempfile.TemporaryDirectory() as d:
            raw_e = _raw(e)
            mm = copy.deepcopy(m)
            mm["export_sha256"] = _sha(raw_e)
            pe, pm, pc = (pathlib.Path(d) / n for n in ("e.json", "m.json", "c.json"))
            pe.write_bytes(raw_e)
            pm.write_bytes(_raw(mm))
            pc.write_bytes(_read("resolved_location_correction.json"))
            rc = ic.main(["--interchange", str(pe), "--manifest", str(pm), "--location-correction", str(pc)])
        self.assertEqual(rc, 1)
        unresolved_lines = [x for x in out.getvalue().splitlines() if "INTAKE_LOCATION_UNRESOLVED station_key=" in x]
        self.assertEqual(len(unresolved_lines), 1)
        self.assertIn("station_key='ST-4' ", unresolved_lines[0])

    def test_binding_plus_disposition_is_ambiguous(self):
        e, m, c = resolved()
        e["stations"][1]["location"]["unlocated_disposition"] = {"disposition_ref": "SYN-D", "evidence_ref": "SYN-E"}
        r = run(e, m, c)
        self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-2"]))
        self.assertEqual(station(r, "ST-2")["reasons"], ["MULTIPLE_RESOLUTIONS"])

    def test_located_plus_disposition_is_ambiguous(self):
        e, m, c = resolved()
        e["stations"][0]["location"]["unlocated_disposition"] = {"disposition_ref": "SYN-D", "evidence_ref": "SYN-E"}
        r = run(e, m, c)
        self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-1"]))
        self.assertEqual(station(r, "ST-1")["reasons"], ["MULTIPLE_RESOLUTIONS"])

    def test_binding_on_a_located_station_rejects_the_binding(self):
        # The loader's rule: a correction overlays only an 'unlocated' interchange station.
        e, m, c = resolved()
        e["stations"][1]["location"] = dict(e["stations"][0]["location"])
        r = run(e, m, c)
        self.assertEqual(r["status"], "FAIL")
        self.assertIn("LOCATION_BINDING_REJECTED", r["reasons"])


class MalformedInputTests(unittest.TestCase):
    def _assert_malformed(self, r: dict) -> None:
        self.assertEqual((r["status"], r["reasons"], r["stations"], r["unresolved"]),
                         ("FAIL", ["MALFORMED_INPUT"], [], []))
        self.assertEqual(len(r["details"]), 1)
        self.assertEqual(r["counts"], ZERO_COUNTS)

    def test_malformed_inputs_fail_closed(self):
        raw_e, raw_m = _read("incident_interchange.json"), _read("incident_manifest.json")
        e, m = json.loads(raw_e), json.loads(raw_m)

        def pinned(obj):
            raw = _raw(obj)
            mm = copy.deepcopy(m)
            mm["export_sha256"] = _sha(raw)
            return raw, _raw(mm)
        no_stations_key = copy.deepcopy(e)
        del no_stations_key["stations"]
        no_location = copy.deepcopy(e)
        del no_location["stations"][0]["location"]
        bad_state = copy.deepcopy(e)
        bad_state["stations"][0]["location"]["state"] = "approximate"
        wrong_schema = dict(e, schema="other/v1")
        placeholder = copy.deepcopy(e)
        placeholder["stations"][0]["location"]["unlocated_disposition"] = {"disposition_ref": "AQUATIC_PENDING_X",
                                                                           "evidence_ref": "SYN-E"}
        draft = dict(e, draft_status="DRAFT_NOT_LOADABLE")
        cases = {
            "not_json": (b"{not json", raw_m), "empty": (b"", raw_m), "not_utf8": (b"\xff\xfe", raw_m),
            "array": (b"[]\n", raw_m), "manifest_array": (raw_e, b"[]\n"),
            "duplicate_member": (raw_e.replace(b'"schema":', b'"schema": "x", "schema":', 1), raw_m),
            "no_stations_key": pinned(no_stations_key), "no_location": pinned(no_location),
            "bad_state": pinned(bad_state), "wrong_schema": pinned(wrong_schema),
            "placeholder": pinned(placeholder), "draft": pinned(draft),
            "manifest_wrong_schema": (raw_e, _raw(dict(m, schema="s8-load-manifest/v1"))),
        }
        self.assertEqual(ic.check_intake(raw_e, raw_m)["reasons"], ["INTAKE_LOCATION_UNRESOLVED"])  # control
        for name, (ie, im) in cases.items():
            with self.subTest(case=name):
                r = ic.check_intake(ie, im)
                self._assert_malformed(r)
                # Refused by the inner validation boundary (which records the digest), not only by the outer one.
                self.assertEqual(r["interchange_sha256"], _sha(ie))

    def test_non_bytes_input_fails_closed(self):
        raw_e, raw_m = _read("incident_interchange.json"), _read("incident_manifest.json")
        for args in ((raw_e.decode("ascii"), raw_m), (raw_e, None), (raw_e, raw_m, "not-bytes")):
            with self.subTest(args=[type(a).__name__ for a in args]):
                self._assert_malformed(ic.check_intake(*args))

    def test_unreadable_file_fails_closed(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                tempfile.TemporaryDirectory() as d:
            rc = ic.main(["--interchange", str(pathlib.Path(d) / "absent.json"),
                          "--manifest", str(FIX / "incident_manifest.json"), "--json"])
        self.assertEqual(rc, 1)
        self.assertIn("MALFORMED_INPUT", err.getvalue())
        self._assert_malformed(json.loads(out.getvalue()))

    def test_interchange_not_pinned_by_the_manifest_fails(self):
        raw_e, raw_m = _read("resolved_interchange.json"), _read("resolved_manifest.json")
        raw_c = _read("resolved_location_correction.json")
        r = ic.check_intake(raw_e + b"\n", raw_m, raw_c)  # same objects, different bytes
        self.assertEqual(r["status"], "FAIL")
        self.assertIn("INTERCHANGE_SHA_MISMATCH", r["reasons"])
        self.assertEqual(r["unresolved"], [])

    def test_empty_batch_fails(self):
        e, m, _ = resolved()
        e["stations"], e["events"], e["records"] = [], [], []
        del m["location_correction"]
        r = run(e, m)
        self.assertEqual((r["status"], r["reasons"]), ("FAIL", ["NO_STATIONS"]))


def _two_station_batch(key_a, key_b, bind_key, bind_event: str, label_a: str, label_b: str) -> tuple:
    """In-test batch (no fixture file): station A carries an evidence-backed disposition, station B is bare
    unlocated; the pinned binding names bind_key / bind_event."""
    e, m, c = resolved()
    tmpl = e["events"][0]
    e["stations"] = [
        {"station_key": key_a, "station_label": label_a,
         "location": {"state": "unlocated", "unlocated_disposition": {"disposition_ref": "SYN-D", "evidence_ref": "SYN-E"}}},
        {"station_key": key_b, "station_label": label_b, "location": {"state": "unlocated"}},
    ]
    e["events"] = [dict(tmpl, event_key="EV-a", station_key=key_a, sample_label="S-a", lab_id="L-a",
                        printed_date="2001-02-01", iso_date="2001-02-01"),
                   dict(tmpl, event_key="EV-b", station_key=key_b, sample_label="S-b", lab_id="L-b",
                        printed_date="2001-02-02", iso_date="2001-02-02")]
    e["records"] = []
    sample = {"EV-a": "S-a", "EV-b": "S-b"}[bind_event]
    label = label_a if bind_event == "EV-a" else label_b
    c["station_bindings"][0].update(station_key=bind_key, event_key=bind_event, station_label=label,
                                    sample_label=sample)
    return e, m, c


class KeyTypeTests(unittest.TestCase):
    """Leg 1a P2-1 / codex P2-b: every station_key and event_key must be a non-blank string."""

    def test_int_and_str_station_key_cannot_share_a_binding(self):
        # Control: string keys, the binding covers station "7" itself -> PASS.
        r = run(*_two_station_batch("7-disp", "7", "7", "EV-b", "Synthetic station 7d", "Synthetic station 7"))
        self.assertEqual((r["status"], [s["resolution"] for s in r["stations"]]),
                         ("PASS", ["UNLOCATED_DISPOSITION", "APPROVED_CENTROID_BINDING"]))
        # Exploit: the binding is validated against int 7 (which has a disposition) and would credit str "7",
        # a bare unlocated station it never covered. Refused as malformed; never a PASS.
        r = run(*_two_station_batch(7, "7", 7, "EV-a", "Synthetic station 7", "Synthetic station 7s"))
        self.assertEqual((r["status"], r["reasons"], r["stations"]), ("FAIL", ["MALFORMED_INPUT"], []))
        self.assertIn("station_key must be a non-blank string", r["details"][0])

    def test_non_string_or_blank_keys_are_malformed(self):
        for name, key in (("int", 7), ("float", 7.0), ("bool", True), ("blank", "  "), ("list", ["x"])):
            e, m, c = resolved()
            e["stations"][2]["station_key"] = key
            for ev in e["events"]:
                if ev["station_key"] == "ST-3":
                    ev["station_key"] = key
            with self.subTest(station_key=name):
                r = run(e, m, c)
                self.assertEqual((r["status"], r["reasons"]), ("FAIL", ["MALFORMED_INPUT"]))

    def test_mixed_type_event_keys_fail_closed_without_raising(self):
        e, m, c = resolved()
        e["events"].append(dict(e["events"][2], event_key=1, sample_label="S-x", lab_id="L-x",
                                printed_date="2001-03-01", iso_date="2001-03-01"))  # ST-3 now has "EV-3" and 1
        r = run(e, m, c)  # before the key-type guard, sorted(["EV-3", 1]) raised TypeError here
        self.assertEqual((r["status"], r["reasons"], r["counts"]), ("FAIL", ["MALFORMED_INPUT"], ZERO_COUNTS))
        self.assertIn("event_key must be a non-blank string", r["details"][0])
        e["events"][-1]["event_key"] = "EV-x"  # control: the same batch with a string key passes
        self.assertEqual(run(e, m, c)["status"], "PASS")


_FAKE_PLANNER = r'''
import json, sys, types
fake = types.ModuleType("s8_load_plan")
fake.PlanError = type("PlanError", (ValueError,), {})
fake.loads_strict = lambda raw: json.loads(raw)
fake.validate_manifest = fake.validate_export = lambda *a, **k: None
fake.location_expectations = lambda e, m, c: {}
fake.sha256_bytes = lambda b: "0" * 64
fake._finite_float = lambda v: True
fake._is_int = lambda v: True
sys.modules["s8_load_plan"] = fake
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, sys.argv[1])
import s8_intake_contract as ic
draft = json.loads(open(sys.argv[3], "rb").read())
draft["draft_status"] = "DRAFT_NOT_LOADABLE"
r = ic.check_intake(json.dumps(draft).encode("ascii"), open(sys.argv[4], "rb").read())
print(json.dumps({"fake_used": ic._planner is fake or ic.location_expectations is fake.location_expectations,
                  "planner_file": ic._planner.__file__, "reasons": r["reasons"]}))
'''


class PlannerLoadTests(unittest.TestCase):
    """codex P2-a / Leg 1a P3-3: the planner is the loader folder's file, loaded by path, never a shadow."""

    def test_planner_is_loaded_by_path_from_the_loader_folder(self):
        planner = pathlib.Path(ic._planner.__file__).resolve()
        self.assertEqual(planner, (LOADER_DIR / "s8_load_plan.py").resolve())
        self.assertEqual(planner.parts[-3:], ("matrix-map", "s8", "s8_load_plan.py"))
        self.assertEqual(ic._planner.__name__, "_s8_intake_contract_planner")
        self.assertIs(ic.location_expectations, ic._planner.location_expectations)
        self.assertFalse((HERE / "s8_load_plan.py").exists())

    def test_any_other_planner_path_is_refused_before_execution(self):
        with tempfile.TemporaryDirectory() as d:
            other = pathlib.Path(d) / "matrix-map" / "s8" / "s8_load_plan.py"
            other.parent.mkdir(parents=True)
            other.write_text("EXECUTED = True\n", encoding="ascii")
            saved = sys.modules.get("_s8_intake_contract_planner")
            try:
                with self.assertRaisesRegex(ImportError, "refusing planner"):
                    ic._load_planner(other)
            finally:
                if saved is not None:
                    sys.modules["_s8_intake_contract_planner"] = saved

    def test_preloaded_permissive_fake_is_not_used(self):
        p = subprocess.run([sys.executable, "-I", "-B", "-c", _FAKE_PLANNER, str(HERE), str(LOADER_DIR),
                            str(FIX / "incident_interchange.json"), str(FIX / "incident_manifest.json")],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertFalse(out["fake_used"])
        self.assertEqual(pathlib.Path(out["planner_file"]).resolve(), (LOADER_DIR / "s8_load_plan.py").resolve())
        self.assertEqual(out["reasons"], ["MALFORMED_INPUT"])  # the real validate_export refuses the draft

    def test_import_touches_neither_sys_path_nor_generic_module_names(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); before = list(sys.path); import s8_intake_contract; "
                "print(sys.path == before, sorted(m for m in ('s8_load_plan', 's8_aquatic_load', 'psycopg2', "
                "'psycopg') if m in sys.modules))")
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(HERE)], capture_output=True, text=True,
                           env=env, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "True []")


class FreezeGateTests(unittest.TestCase):
    """codex P1 (r1, r2): the gate PERFORMS the freeze. FAIL creates nothing; PASS makes one new directory holding
    exclusive copies of the inputs and, last, the freeze record. The gate never deletes, renames, links, replaces or
    overwrites anything."""

    def _resolved_bytes(self):
        return (_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                _read("resolved_location_correction.json"))

    def test_pass_freezes_exactly_the_inputs_and_the_record(self):
        raw_e, raw_m, raw_c = self._resolved_bytes()
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            g = ic.freeze_candidate(raw_e, raw_m, raw_c, fz)
            self.assertEqual((g["status"], g["freeze"]["status"], g["result"]["status"]), ("PASS", "FROZEN", "PASS"))
            self.assertEqual(sorted(os.listdir(fz)), ["freeze_record.json", "interchange.json",
                                                      "location_correction.json", "manifest.json"])
            for name, raw in (("interchange.json", raw_e), ("manifest.json", raw_m),
                              ("location_correction.json", raw_c)):
                with self.subTest(copy=name):
                    self.assertEqual((fz / name).read_bytes(), raw)
                    self.assertEqual(g["freeze"]["files"][name], _sha(raw))
            doc = json.loads((fz / "freeze_record.json").read_bytes())
            self.assertEqual(doc, g["record"])
            self.assertEqual((doc["schema"], doc["status"], doc["check_version"]),
                             ("s8-intake-freeze-record/v2", "PASS", ic.CHECK_VERSION))
            self.assertEqual(doc["files"], {"interchange.json": _sha(raw_e), "manifest.json": _sha(raw_m),
                                            "location_correction.json": _sha(raw_c)})
            self.assertEqual(doc["inputs"], {"interchange_sha256": _sha(raw_e), "manifest_sha256": _sha(raw_m),
                                             "location_correction_sha256": _sha(raw_c)})
            self.assertEqual(doc["check_code_sha256"]["s8_load_plan.py"],
                             _sha((LOADER_DIR / "s8_load_plan.py").read_bytes()))
            self.assertEqual(g["freeze"]["files"]["freeze_record.json"], _sha((fz / "freeze_record.json").read_bytes()))

    def test_pass_without_binding_freezes_no_binding_copy(self):
        e, m, _ = resolved()
        del m["location_correction"]
        keep = [s for s in e["stations"] if s["station_key"] != "ST-2"]
        e["stations"] = keep
        e["events"] = [ev for ev in e["events"] if ev["station_key"] != "ST-2"]
        e["records"] = [r for r in e["records"] if r["event_key"] != "EV-2"]
        raw_e = _raw(e)
        m["export_sha256"] = _sha(raw_e)
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            g = ic.freeze_candidate(raw_e, _raw(m), None, fz)
            self.assertEqual(g["freeze"]["status"], "FROZEN")
            self.assertEqual(sorted(os.listdir(fz)), ["freeze_record.json", "interchange.json", "manifest.json"])
            self.assertIsNone(g["record"]["inputs"]["location_correction_sha256"])

    def test_fail_creates_nothing(self):
        cases = {"incident": (_read("incident_interchange.json"), _read("incident_manifest.json"), None),
                 "malformed": (b"{", _read("incident_manifest.json"), None),
                 "binding_rejected": (_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                                      _read("resolved_location_correction.json") + b" ")}
        for name, (raw_e, raw_m, raw_c) in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as d:
                g = ic.freeze_candidate(raw_e, raw_m, raw_c, pathlib.Path(d) / "candidate")
                self.assertEqual((g["status"], g["result"]["status"], g["freeze"]["status"], g["record"]),
                                 ("FAIL", "FAIL", "NOT_FROZEN", None))
                self.assertEqual(os.listdir(d), [])

    def test_existing_path_is_refused_and_untouched(self):
        raw_e, raw_m, raw_c = self._resolved_bytes()
        for kind in ("dir", "file"):
            with self.subTest(existing=kind), tempfile.TemporaryDirectory() as d:
                fz = pathlib.Path(d) / "candidate"
                if kind == "dir":
                    fz.mkdir()
                    (fz / "keep.txt").write_bytes(b"keep\n")
                else:
                    fz.write_bytes(b"keep\n")
                g = ic.freeze_candidate(raw_e, raw_m, raw_c, fz)
                self.assertEqual((g["status"], g["result"]["status"], g["freeze"]["status"]),
                                 ("FAIL", "PASS", "FREEZE_REFUSED"))
                self.assertIn("freeze dir already exists", g["freeze"]["detail"])
                if kind == "dir":
                    self.assertEqual(os.listdir(fz), ["keep.txt"])
                else:
                    self.assertEqual(fz.read_bytes(), b"keep\n")

    def test_failed_write_exits_nonzero_and_leaves_the_partial_dir(self):
        saved = ic._write_exclusive

        def failing(path, data):
            if path.name == "manifest.json":
                raise OSError("simulated write failure")
            return saved(path, data)
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ic._write_exclusive = failing
            try:
                g = ic.freeze_candidate(*self._resolved_bytes(), fz)
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = ic.main(["--interchange", str(FIX / "resolved_interchange.json"), "--manifest",
                                  str(FIX / "resolved_manifest.json"), "--location-correction",
                                  str(FIX / "resolved_location_correction.json"), "--freeze-dir",
                                  str(pathlib.Path(d) / "candidate2")])
            finally:
                ic._write_exclusive = saved
            self.assertEqual((g["status"], g["freeze"]["status"], g["record"]), ("FAIL", "FREEZE_FAILED", None))
            self.assertIn("NOT a frozen candidate", g["freeze"]["detail"])
            self.assertEqual(os.listdir(fz), ["interchange.json"])  # partial dir left in place, nothing deleted
            self.assertEqual(rc, 3)
            self.assertIn("FREEZE FAIL (FREEZE_FAILED)", err.getvalue())
            self.assertEqual(os.listdir(pathlib.Path(d) / "candidate2"), ["interchange.json"])

    def test_write_exclusive_refuses_an_existing_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "manifest.json"
            p.write_bytes(b"keep\n")
            with self.assertRaises(FileExistsError):
                ic._write_exclusive(p, b"new\n")
            self.assertEqual(p.read_bytes(), b"keep\n")
            q = pathlib.Path(d) / "fresh.json"
            self.assertEqual(ic._write_exclusive(q, b"new\n"), _sha(b"new\n"))  # control

    def test_self_hash_failure_exits_3_and_creates_nothing(self):
        saved = ic._file_sha256

        def failing(_path):
            raise OSError("simulated unreadable module")
        with tempfile.TemporaryDirectory() as d:
            ic._file_sha256 = failing
            try:
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = ic.main(["--interchange", str(FIX / "resolved_interchange.json"), "--manifest",
                                  str(FIX / "resolved_manifest.json"), "--location-correction",
                                  str(FIX / "resolved_location_correction.json"), "--freeze-dir",
                                  str(pathlib.Path(d) / "candidate")])
            finally:
                ic._file_sha256 = saved
            self.assertEqual(rc, 3)
            self.assertIn("FREEZE_REFUSED", err.getvalue())
            self.assertEqual(os.listdir(d), [])

    def test_cli_freeze_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ok = ["--interchange", str(FIX / "resolved_interchange.json"), "--manifest",
                  str(FIX / "resolved_manifest.json"), "--location-correction",
                  str(FIX / "resolved_location_correction.json"), "--freeze-dir", str(fz)]
            bad = ["--interchange", str(FIX / "incident_interchange.json"), "--manifest",
                   str(FIX / "incident_manifest.json"), "--freeze-dir", str(pathlib.Path(d) / "never")]
            for argv, want in ((bad, 1), (ok, 0), (ok, 3)):
                with self.subTest(argv=argv[-1], want=want), contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(ic.main(argv), want)
            self.assertEqual(sorted(os.listdir(d)), ["candidate"])
            self.assertEqual(len(os.listdir(fz)), 4)


class NeverRaisesTests(unittest.TestCase):
    """codex r2 P2: check_intake never raises; source_document.sha256 must be a 64-lowercase-hex string."""

    def test_integer_source_document_sha_is_malformed(self):
        e, m, c = resolved()
        self.assertEqual(run(e, m, c)["status"], "PASS")  # control: the same batch with the string digest
        raw_e = _raw(e).replace(b'"sha256": "' + b"a" * 64 + b'"', b'"sha256": ' + b"1" * 64)
        self.assertNotIn(b'"' + b"a" * 64 + b'"', raw_e)
        mm = copy.deepcopy(m)
        mm["export_sha256"] = _sha(raw_e)
        mm["location_correction"]["sha256"] = _sha(_raw(c))
        r = ic.check_intake(raw_e, _raw(mm), _raw(c))  # before the fix: TypeError from len() on the int
        self.assertEqual((r["status"], r["reasons"], r["counts"]), ("FAIL", ["MALFORMED_INPUT"], ZERO_COUNTS))
        self.assertIn("source_document.sha256 must be 64 lowercase hex", r["details"][0])

    def test_any_internal_exception_becomes_malformed_input(self):
        saved = ic._station_result

        def boom(*_a, **_k):
            raise RuntimeError("simulated internal error")
        ic._station_result = boom
        try:
            r = ic.check_intake(_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                                _read("resolved_location_correction.json"))
        finally:
            ic._station_result = saved
        self.assertEqual((r["status"], r["reasons"], r["stations"], r["counts"]),
                         ("FAIL", ["MALFORMED_INPUT"], [], ZERO_COUNTS))
        self.assertIn("simulated internal error", r["details"][0])


class Leg1aR2Tests(unittest.TestCase):
    """Leg 1a r2 P3s taken: unlocated + coordinates is not a resolution; text output escapes keys."""

    def test_unlocated_station_with_coordinates_but_no_disposition_is_unresolved(self):
        e, m, c = resolved()
        loc = dict(e["stations"][0]["location"], state="unlocated")  # (a)-style fields, but not 'located'
        e["stations"][0]["location"] = loc
        r = run(e, m, c)
        self.assertEqual((r["status"], r["unresolved"]), ("FAIL", ["ST-1"]))
        self.assertEqual(station(r, "ST-1")["reasons"], ["NO_LOCATION_RESOLUTION"])

    def test_text_output_escapes_keys(self):
        forged = "ST-1 ok\n  ok station_key='ZZ' resolution=AUTHENTICATED_COORDINATES"
        e, m, _ = resolved()
        del m["location_correction"]
        e["stations"] = [dict(e["stations"][1], station_key=forged)]  # bare unlocated
        e["events"] = [dict(e["events"][1], station_key=forged)]
        e["records"] = [x for x in e["records"] if x["event_key"] == "EV-2"]
        r = run(e, m)
        self.assertEqual(r["unresolved"], [forged])
        text = ic.format_text(r)
        self.assertFalse(any(line.startswith("  ok station_key=") for line in text.splitlines()))
        self.assertIn(repr(forged), text)


class SnapshotTests(unittest.TestCase):
    """codex r3 P2: every input is snapshotted once; the frozen copies are exactly the checked bytes."""

    def _resolved_bytes(self):
        return (_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                _read("resolved_location_correction.json"))

    def test_bytearray_mutated_during_self_hash_never_freezes_unchecked_bytes(self):
        raw_e, raw_m, raw_c = self._resolved_bytes()
        ba = bytearray(raw_e)
        saved = ic._file_sha256
        calls = []

        def mutating(path):  # runs after the check PASSED, before any copy is written
            if not calls:
                i = ba.find(b"Synthetic station 1")
                ba[i:i + 19] = b"Synthetic station 9"
            calls.append(path)
            return saved(path)
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ic._file_sha256 = mutating
            try:
                g = ic.freeze_candidate(ba, raw_m, raw_c, fz)
            finally:
                ic._file_sha256 = saved
            self.assertNotEqual(bytes(ba), raw_e)  # the caller's object really changed mid-freeze
            self.assertEqual(g["result"]["interchange_sha256"], _sha(raw_e))
            # Invariant: whatever was written is the checked bytes, never the mutated ones.
            if (fz / "interchange.json").exists():
                self.assertEqual((fz / "interchange.json").read_bytes(), raw_e)
            if g["record"] is not None:
                self.assertEqual(g["record"]["files"]["interchange.json"], _sha(raw_e))
            # Design: the snapshot taken on entry is what gets frozen, so the freeze completes with the original bytes.
            self.assertEqual(g["freeze"]["status"], "FROZEN")

    def test_copy_not_matching_the_checked_digest_is_freeze_failed(self):
        saved = ic._write_exclusive

        def tampering(path, data):
            return saved(path, data + b" " if path.name == "manifest.json" else data)
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ic._write_exclusive = tampering
            try:
                g = ic.freeze_candidate(*self._resolved_bytes(), fz)
            finally:
                ic._write_exclusive = saved
            self.assertEqual((g["status"], g["freeze"]["status"], g["record"]), ("FAIL", "FREEZE_FAILED", None))
            self.assertIn("does not hash to the checked bytes", g["freeze"]["detail"])
            self.assertEqual(sorted(os.listdir(fz)), ["interchange.json", "manifest.json"])  # nothing deleted

    def test_non_bytes_inputs_are_refused_by_the_gate(self):
        raw_e, raw_m, raw_c = self._resolved_bytes()
        for name, args in (("str", (raw_e.decode("ascii"), raw_m, raw_c)), ("memoryview", (memoryview(raw_e), raw_m, raw_c)),
                           ("correction_str", (raw_e, raw_m, raw_c.decode("ascii")))):
            with self.subTest(case=name), tempfile.TemporaryDirectory() as d:
                g = ic.freeze_candidate(*args, pathlib.Path(d) / "candidate")
                self.assertEqual((g["status"], g["result"]["reasons"], g["freeze"]["status"]),
                                 ("FAIL", ["MALFORMED_INPUT"], "NOT_FROZEN"))
                self.assertEqual(os.listdir(d), [])
        with tempfile.TemporaryDirectory() as d:  # control: a bytearray is accepted and frozen
            g = ic.freeze_candidate(bytearray(raw_e), bytearray(raw_m), bytearray(raw_c), pathlib.Path(d) / "candidate")
            self.assertEqual(g["freeze"]["status"], "FROZEN")


class FreezeRecordTests(unittest.TestCase):
    """R7: the record is written directly as freeze_record.json, LAST, with O_EXCL; every file is verified through its
    creating descriptor; the gate never deletes, renames, links, replaces or overwrites anything."""

    FOREIGN = b"foreign record written by another actor\n"

    def _raw(self):
        return (_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                _read("resolved_location_correction.json"))

    def _main(self, fz):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = ic.main(["--interchange", str(FIX / "resolved_interchange.json"), "--manifest",
                          str(FIX / "resolved_manifest.json"), "--location-correction",
                          str(FIX / "resolved_location_correction.json"), "--freeze-dir", str(fz)])
        return rc, err.getvalue()

    def _fake_stat(self, real, *, ino_delta=0, mode=None):
        return os.stat_result((real.st_mode if mode is None else mode, real.st_ino + ino_delta, real.st_dev,
                               real.st_nlink, real.st_uid, real.st_gid, real.st_size, int(real.st_atime),
                               int(real.st_mtime), int(real.st_ctime)))

    def _with_stat(self, name, fake):
        """Run the gate with os.stat patched for the file `name` in the freeze dir only (other paths unchanged)."""
        saved_stat = os.stat

        def patched(p, *a, **k):
            r = saved_stat(p, *a, **k)
            if not isinstance(p, int) and pathlib.Path(os.fspath(p)).name == name:
                return fake(r)
            return r
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d))
        fz = pathlib.Path(d) / "candidate"
        os.stat = patched
        try:
            g = ic.freeze_candidate(*self._raw(), fz)
        finally:
            os.stat = saved_stat
        return g, fz

    def test_record_write_failure_is_freeze_failed_and_removes_nothing(self):
        raw_e, raw_m, raw_c = self._raw()
        saved = ic._write_exclusive

        def failing(path, data):
            if path.name == "freeze_record.json":
                raise OSError("simulated record write failure")
            return saved(path, data)
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ic._write_exclusive = failing
            try:
                g = ic.freeze_candidate(raw_e, raw_m, raw_c, fz)
            finally:
                ic._write_exclusive = saved
            self.assertEqual((g["status"], g["freeze"]["status"]), ("FAIL", "FREEZE_FAILED"))
            # What the gate controls: the copies it wrote are all still there, byte for byte (nothing removed).
            self.assertEqual({n: (fz / n).read_bytes() for n in sorted(os.listdir(fz))},
                             {"interchange.json": raw_e, "location_correction.json": raw_c, "manifest.json": raw_m})
        # A failure AFTER a complete record was written (here: its identity check) leaves a complete, parseable
        # record whose listed hashes all re-check, yet the run is FREEZE_FAILED: only the exit status distinguishes.
        g, fz = self._with_stat("freeze_record.json", lambda r: self._fake_stat(r, ino_delta=1))
        self.assertEqual((g["status"], g["freeze"]["status"]), ("FAIL", "FREEZE_FAILED"))
        rec = json.loads((fz / "freeze_record.json").read_bytes())
        self.assertTrue(all(_sha((fz / n).read_bytes()) == h for n, h in rec["files"].items()))

    def test_identity_mismatch_is_freeze_failed(self):
        """codex r6 P2, platform-independent: the path must still name the very regular file the descriptor created."""
        cases = {"other_inode": lambda r: self._fake_stat(r, ino_delta=1),
                 "not_regular": lambda r: self._fake_stat(r, mode=0o040755)}
        for name, fake in cases.items():
            with self.subTest(case=name):
                g, fz = self._with_stat("manifest.json", fake)
                self.assertEqual((g["status"], g["freeze"]["status"], g["record"]), ("FAIL", "FREEZE_FAILED", None))
                self.assertIn("manifest.json", g["freeze"]["detail"])
                self.assertEqual(sorted(os.listdir(fz)), ["interchange.json", "manifest.json"])  # nothing removed

    def test_unprintable_freeze_dir_is_refused(self):
        class Unprintable:
            def __init__(self, path):
                self.path = path

            def __fspath__(self):
                return self.path

            def __str__(self):
                raise RuntimeError("no string form")
        with tempfile.TemporaryDirectory() as d:
            g = ic.freeze_candidate(*self._raw(), Unprintable(str(pathlib.Path(d) / "candidate")))
            self.assertEqual((g["status"], g["result"]["status"], g["freeze"]["status"], g["freeze"]["dir"]),
                             ("FAIL", "PASS", "FREEZE_REFUSED", None))
            self.assertIn("no string form", g["freeze"]["detail"])
            self.assertEqual(os.listdir(d), [])

    def test_foreign_record_present_before_the_record_write_is_refused(self):
        saved = ic._write_exclusive

        def actor_then_write(path, data):
            if path.name == "freeze_record.json":
                path.write_bytes(self.FOREIGN)  # another actor gets there first
            return saved(path, data)
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ic._write_exclusive = actor_then_write
            try:
                rc, err = self._main(fz)
            finally:
                ic._write_exclusive = saved
            self.assertEqual(rc, 3)
            self.assertIn("FREEZE_FAILED", err)
            self.assertEqual((fz / "freeze_record.json").read_bytes(), self.FOREIGN)  # byte-identical
            self.assertEqual(sorted(os.listdir(fz)), ["freeze_record.json", "interchange.json",
                                                      "location_correction.json", "manifest.json"])

    def test_readback_goes_through_the_creating_descriptor(self):
        """Between the write and the read-back of manifest.json the test (a) tries to swap the file at that path
        (POSIX allows it; Windows refuses to replace a file that is open) and (b) traps every reopen of that path by
        name: builtins.open, io.open, os.open, Path.open and Path.read_bytes (other paths are untouched). The gate must
        never reopen the path. Where the swap succeeded, the identity check must make the run FREEZE_FAILED; where it
        was refused, the gate must finish FROZEN with the digest of its own written bytes."""
        import builtins
        import io as _io
        raw_e, raw_m, raw_c = self._raw()
        saved = {"hook": ic._between_write_and_readback, "open": builtins.open, "io_open": _io.open,
                 "os_open": os.open, "p_open": pathlib.Path.open, "p_read_bytes": pathlib.Path.read_bytes}
        state = {"target": None, "reopened": [], "swapped": None}

        def is_target(p):
            if state["target"] is None or isinstance(p, int):
                return False
            try:
                return pathlib.Path(os.fspath(p)) == state["target"]
            except TypeError:
                return False

        def trap(name, real):
            def f(p, *a, **k):
                if is_target(p):
                    state["reopened"].append(name)
                    raise AssertionError(f"the written file was reopened by path via {name}")
                return real(p, *a, **k)
            return f

        def hook(path):
            if path.name != "manifest.json":
                return
            state["target"] = path
            foreign = path.parent / "foreign.tmp"
            with saved["open"](foreign, "wb") as fh:
                fh.write(b"foreign manifest bytes\n")
            try:
                os.replace(foreign, path)
                state["swapped"] = True
            except OSError:
                state["swapped"] = False
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            ic._between_write_and_readback = hook
            builtins.open = trap("open", saved["open"])
            _io.open = trap("io.open", saved["io_open"])
            os.open = trap("os.open", saved["os_open"])
            pathlib.Path.open = trap("Path.open", saved["p_open"])
            pathlib.Path.read_bytes = trap("Path.read_bytes", saved["p_read_bytes"])
            try:
                g = ic.freeze_candidate(raw_e, raw_m, raw_c, fz)
            finally:
                ic._between_write_and_readback = saved["hook"]
                builtins.open, _io.open, os.open = saved["open"], saved["io_open"], saved["os_open"]
                pathlib.Path.open, pathlib.Path.read_bytes = saved["p_open"], saved["p_read_bytes"]
            self.assertEqual(state["reopened"], [])
            self.assertIsNotNone(state["swapped"])
            if state["swapped"]:  # POSIX: the entry now names a foreign file -> never reported FROZEN
                self.assertEqual((g["status"], g["freeze"]["status"]), ("FAIL", "FREEZE_FAILED"))
                self.assertIn("no longer names the file", g["freeze"]["detail"])
            else:  # Windows: swap refused -> the gate's own bytes, verified through the descriptor
                self.assertEqual(g["freeze"]["status"], "FROZEN")
                self.assertEqual(g["freeze"]["files"]["manifest.json"], _sha(raw_m))

    def test_freeze_never_deletes_renames_links_or_replaces(self):
        names = ("unlink", "remove", "rename", "replace", "link", "rmdir")
        saved = {n: getattr(os, n) for n in names}
        calls = []

        def forbidden(name):
            def f(*a, **k):
                calls.append(name)
                raise AssertionError(f"os.{name} called in the freeze path")
            return f
        with tempfile.TemporaryDirectory() as d:
            fz = pathlib.Path(d) / "candidate"
            for n in names:
                setattr(os, n, forbidden(n))
            try:
                g = ic.freeze_candidate(*self._raw(), fz)
            finally:
                for n in names:
                    setattr(os, n, saved[n])
            self.assertEqual(calls, [])
            self.assertEqual(g["freeze"]["status"], "FROZEN")
            self.assertEqual(sorted(os.listdir(fz)), ["freeze_record.json", "interchange.json",
                                                      "location_correction.json", "manifest.json"])

    def test_non_path_freeze_dir_is_refused_cleanly(self):
        for bad in (None, 7, b"candidate"):
            with self.subTest(freeze_dir=bad):
                g = ic.freeze_candidate(*self._raw(), bad)
                self.assertEqual((g["status"], g["result"]["status"], g["freeze"]["status"]),
                                 ("FAIL", "PASS", "FREEZE_REFUSED"))
                self.assertIn("freeze dir is not a path", g["freeze"]["detail"])


class FreezePathTests(unittest.TestCase):
    """Leg 1a r3 P3-2 / P3-4 and the leaf reparse-point refusal."""

    def _resolved_bytes(self):
        return (_read("resolved_interchange.json"), _read("resolved_manifest.json"),
                _read("resolved_location_correction.json"))

    def test_missing_parent_is_refused_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            g = ic.freeze_candidate(*self._resolved_bytes(), pathlib.Path(d) / "absent" / "candidate")
            self.assertEqual((g["status"], g["freeze"]["status"]), ("FAIL", "FREEZE_REFUSED"))
            self.assertIn("freeze dir not created", g["freeze"]["detail"])
            self.assertEqual(os.listdir(d), [])

    def test_non_oserror_from_mkdir_is_freeze_failed_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            g = ic.freeze_candidate(*self._resolved_bytes(), str(pathlib.Path(d) / "bad\x00name"))
            self.assertEqual((g["status"], g["freeze"]["status"]), ("FAIL", "FREEZE_FAILED"))
            self.assertIn("ValueError", g["freeze"]["detail"])
            self.assertEqual(os.listdir(d), [])

    def test_inspection_race_is_freeze_failed_not_a_traceback(self):
        saved = ic._inspect_leaf

        def vanished(_d):
            raise FileNotFoundError("simulated: path removed between lexists and lstat")
        with tempfile.TemporaryDirectory() as d:
            ic._inspect_leaf = vanished
            try:
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = ic.main(["--interchange", str(FIX / "resolved_interchange.json"), "--manifest",
                                  str(FIX / "resolved_manifest.json"), "--location-correction",
                                  str(FIX / "resolved_location_correction.json"), "--freeze-dir",
                                  str(pathlib.Path(d) / "candidate")])
            finally:
                ic._inspect_leaf = saved
            self.assertEqual(rc, 3)
            self.assertIn("FREEZE_FAILED", err.getvalue())
            self.assertEqual(os.listdir(d), [])

    @unittest.skipUnless(os.name == "nt", "directory junctions are a Windows feature")
    def test_leaf_junction_is_refused_and_its_target_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            target = pathlib.Path(d) / "target"
            target.mkdir()
            (target / "sentinel.txt").write_bytes(b"keep\n")
            junction = pathlib.Path(d) / "candidate"
            p = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target)], capture_output=True,
                               text=True, timeout=60)
            if p.returncode != 0:
                self.skipTest(f"mklink /J not available: {p.stdout} {p.stderr}")
            try:
                g = ic.freeze_candidate(*self._resolved_bytes(), junction)
                self.assertEqual((g["status"], g["freeze"]["status"]), ("FAIL", "FREEZE_REFUSED"))
                self.assertIn("a reparse point", g["freeze"]["detail"])
                self.assertEqual(os.listdir(target), ["sentinel.txt"])
            finally:
                # Remove ONLY the junction (cmd rmdir does not follow it), before the temp tree is cleaned up.
                subprocess.run(["cmd", "/c", "rmdir", str(junction)], capture_output=True, timeout=60)
            self.assertFalse(os.path.lexists(junction))
            self.assertEqual((target / "sentinel.txt").read_bytes(), b"keep\n")


class AsciiOutputTests(unittest.TestCase):
    """Both lanes r3 P3: text output is pure ASCII (ascii(), not repr()), so a narrow console codec cannot fail."""

    def test_non_ascii_key_is_escaped_in_text_output(self):
        key = "ST-\u00e9\u4e2d"
        e, m, _ = resolved()
        del m["location_correction"]
        e["stations"] = [dict(e["stations"][1], station_key=key)]
        e["events"] = [dict(e["events"][1], station_key=key)]
        e["records"] = [x for x in e["records"] if x["event_key"] == "EV-2"]
        r = run(e, m)
        self.assertEqual(r["unresolved"], [key])
        text = ic.format_text(r)
        text.encode("ascii")  # raises if any non-ASCII character is printed
        self.assertIn("station_key='ST-\\xe9\\u4e2d'", text)
        raw_e = _raw(e)
        mm = copy.deepcopy(m)
        mm["export_sha256"] = _sha(raw_e)
        with tempfile.TemporaryDirectory() as d:
            pe, pm = pathlib.Path(d) / "e.json", pathlib.Path(d) / "m.json"
            pe.write_bytes(raw_e)
            pm.write_bytes(_raw(mm))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = ic.main(["--interchange", str(pe), "--manifest", str(pm)])
        self.assertEqual(rc, 1)
        out.getvalue().encode("ascii")
        err.getvalue().encode("ascii")


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
