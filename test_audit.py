import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from forge.archive import archive
from forge.cases import variants
from forge.run import campaign, summarize, write
from forge.strict import loads
from test_forge import brief


class EvidenceAudit(unittest.TestCase):
    def test_bad_json(self):
        for text in ('{"op":"add","op":"cut"}', "[NaN]", "[Infinity]", "[-1e400]"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                loads(text)

    def test_duplicate_intervention(self):
        doc = brief("flange")
        doc["edits"].append({**doc["edits"][0], "id": "renamed"})
        with self.assertRaisesRegex(ValueError, "duplicate resolved"):
            list(variants(doc))

    def test_no_qualification_with_duplicate_or_absent_parent(self):
        with ZipFile(Path(__file__).parent / "data" / "forge-v1.zip") as z:
            rows = [loads(line) for line in z.read("rows.jsonl").splitlines()]
        group = [r for r in rows if r["family"] == "clevis"]
        self.assertTrue(summarize(group)["families"]["clevis"]["qualified"])
        for broken in (group[1:], group + group[:1], group + group[1:2]):
            self.assertFalse(summarize(broken)["families"]["clevis"]["qualified"])

    def test_corrupt_mesh_and_invented_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            doc = brief("flange")
            doc.update(
                parameters={k: v[:1] for k, v in doc["parameters"].items()}, edits=[]
            )
            campaign([doc], root, mesh_size=3)
            output = Path(tmp) / "run.zip"
            part = root / "flange-nominal" / "part.msh"
            original = part.read_bytes()
            part.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                archive(root, output)
            self.assertFalse(output.exists())
            part.write_bytes(original)
            path = root / "rows.jsonl"
            pristine = path.read_text()
            for k, v in [
                ("checks", {}),
                ("trace", []),
                ("facts", {}),
                ("seconds", {}),
                ("mesh", None),
                ("mesh_sha256", None),
            ]:
                row = loads(pristine)
                row[k] = v
                path.write_text(json.dumps(row) + "\n")
                with self.subTest(key=k), self.assertRaises(ValueError):
                    archive(root, output)
            path.write_text(pristine)
            self.assertEqual(archive(root, output), 5)
            with self.assertRaises(FileExistsError):
                archive(root, output)
            manifest = loads((root / "manifest.json").read_text())
            manifest["mesh_size"] = 2
            write(root / "manifest.json", manifest)
            with self.assertRaisesRegex(ValueError, "input mismatch"):
                archive(root, Path(tmp) / "changed.zip")
