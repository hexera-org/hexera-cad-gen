import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from forge.archive import archive
from forge.run import campaign, summarize
from test_forge import brief


class Evidence(unittest.TestCase):
    def test_archived_observations(self):
        path = Path(__file__).parent / "data" / "forge-v1.zip"
        with ZipFile(path) as z:
            hashes = json.loads(z.read("sha256.json"))
            for name, expected in hashes.items():
                self.assertEqual(sha256(z.read(name)).hexdigest(), expected)
            rows = [json.loads(line) for line in z.read("rows.jsonl").splitlines()]
            self.assertEqual(summarize(rows), json.loads(z.read("summary.json")))
            self.assertEqual(
                summarize(rows),
                json.loads(path.with_name("forge-v1-summary.json").read_text()),
            )
            self.assertEqual(sum(name.endswith(".step") for name in hashes), 73)
            self.assertEqual(sum(name.endswith(".msh") for name in hashes), 54)

    def test_tampered_part_or_missing_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            d = brief("flange")
            d["edits"] = []
            d["parameters"] = {"dimple_r": [1.2], "dimple_x": [9]}
            result = campaign([d], root)
            self.assertFalse(result["families"]["flange"]["qualified"])
            self.assertEqual(archive(root, Path(tmp) / "ok.zip"), 4)
            (root / "flange-nominal" / "part.step").write_bytes(b"altered")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                archive(root, Path(tmp) / "bad.zip")
            (root / "rows.jsonl").write_text("")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                archive(root, Path(tmp) / "incomplete.zip")
