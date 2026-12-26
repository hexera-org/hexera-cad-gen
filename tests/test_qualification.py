import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment
from ops import qualification as q


class QualificationTests(unittest.TestCase):
    def test_no_self_approval_or_stale_revisions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            design = {"load": {"axial_n": 200}}
            for field in ("cad", "unapproved_concept", "seating_experiment"):
                data = field.encode()
                name = field + ".step"
                design[field] = name
                (root / name).write_bytes(data)
                q.write(
                    root / (name + ".json"),
                    {"sha256": attachment.digest(data), "promoted": False, **q.HOLD},
                )
            index = {"study_id": "v", "designs": {"Compact": design}}
            first = q.export(root, index, [])
            rows = q.read(root, "qualification.json")["requests"]
            self.assertEqual(len(rows), 19)
            self.assertTrue(all(r["release"] == "HOLD" for r in rows))
            self.assertEqual(
                [r["maximum_deg"] for r in rows if r["category"] == "reversal"],
                [0.5, 0.5],
            )
            self.assertNotEqual(first, q.export(root, index, ["new finding"]))
            (root / "cad.step").write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "unbound"):
                q.export(root, index, [])
