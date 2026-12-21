import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad.session import run
from data_gen.isolation import ROOT
from data_gen.strict import key, loads

STOCK = {"id": "blank", "op": "add", "shape": ["box", 0, 0, 0, 30, 20, 6]}
HOLE = {"id": "bore", "op": "cut", "shape": ["z", 15, 10, -1, 8, "$radius"]}
TASK = {
    "schema": "data-gen/task/1",
    "public": {
        "brief": "Plate with a centered through bore driven by radius.",
        "parameters": {"radius": [2, 3]},
        "bounds": [0, 0, 0, 30, 20, 6],
    },
    "private": {
        "regions": [
            {
                "id": "secret_witness",
                "expect": "void",
                "shape": ["z", 15, 10, 0, 6, "$radius"],
            },
            {
                "id": "keep",
                "expect": "material",
                "shape": ["ring_z", 15, 10, 0, 6, "$radius", 6],
            },
        ]
    },
}


class SessionTests(unittest.TestCase):
    def test_inspect_edit_and_submit(self):
        calls = []

        def agent(req):
            self.assertNotIn("secret_witness", json.dumps(req))
            self.assertEqual(set(req["spec"]), {"bounds"})
            calls.append(req)
            if len(calls) == 1:
                return {"tool": "build", "program": [STOCK]}
            if len(calls) == 2:
                self.assertEqual(req["feedback"]["status"], "pass")
                return {
                    "tool": "inspect",
                    "regions": [
                        {"id": "pin", "shape": ["z", 15, 10, 0, 6, 1], "expect": "void"}
                    ],
                }
            if len(calls) == 3:
                self.assertGreater(
                    req["feedback"]["checks"]["region:pin"]["violation_mm3"], 18
                )
                return {"tool": "edit", "steps": [HOLE], "values": {"radius": 3}}
            self.assertLess(req["feedback"]["delta_mm3"][1], -169)
            return {"tool": "submit"}

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            result = run(TASK, root, agent, "offline")
            self.assertEqual(result["status"], "passed_checks")
            self.assertEqual(result["checked"], 2)
            self.assertEqual(result["evaluation_id"], key(TASK))
            self.assertTrue((root / "model.step").is_file())
            self.assertEqual(len(calls), 4)
            self.assertFalse(result["qualified_parent"])

    def test_no_private_feedback(self):
        misplaced = {**HOLE, "shape": ["z", 16, 10, -1, 8, "$radius"]}
        actions = iter(
            [{"tool": "build", "program": [STOCK, misplaced]}, {"tool": "submit"}]
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "session"
            result = run(TASK, root, lambda _: next(actions), "offline")
            self.assertEqual(result["status"], "rejected")
            self.assertFalse((root / "model.step").exists())
            self.assertEqual(
                loads((root / "turn-1" / "observation.json").read_bytes())["status"],
                "pass",
            )

    def test_open_design_space(self):
        clipped = {
            "id": "plate",
            "op": "add",
            "shape": [
                "profile",
                0,
                0,
                0,
                6,
                8,
                3,
                0,
                27,
                0,
                30,
                3,
                30,
                17,
                27,
                20,
                3,
                20,
                0,
                17,
                0,
                3,
            ],
        }
        hashes = set()
        with TemporaryDirectory() as tmp:
            for stock in (STOCK, clipped):
                actions = iter(
                    [{"tool": "build", "program": [stock, HOLE]}, {"tool": "submit"}]
                )
                result = run(
                    TASK,
                    Path(tmp) / stock["id"],
                    lambda _, seq=actions: next(seq),
                    "offline",
                )
                self.assertEqual(result["status"], "passed_checks")
                hashes.add(result["step_sha256"])
            self.assertEqual(len(hashes), 2)

    def test_unused_parameter(self):
        actions = iter([{"tool": "build", "program": [STOCK]}, {"tool": "submit"}])
        with TemporaryDirectory() as tmp:
            result = run(
                TASK, Path(tmp) / "session", lambda _: next(actions), "offline"
            )
            self.assertEqual(result["status"], "invalid_submission")

    def test_accounting(self):
        with TemporaryDirectory() as tmp:

            def timeout(_):
                raise subprocess.TimeoutExpired("test", 1)

            for status, agent, count in [
                ("exhausted", lambda _: {"tool": "submit", "private": {}}, 2),
                ("adapter_error", timeout, 1),
            ]:
                root = Path(tmp) / status
                run(TASK, root, agent, "offline", 2)
                row = loads((root / "result.json").read_bytes())
                self.assertEqual((row["status"], row["turns"]), (status, count))

    def test_real_adapter_cannot_read_task(self):
        with TemporaryDirectory() as tmp:
            task = Path(tmp) / "task.json"
            task.write_text(json.dumps(TASK))
            code = f"""import json, sys, os
r=json.load(sys.stdin)
assert not os.path.exists({str(task)!r})
assert 'secret_witness' not in str(r)
print(json.dumps({{'tool':'submit'}} if r['previous'] else {{'tool':'build','program':{[STOCK, HOLE]!r}}}))"""
            out = subprocess.check_output(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "ops.cli",
                    "cad-session",
                    str(task),
                    str(Path(tmp) / "run"),
                    "--author",
                    "test",
                    "--command",
                    sys.executable,
                    "-c",
                    code,
                ],
                cwd=ROOT,
            )
            self.assertEqual(loads(out)["status"], "passed_checks")
