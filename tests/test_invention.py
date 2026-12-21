import json
import shutil
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import history, invention
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

from .test_session import HOLE, STOCK, TASK


class InventionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.root = self.folder / "result"

    def test_no_archive_or_reference_modules_installed(self):
        # Run the real CLI, adapter sandbox, build, annotation and replay in
        # a checkout without any catalog or archived solution sources.
        codebase = self.folder / "checkout"
        for folder in ("data_gen", "ops"):
            shutil.copytree(
                ROOT / folder,
                codebase / folder,
                ignore=shutil.ignore_patterns(
                    "__pycache__",
                    "sections.py",
                    "catalog.py",
                    "exchange.py",
                    "agent.py",
                    "flange*.py",
                    "housing.py",
                    "carrier.py",
                    "simulator.py",
                ),
            )
        goal = self.folder / "goal.txt"
        goal.write_text("Invent an adjustable interface")
        script = self.folder / "adapter.py"
        script.write_text(f"""import json,sys,os
r=json.load(sys.stdin)
assert not os.path.exists({str(goal)!r})
if r["stage"]=="brief":
    assert set(r)=={{"stage","brief","instructions"}}
    answer={TASK["public"]!r}
elif r["stage"]=="checks":
    assert "previous" not in r and set(r["spec"])=={{"bounds"}}
    answer={TASK["private"]!r}
else:
    assert r["stage"]=="author" and "secret_witness" not in str(r)
    assert not os.path.exists({str(self.root / "task.json")!r})
    answer={{"tool":"submit"}} if r["previous"] else {{"tool":"build","program":{[STOCK, HOLE]!r}}}
print(json.dumps(answer))""")
        cmd = [sys.executable, "-B", "-m", "ops.cli"]
        result = loads(
            subprocess.check_output(
                [
                    *cmd,
                    "cad-session",
                    str(goal),
                    str(self.root),
                    "--from-goal",
                    "--turns",
                    "4",
                    "--author",
                    "test",
                    "--command",
                    sys.executable,
                    str(script),
                ],
                cwd=codebase,
            )
        )
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(result["turns"] + result["planning_calls"], 4)
        self.assertFalse(result["novelty_established"])
        first = loads((self.root / "turn-1/request.json").read_bytes())
        self.assertEqual(first["previous"], [])
        self.assertEqual(first["feedback"]["restorable_turns"], [])
        record = loads(
            subprocess.check_output(
                [*cmd, "cad-history", str(self.root / "model.step"), "--replay"],
                cwd=codebase,
            )
        )["history"]
        self.assertEqual(record["source"]["construction"], "session")
        self.assertNotIn("secret_witness", str(record))
        origin = loads((self.root / "origin.json").read_bytes())
        evidence = loads((self.root / "evidence.json").read_bytes())
        checks = loads((self.root / "parameter-challenges.json").read_bytes())
        self.assertEqual(key(origin), evidence["origin_id"])
        self.assertEqual(key(checks), evidence["parameter_challenges_id"])
        self.assertEqual(origin["task_id"], key(TASK))
        self.assertEqual(checks[0]["parameter"], "radius")
        self.assertTrue(checks[0]["detected"])

    def test_weak_checks_and_solution_injection_never_reach_author(self):
        public = TASK["public"]
        checks = TASK["private"]
        for i, (brief, gauges) in enumerate(
            [
                ({**public, "program": [STOCK]}, checks),
                ({**public, "parameters": {}}, checks),
                ({**public, "bounds": [1, 1, 1, 1, 1, 1]}, checks),
                (public, {**checks, "program": [STOCK]}),
                (public, {"regions": checks["regions"][:1]}),
                (
                    public,
                    {
                        "regions": [
                            {
                                "id": "one",
                                "shape": ["z", 15, 10, 0, 6, 1],
                                "expect": "void",
                            },
                            {
                                "id": "two",
                                "shape": ["box", 0, 0, 0, 1, 1, 1],
                                "expect": "material",
                            },
                        ]
                    },
                ),
            ]
        ):
            with self.subTest(i=i):
                answers = iter([brief, gauges])

                def propose(stage, request, replies=answers):
                    self.assertNotEqual(stage, "author")
                    return next(replies)

                result = invention.generate(
                    "a component", self.folder / str(i), propose, "test", 4
                )
                self.assertEqual(result["status"], "invalid_plan")

    def test_wrong_setting_must_be_detected_even_if_checks_move(self):
        # The void expands but it always stays strictly inside the smaller
        # opening. Both correct sizes pass yet neither substitution is caught.
        private = {
            "regions": [
                {
                    "id": "core",
                    "expect": "void",
                    "shape": ["z", 15, 10, 0, 6, "=radius/2"],
                },
                {
                    "id": "keep",
                    "expect": "material",
                    "shape": ["box", 0, 0, 0, 3, 3, 6],
                },
            ]
        }
        answers = iter(
            [
                TASK["public"],
                private,
                {"tool": "build", "program": [STOCK, HOLE]},
                {"tool": "submit"},
            ]
        )
        result = invention.generate(
            "fixture", self.root, lambda *_: next(answers), "script", 4
        )
        self.assertEqual(result["status"], "insensitive_gauges")
        self.assertFalse((self.root / "model.step").exists())
        self.assertFalse((self.root / "evidence.json").exists())
        rows = loads((self.root / "parameter-challenges.json").read_bytes())
        self.assertEqual(len(rows[0]["trials"]), 2)

    def test_changed_solid_cannot_count_as_detected(self):
        original = invention.attempt

        def altered(case, root, timeout):
            row = original(case, root, timeout)
            row["step_sha256"] = "wrong"
            return row

        answers = iter(
            [
                TASK["public"],
                TASK["private"],
                {"tool": "build", "program": [STOCK, HOLE]},
                {"tool": "submit"},
            ]
        )
        with patch.object(invention, "attempt", side_effect=altered):
            result = invention.generate(
                "fixture", self.root, lambda *_: next(answers), "script", 4
            )
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())

    def test_public_contract_frozen_before_design_and_all_axes_tested(self):
        public = deepcopy(TASK["public"])
        public["parameters"]["center"] = [15, 17]
        private = deepcopy(TASK["private"])
        for gauge in private["regions"]:
            gauge["shape"][1] = "$center"
        hole = deepcopy(HOLE)
        hole["shape"][1] = "$center"

        def propose(stage, request):
            if stage == "brief":
                return public
            if stage == "checks":
                request["parameters"].clear()
                return private
            self.assertEqual(request["parameters"], public["parameters"])
            self.assertNotIn("secret_witness", json.dumps(request))
            self.assertTrue((self.root / "origin.json").exists())
            private.clear()
            if not request["previous"]:
                return {"tool": "build", "program": [STOCK, hole]}
            return {"tool": "submit"}

        result = invention.generate("a functional part", self.root, propose, "test", 4)
        self.assertEqual(result["status"], "passed_checks")
        contrasts = loads((self.root / "parameter-challenges.json").read_bytes())
        self.assertEqual(len(contrasts), 4)
        self.assertEqual({r["parameter"] for r in contrasts}, {"radius", "center"})
        self.assertTrue(all(row["detected"] for row in contrasts))
        self.assertEqual(
            len(
                history.recover(self.root / "model.step", replay=True)["history"][
                    "tested_settings"
                ]
            ),
            4,
        )
