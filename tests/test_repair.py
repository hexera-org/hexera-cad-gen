import base64
import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import live
from data_gen.cad.repair import settings
from data_gen.cad.session import act, measure, run
from data_gen.cad.shortlist import rank, variables_for
from data_gen.cad.slices import sheet
from data_gen.strict import loads

from .test_language import DISK, HOLES
from .test_language import TASK as CIRCLE
from .test_session import HOLE, STOCK, TASK

BOUNDS = TASK["public"]["bounds"]
BLIND = {**HOLE, "shape": ["z", 16, 10, 1, 7, "$radius"]}
REGIONS = [
    {"id": "pin", "expect": "void", "shape": ["z", 15, 10, 0, 6, "$radius"]},
    {
        "id": "rim",
        "expect": "material",
        "shape": ["ring_z", 15, 10, 0, 6, "$radius", 5],
    },
]
BUILD = {
    "tool": "build",
    "program": [STOCK, BLIND],
    "regions": REGIONS,
    "sections": {"x": 15, "y": 10, "z": 3},
}
FIT = {
    "tool": "fit",
    "regions": REGIONS,
    "variables": [
        {"id": "bore", "slot": 1, "choices": [13, 14, 15, 16, 17]},
        {"id": "bore", "slot": 2, "choices": [8, 9, 10, 11, 12]},
        {"id": "bore", "slot": 3, "choices": [-1, 1, 2]},
        {"id": "bore", "slot": 5, "choices": ["=radius*1.1", "$radius", "=radius*0.9"]},
    ],
}


class RepairTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_localize_fit_and_submit(self):
        root = self.root / "trial"
        actions = iter([BUILD, FIT, {"tool": "submit"}])
        result = run(TASK, root, lambda _: next(actions), "scripted", 3)
        first = loads((root / "turn-1" / "observation.json").read_bytes())
        self.assertEqual(first["status"], "fail")
        self.assertGreater(first["checks"]["region:rim"]["largest_centroid_mm"][0], 15)
        panels = first["sections"]
        self.assertEqual(set(panels), set("xyz"))
        self.assertAlmostEqual(panels["z"]["area_mm2"], 600 - 4 * math.pi)
        self.assertAlmostEqual(panels["y"]["area_mm2"], 160)
        self.assertGreater(panels["z"]["excess_pixels"], 0)
        self.assertGreater(panels["z"]["missing_pixels"], 0)
        self.assertEqual(sheet(panels), (root / "turn-1" / "sections.png").read_bytes())
        repaired = loads((root / "turn-2" / "observation.json").read_bytes())
        self.assertEqual(repaired["screen"]["total"], 225)
        self.assertEqual(repaired["screen"]["scored"], 224)
        self.assertEqual(repaired["status"], "pass")
        self.assertEqual(repaired["selected"], 1)
        revision = loads((root / "revisions.json").read_bytes())["events"][-1]
        self.assertEqual(
            (revision["action"], revision["selected"], revision["parent_turn"]),
            ("fit", 1, 1),
        )
        self.assertEqual(
            revision["program"],
            loads((root / "model.step.json").read_bytes())["history"]["source"][
                "program"
            ],
        )
        self.assertEqual(repaired["trials"][1]["score"], [0, 0, 0])
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(result["checked"], 2)
        self.assertEqual(
            loads((root / "turn-3" / "request.json").read_bytes())["feedback"][
                "restorable_turns"
            ],
            [1, 2],
        )
        for f in (root / "turn-2").rglob("*.json"):
            self.assertNotIn("secret_witness", f.read_text())
        self.assertNotIn(
            "sections", loads((root / "check-0" / "case.json").read_bytes())
        )

    def test_gate_rejects_nominal_only_fix_and_malformed_branch(self):
        bad = {**HOLE, "shape": ["z", 15, 10, -1, 8, "=radius+(radius-2)"]}
        # Nominal matches exactly; at radius 3 this takes required rim material.
        blind = {**BLIND, "shape": ["z", 15, 10, 1, 7, "$radius"]}
        repair = {
            "tool": "repair",
            "regions": REGIONS,
            "patches": [[bad], [{**HOLE, "shape": []}], [blind]],
        }
        chosen, feedback = act(repair, [STOCK, blind], TASK["public"], self.root)
        self.assertEqual(chosen, [STOCK, blind])
        self.assertEqual(feedback["selected"], 0)
        self.assertEqual(
            feedback["trials"][1]["regressions"],
            [{"setting": 1, "gauge": "region:rim"}],
        )
        self.assertEqual(feedback["trials"][2]["source_index"], 1)
        self.assertEqual(feedback["trials"][3]["score"], feedback["trials"][0]["score"])

    def test_pattern_fit_all_eight_edits(self):
        shifted = {**HOLES, "shape": list(HOLES["shape"])}
        shifted["shape"][1] += "+1"
        shifted["shape"][2] += "-1"
        # Agent probes use their own coordinate convention and a small clearance.
        regions = [
            {
                "id": "test_pin",
                "expect": "void",
                "repeat": "$count",
                "shape": [
                    "z",
                    "=pitch*cos(idx/count*360)/2",
                    "=pitch*sin(idx/count*360)/2",
                    0,
                    8,
                    "=diameter/2-0.05",
                ],
            }
        ]
        variables = [
            {
                "id": "ports",
                "slot": i,
                "choices": [
                    HOLES["shape"][i] + f"+({offset})" for offset in range(-2, 3)
                ],
            }
            for i in (1, 2)
        ]
        actions = iter(
            [
                {"tool": "build", "program": [DISK, shifted]},
                {"tool": "fit", "regions": regions, "variables": variables},
                {"tool": "submit"},
            ]
        )
        root = self.root / "circle"
        result = run(CIRCLE, root, lambda _: next(actions), "scripted", 3)
        feedback = loads((root / "turn-2" / "observation.json").read_bytes())
        self.assertEqual(feedback["screen"]["total"], 25)
        self.assertEqual(len(feedback["settings"]), 3)
        self.assertEqual(
            feedback["trials"][0]["score"][0],
            sum(v["count"] for v in feedback["settings"]),
        )
        self.assertEqual(feedback["trials"][feedback["selected"]]["score"], [0, 0, 0])
        self.assertEqual((result["status"], result["checked"]), ("passed_checks", 8))

    def test_rotated_recess_fit_independent_datum(self):
        stock = {**STOCK, "shape": ["box", 0, 0, 0, 40, 32, 10]}
        cut = {"id": "seat", "op": "cut", "shape": ["rotbox", 21, 16, 5, 14, 8, 7, 20]}
        target = ["rotbox", 20, 16, 4, 14, 8, 6, 30]
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "14 x 8 angled seat centered at 20,16, 30 degrees, 6 deep.",
                "bounds": [0, 0, 0, 40, 32, 10],
                "parameters": {},
            },
            "private": {
                "regions": [
                    {
                        "id": "floor",
                        "expect": "material",
                        "shape": ["box", 0, 0, 0, 40, 32, 4],
                    },
                    {"id": "clearance", "expect": "void", "shape": target},
                ],
                "rectangular_pocket": {
                    "center_mm": [20, 16],
                    "floor_z_mm": 4,
                    "angle_deg": 30,
                },
            },
        }
        variables = [
            {"id": "seat", "slot": i, "choices": c}
            for i, c in (
                (1, [18, 19, 20, 21, 22]),
                (3, [4, 5, 6]),
                (7, [10, 20, 30, 40, 50]),
            )
        ]
        regions = [
            {"id": "seat", "expect": "void", "shape": target},
            {
                "id": "keep",
                "expect": "material",
                "shape": ["box", 5, 4, 0, 30, 24, 10],
                "except": [target],
            },
        ]
        actions = iter(
            [
                {"tool": "build", "program": [stock, cut]},
                {"tool": "fit", "regions": regions, "variables": variables},
                {"tool": "submit"},
            ]
        )
        root = self.root / "seat"
        result = run(task, root, lambda _: next(actions), "scripted", 3)
        feedback = loads((root / "turn-2" / "observation.json").read_bytes())
        self.assertEqual(feedback["screen"]["total"], 75)
        self.assertGreater(feedback["trials"][0]["score"][0], 0)
        self.assertEqual(result["status"], "passed_checks")
        checks = loads((root / "check-0" / "report.json").read_bytes())["checks"]
        self.assertEqual(checks["rectangular_pocket"]["status"], "pass")

    def test_held_out_edit_vetoes_perfect_preview(self):
        task = {
            **TASK,
            "public": {**TASK["public"], "parameters": {"radius": [1, 2, 3, 4]}},
        }
        # Farthest-first chooses 1,4,2. This program is wrong only at 3.
        wrong = {
            **HOLE,
            "shape": ["z", 15, 10, -1, 8, "=radius+(radius-1)*(radius-2)*(radius-4)/4"],
        }
        actions = iter(
            [
                BUILD,
                {"tool": "repair", "regions": REGIONS, "patches": [[wrong]]},
                {"tool": "submit"},
            ]
        )
        root = self.root / "heldout"
        result = run(task, root, lambda _: next(actions), "scripted", 3)
        feedback = loads((root / "turn-2" / "observation.json").read_bytes())
        self.assertEqual((feedback["selected"], feedback["status"]), (1, "pass"))
        self.assertEqual((result["status"], result["checked"]), ("rejected", 3))
        self.assertFalse((root / "model.step").exists())

    def test_wire_opt_in_and_numeric_only_default(self):
        _, feedback = act(BUILD, [], TASK["public"], self.root)
        request = {
            "instructions": "CAD",
            "spec": {"bounds": BOUNDS},
            "feedback": feedback,
        }
        text = live._preview_body(request, "test", False)
        self.assertIsInstance(text["input"], str)
        self.assertNotIn('"mask"', text["input"])
        body = live._preview_body(request, "test", True)
        message, image = body["input"][0]["content"]
        self.assertNotIn('"mask"', message["text"])
        self.assertEqual(image["type"], "input_image")
        prefix, encoded = image["image_url"].split(",")
        self.assertEqual(prefix, "data:image/png;base64")
        self.assertEqual(
            base64.b64decode(encoded), (self.root / "sections.png").read_bytes()
        )
        self.assertNotIn("secret_witness", json.dumps(body))

    def test_limits_and_screen_failure(self):
        self.assertEqual(settings({}), [{}])
        self.assertEqual(
            settings({"n": [1, 2, 3, 4, 5]}), [{"n": 1}, {"n": 5}, {"n": 3}]
        )
        for query in (None, {}, {"x": True}, {"y": 20}, {"z": -1}, {"w": 2}):
            with self.assertRaises(ValueError):
                measure([STOCK], BOUNDS, {}, [], self.root, sections=query)
        for variables in (
            [],
            [FIT["variables"][0]] * 2,
            [{**v, "choices": list(range(8))} for v in FIT["variables"]],
        ):
            with self.assertRaises(ValueError):
                variables_for([STOCK, HOLE], variables)
        with patch("data_gen.cad.repair.subprocess.run", side_effect=OSError):
            chosen, row = act(FIT, [STOCK, BLIND], TASK["public"], self.root)
        self.assertTrue(row["screen_failed"])
        self.assertEqual(chosen, [STOCK, BLIND])

    def test_resolved_aliases_do_not_fill_shortlist(self):
        variables = [
            {"id": "bore", "slot": 1, "choices": [15, "=30/2", "=10+5", 14, 17, "=1/0"]}
        ]
        ranking = rank(
            [STOCK, BLIND], variables, BOUNDS, REGIONS, [{"radius": 2}, {"radius": 3}]
        )
        self.assertEqual(
            (ranking["total"], ranking["scored"], ranking["duplicates"]), (6, 3, 2)
        )

    def test_incomplete_baseline_stops_search(self):
        action = {"tool": "repair", "regions": REGIONS, "patches": [[HOLE]]}
        with patch(
            "data_gen.cad.session.measure",
            return_value={"status": "pass", "checks": {}},
        ) as worker:
            chosen, row = act(action, [STOCK, BLIND], TASK["public"], self.root)
        worker.assert_called_once()
        self.assertEqual((row["selected"], row["status"]), (0, "unverified"))
        self.assertEqual(chosen, [STOCK, BLIND])
