import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from forge.archive import archive, check_evidence
from forge.cases import variants
from forge.diagnostics import read_run
from forge.policy import eligibility
from forge.recheck import verify_artifacts
from forge.run import attempt, campaign, summarize, write
from forge.strict import loads
from forge.transitions import labels, pre_edit
from test_forge import brief
from test_studio import studio


class Remeasurement(unittest.TestCase):
    def test_removed_cable_witness_cannot_promote_unchanged_mesh(self):
        doc = studio("carrier")
        case = next(variants(doc))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = attempt(case, root, 30, 6.0, True)
            report = row["mesh"]["audit"]["local"]
            self.assertEqual(row["eligibility"], "review")
            self.assertIsNotNone(report["regions"]["cable"]["witness"])
            measured = labels(row, None, case=case)["measurements"]
            self.assertGreater(measured["regions"][0]["radial_intrusion_mm"], 1)
            self.assertNotIn("status", measured["regions"][0])

            def public(observation):
                return pre_edit(case, observation, None, row["experiment"], doc["spec"])

            self.assertEqual(
                public(case),
                public(
                    {
                        **case,
                        "kind": "mutant",
                        "target": "leak",
                        "id": "fake",
                        "facts": row["facts"],
                    }
                ),
            )
            report.update(status="no_witness", max_depth_mm=0.0)
            report["regions"]["cable"].update(
                witness=None,
                depth_mm=0.0,
                minimum_radius_mm=2.1,
                radial_intrusion_mm=0.0,
            )
            row["eligibility"] = eligibility(row)
            self.assertEqual(row["eligibility"], "screened")
            check_evidence(case, row, 6.0, 6, True)
            with self.assertRaisesRegex(ValueError, "measurements differ"):
                verify_artifacts([case], [row], lambda name: (root / name).read_bytes())
            row["seconds"]["mesh"] = -1
            with self.assertRaisesRegex(ValueError, "durations"):
                check_evidence(case, row, 6.0, 6, True)
            del row["mesh"]["audit"]["containment"]
            self.assertEqual(eligibility(row), "unverified")

    def test_consistent_but_invented_audit_never_published(self):
        doc = brief("flange")
        doc.update(
            parameters={k: v[:1] for k, v in doc["parameters"].items()}, edits=[]
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            campaign([doc], root, mesh_size=3.0)
            valid = Path(tmp) / "valid.zip"
            archive(root, valid)
            row = read_run(valid)[0]
            original = root / row["id"] / "result.json"
            audit = row["mesh"]["audit"]
            self.assertGreater(audit["overlap"]["pairs"], 0)
            audit["overlap"]["pairs"] = 0
            audit["overlap"]["tolerance_mm"] = 100
            write(original, {k: row[k] for k in loads(original.read_bytes())})
            (root / "rows.jsonl").write_text(json.dumps(row) + "\n")
            write(root / "summary.json", summarize([row]))
            invalid = Path(tmp) / "bad.zip"
            with self.assertRaisesRegex(ValueError, "measurements differ"):
                archive(root, invalid)
            self.assertFalse(invalid.exists())
            with ZipFile(valid) as z, ZipFile(invalid, "w") as modified:
                hashes = loads(z.read("sha256.json"))
                for name in hashes:
                    raw = (root / name).read_bytes()
                    modified.writestr(name, raw)
                    hashes[name] = sha256(raw).hexdigest()
                modified.writestr("sha256.json", json.dumps(hashes))
            with self.assertRaisesRegex(ValueError, "measurements differ"):
                read_run(invalid)

    def test_legacy_schema_downgrade_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.zip"
            with ZipFile(path, "w") as z:
                body = b'{"version":5}'
                z.writestr("manifest.json", body)
                z.writestr(
                    "sha256.json",
                    json.dumps({"manifest.json": sha256(body).hexdigest()}),
                )
            with self.assertRaisesRegex(ValueError, "legacy"):
                read_run(path)
