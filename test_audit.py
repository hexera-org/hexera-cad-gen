import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from forge.archive import archive
from forge.author import adapter, iterate
from forge.cases import variants
from forge.run import campaign, summarize, write
from forge.stress import challenges, search
from forge.strict import loads
from test_forge import brief


class EvidenceAudit(unittest.TestCase):
    def test_byte_limit(self):
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            adapter(
                [sys.executable, "-c", "print(chr(34)+chr(955)*35000+chr(34))"], {}, 5
            )

    def test_overdrill_variations_are_not_new_designs(self):
        doc = brief("flange")
        doc["spec"].pop("parameter_regions")
        doc["parameters"] = {"overrun": [9, 10]}
        doc["program"][-1]["shape"] = ["z", 9, 11, 5, 2, 1.2]
        doc["program"][3]["shape"] = ["z", 18, 0, -1, "$overrun", 2.5]
        doc["edits"] = doc["edits"][:2]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = campaign([doc], root / "run", workers=2)
            group = result["families"]["flange"]
            self.assertFalse(group["qualified"])
            self.assertEqual(len(group["indistinguishable_probes"]), 1)
            self.assertFalse(
                iterate(
                    doc,
                    root / "author",
                    lambda _: doc["program"],
                    author="test",
                    rounds=1,
                )
            )
            rows = list(
                map(loads, (root / "run" / "rows.jsonl").read_text().splitlines())
            )
            for part in (rows[:-1], rows[1:], rows + rows[:1]):
                with self.assertRaisesRegex(ValueError, "population"):
                    summarize(part)

    def test_failure_cannot_be_erased_by_later_rounds(self):
        self.assertEqual(list(challenges(17)), list(challenges(17)))
        self.assertNotEqual(list(challenges(17)), list(challenges(18)))

        def fake(case, root, timeout):
            if root.name == "round-1" and case["kind"] == "mutant":
                return {**case, "status": "pass"}
            if case["kind"] == "control":
                return {**case, "status": "pass"}
            return {
                **case,
                "status": "fail",
                "checks": {case["target"]: {"status": "fail"}},
            }

        with (
            patch("forge.stress.attempt", side_effect=fake),
            tempfile.TemporaryDirectory() as tmp,
        ):
            report = search(Path(tmp) / "run", seed=1, clean=2, limit=4)
            self.assertEqual(report["clean_streak"], 2)
            self.assertEqual(len(report["rounds"]), 3)
            self.assertTrue(report["findings"])
            self.assertFalse(report["passed"])

    def test_empty_or_one_sided_round_is_not_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i, cases in enumerate(
                ([], [{"kind": "mutant"}], [{"kind": "control"}])
            ):
                with (
                    patch("forge.stress.challenges", return_value=cases),
                    self.assertRaisesRegex(ValueError, "one-sided"),
                ):
                    search(Path(tmp) / str(i))

    def test_real_boundary_challenges(self):
        from forge.run import attempt

        with tempfile.TemporaryDirectory() as tmp:
            results = {
                c["id"]: attempt(c, Path(tmp), 30)
                for c in challenges(83)
                if c["id"].endswith("_shift")
            }
            self.assertEqual(results["flange-permitted_shift"]["status"], "pass")
            self.assertEqual(
                results["flange-excess_shift"]["checks"]["region:east"]["status"],
                "fail",
            )

    def test_infrastructure_does_not_spend_author_retries(self):
        doc = brief("manifold")
        with (
            patch(
                "forge.author.attempt",
                return_value={
                    "status": "unverified",
                    "error": {"stage": "worker", "reason": "timeout"},
                },
            ),
            tempfile.TemporaryDirectory() as tmp,
        ):
            root = Path(tmp) / "test"
            self.assertFalse(
                iterate(doc, root, lambda req: doc["program"], author="test")
            )
            self.assertEqual(len(loads((root / "history.json").read_text())), 1)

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
