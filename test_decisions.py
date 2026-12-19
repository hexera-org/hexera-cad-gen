import unittest
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from forge.decisions import features, score
from forge.diagnostics import analyze, read_run
from forge.invariants import qualify
from forge.strict import loads

DATA = Path(__file__).parent / "data"


class Decisions(unittest.TestCase):
    def test_evidence_and_pre_edit_baselines(self):
        for version in (5, 6):
            paths = [DATA / f"forge-v{version}-{h}.zip" for h in (3, 6, 15)]
            report = score(paths)
            self.assertEqual(
                report, loads((DATA / f"decisions-v{version}.json").read_bytes())
            )
            if version == 5:
                self.assertEqual(
                    sum(
                        r["v5_posthoc_correct"]
                        for r in report["local_leave_family_out"].values()
                    ),
                    96,
                )
        self.assertEqual(
            report["approved_generation_errors"], {"bleed": 2, "return_line": 10}
        )
        self.assertGreaterEqual(len(report["mixed_local_bins"]), 4)
        self.assertTrue(all(report["coverage_gate"].values()))
        self.assertEqual(
            analyze([read_run(p) for p in paths]),
            loads((DATA / "diagnostics-v6.json").read_bytes()),
        )
        with ZipFile(paths[0]) as z:
            for doc in loads(z.read("manifest.json"))["documents"]:
                folder = (
                    "pilot"
                    if doc["family"] in ("axle", "bleed", "rotor", "return_line")
                    else "studio"
                )
                current = loads(
                    (DATA.parent / folder / (doc["family"] + ".json")).read_bytes()
                )
                qualify(current)
                if doc["family"] == "carrier":
                    sleeve = doc["spec"]["regions"][1]["shape"]
                    self.assertEqual(sleeve[3:5], [0.1, 13.8])
                    with self.assertRaisesRegex(ValueError, "mandatory"):
                        qualify(doc)
                    sleeve[3:5] = [0, 14]
                if doc["family"] == "nozzle":
                    self.assertNotIn("coaxial_taper", doc["spec"])
                    with self.assertRaisesRegex(ValueError, "mandatory"):
                        qualify(doc)
                    doc["spec"]["coaxial_taper"] = {"center_mm": [0, 0]}
                if doc["family"] == "shoe":
                    # V6 is frozen evidence from the old, undersized floor gauge.
                    self.assertEqual(doc["spec"]["regions"][0]["shape"][-1], 2.99)
                    with self.assertRaisesRegex(ValueError, "mandatory"):
                        qualify(doc)
                    doc["spec"]["regions"][0]["shape"][-1] = 3
                    with self.assertRaisesRegex(ValueError, "mandatory"):
                        qualify(doc)
                    doc["spec"]["rectangular_pocket"] = {
                        "center_mm": [22, 14],
                        "floor_z_mm": 3,
                        "angle_deg": 25,
                    }
                self.assertEqual(doc, current)

    def test_graph_ledger_and_unobserved_labels(self):
        directory = DATA / "transitions-v6"
        manifest = loads((directory / "manifest.json").read_bytes())
        self.assertEqual((manifest["graphs"], manifest["rows"]), (84, 252))
        tables = {}
        for name, digest in manifest["sha256"].items():
            raw = (directory / (name + ".jsonl")).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), digest)
            tables[name] = list(map(loads, raw.splitlines()))
            self.assertEqual(len(tables[name]), 252)
        errors = [r for r in tables["outcomes"] if r["outcome"] == "generation_error"]
        self.assertEqual(len(errors), 18)
        self.assertTrue(
            all(r["elements"] is None and r["local"] is None for r in errors)
        )
        for x in tables["inputs"]:
            self.assertEqual(
                features(x),
                features({**x, "graph": None, "family": "wrong", "target": "wrong"}),
            )
