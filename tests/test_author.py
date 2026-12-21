import json
import sys
import tempfile
import unittest
from pathlib import Path

from data_gen.author import adapter, iterate
from data_gen.cases import variants

from .test_data_gen import brief


class AuthorLoop(unittest.TestCase):
    def test_repair_with_hidden_checks(self):
        doc = brief("manifold")
        doc["parameters"] = {"relief_length": [10, 12], "relief_depth": [2]}
        cases = list(variants(doc))
        proposal = list(
            next(c["steps"] for c in cases if c["id"] == "manifold-blind_outlet")
        )
        proposal[-1] = doc["program"][-1]
        seen = []

        def propose(request):
            self.assertNotIn("edits", request)
            self.assertNotIn("program", request)
            seen.append(request)
            if len(seen) == 1:
                return {"spec": {"regions": []}}
            if len(seen) == 2:
                return proposal
            check = request["feedback"]["violations"]["region:branch"]
            self.assertGreater(check["occupied_fraction"], 0)
            branch = next(s for s in request["previous"] if s["id"] == "branch")
            branch["shape"] = ["z", 24, 12, 10, 21, 3]
            return request["previous"]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "replay"
            self.assertTrue(iterate(doc, root, propose, author="scripted test"))
            self.assertEqual(len(seen), 3)
            candidate = json.loads((root / "candidate.json").read_text())
            self.assertEqual(candidate["spec"], doc["spec"])
            self.assertEqual(candidate["edits"], doc["edits"])
            self.assertEqual(
                next(variants(candidate))["contract"], cases[0]["contract"]
            )
            self.assertTrue(
                (root / "round-3" / "manifold-probe_1" / "part.step").is_file()
            )

    def test_exhausted_rounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "declined"
            self.assertFalse(
                iterate(
                    brief("flange"),
                    root,
                    lambda _: [],
                    author="scripted test",
                    rounds=1,
                )
            )
            self.assertFalse((root / "candidate.json").exists())

    def test_stdin_adapter(self):
        result = adapter(
            [sys.executable, "-c", "import sys; print(sys.stdin.read())"], [1], 10
        )
        self.assertEqual(result, [1])
