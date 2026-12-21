import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen import privacy
from data_gen.cad.language import FeatureError, gauges, lower
from data_gen.cad.session import measure, run
from data_gen.strict import loads

DISK = {"id": "disk", "op": "add", "shape": ["z", 0, 0, 0, 8, 40]}
HOLES = {
    "id": "ports",
    "op": "cut",
    "repeat": "$count",
    "shape": [
        "z",
        "=pitch/2*cos(360/count*idx)",
        "=pitch/2*sin(360/count*idx)",
        -1,
        10,
        "=diameter/2",
    ],
}
BOUNDS = [-40, -40, 0, 40, 40, 8]
TASK = {
    "schema": "data-gen/task/1",
    "public": {
        "brief": "Drill count equally spaced through holes of given diameter, starting on positive X. Pitch is the circle diameter. Keep the central 24 mm hub intact.",
        "bounds": BOUNDS,
        "parameters": {"pitch": [40, 50], "diameter": [4, 6], "count": [4, 6]},
    },
    "private": {
        "regions": [
            {"id": "hub", "expect": "material", "shape": ["z", 0, 0, 0, 8, 12]},
            {
                "id": "private_pin",
                "expect": "void",
                "shape": ["z", "=0.5*pitch", 0, 0, 8, "=0.5*diameter"],
            },
            {
                "id": "private_land",
                "expect": "material",
                "shape": ["ring_z", "=0.5*pitch", 0, 0, 8, "=0.5*diameter", 4],
            },
        ]
    },
}


class LanguageTests(unittest.TestCase):
    def test_compound_edits(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "trial"
            actions = iter(
                [
                    {
                        "tool": "build",
                        "program": [DISK, HOLES],
                        "faces": {"kind": "Cylinder"},
                    },
                    {"tool": "submit"},
                ]
            )
            result = run(TASK, root, lambda _: next(actions), "test")
            self.assertEqual(result["status"], "passed_checks")
            self.assertEqual(result["checked"], 8)
            self.assertEqual(
                loads((root / "submission.json").read_bytes())["program"], [DISK, HOLES]
            )
            for i in range(8):
                case = root / f"check-{i}"
                values = loads((case / "case.json").read_bytes())["values"]
                facts = loads((case / "report.json").read_bytes())["facts"]
                count = values["count"]
                radius = values["diameter"] / 2
                self.assertAlmostEqual(
                    facts["volume_mm3"],
                    8 * math.pi * (1600 - count * radius**2),
                    places=5,
                )
                self.assertEqual(facts["boundary_euler"], 2 - 2 * count)
                # Independent check of actual pitch via polar moment about the centre.
                expected = (
                    8
                    * math.pi
                    * (
                        40**4 / 2
                        - count
                        * radius**2
                        * (radius**2 / 2 + (values["pitch"] / 2) ** 2)
                    )
                )
                self.assertAlmostEqual(facts["inertia_mm5"][8], expected, delta=0.001)

    def test_wrong_pitch_preserves_volume_but_fails_after_edit(self):
        # Correct only at nominal pitch. Other settings move every port radially.
        wrong = {
            **HOLES,
            "shape": [
                v.replace("pitch/2", "(pitch/2+(pitch-40)/10)")
                if isinstance(v, str)
                else v
                for v in HOLES["shape"]
            ],
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "trial"
            actions = iter(
                [{"tool": "build", "program": [DISK, wrong]}, {"tool": "submit"}]
            )
            result = run(TASK, root, lambda _: next(actions), "test")
            self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["checked"], 5)
            report = loads((root / "check-4" / "report.json").read_bytes())
            self.assertEqual(report["checks"]["region:private_pin"]["status"], "fail")
            self.assertAlmostEqual(
                report["facts"]["volume_mm3"], 8 * math.pi * (1600 - 16), places=5
            )
            self.assertNotIn(
                "private_pin", (root / "turn-2" / "request.json").read_text()
            )
            self.assertFalse((root / "model.step").exists())

    def test_rollback_and_diagnostics(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "trial"
            actions = iter(
                [
                    {"tool": "build", "program": [DISK, HOLES]},
                    {"tool": "edit", "steps": [{**HOLES, "repeat": "=1/0"}]},
                    {
                        "tool": "edit",
                        "steps": [{**HOLES, "shape": ["z", 0, 0, -1, 10, 3]}],
                    },
                    {
                        "tool": "restore",
                        "turn": 1,
                        "faces": {
                            "kind": "Cylinder",
                            "near": [20, 0, 4],
                            "within": 0.1,
                        },
                    },
                    {"tool": "submit"},
                ]
            )
            result = run(TASK, root, lambda _: next(actions), "test")
            self.assertEqual(result["status"], "passed_checks")

            def feedback(n):
                return loads((root / f"turn-{n}" / "request.json").read_bytes())[
                    "feedback"
                ]

            self.assertEqual(feedback(3)["source_index"], 1)
            self.assertEqual(feedback(4)["status"], "fail")
            self.assertEqual(feedback(5)["restorable_turns"], [1, 3])
            self.assertEqual(feedback(5)["source_indices"], [0, 1, 1, 1, 1])
            page = feedback(5)["face_page"]
            self.assertEqual(page["total"], 1)
            self.assertAlmostEqual(
                page["by_surface"]["Cylinder"][0]["area_mm2"], 32 * math.pi
            )

    def test_reject_unsafe_or_ambiguous_programs(self):
        for value in [
            "=foo(1)",
            "=idx",
            "=x.__class__",
            "=2**4",
            "=1/0",
            "=10001",
            "=360*28/63",
            "=1e999",
            "=True",
            "=1+2" * 60,
            "=1//2",
            "=__import__(x)",
        ]:
            with self.subTest(value=value), self.assertRaises(FeatureError):
                lower([{**DISK, "shape": ["z", 0, 0, 0, 8, value]}], {})
        for count in [True, 0, 64, 1.2, -2, "=1+1", "$missing", None]:
            with self.assertRaises(FeatureError):
                lower([DISK, {**DISK, "id": "other", "repeat": count}], {})
        with self.assertRaises(FeatureError):
            lower([{**DISK, "repeat": 2}, {**DISK, "id": "disk_0"}], {})

    def test_expansion_boundary_and_gauge_exclusions(self):
        steps, sources = lower(
            [DISK, {**HOLES, "repeat": 63}], {"pitch": 40, "diameter": 4, "count": 63}
        )
        self.assertEqual(len(steps), 64)
        self.assertEqual(sources, [0] + [1] * 63)
        self.assertEqual(steps[-1]["id"], "ports_62")
        with self.assertRaises(FeatureError):
            lower([{**DISK, "repeat": 1}], {"idx": 0})
        region = {
            "id": "rim",
            "expect": "material",
            "shape": DISK["shape"],
            "except": [["z", 0, 0, 0, 8, "=diameter/2"]],
        }
        self.assertEqual(gauges([region], {"diameter": 6})[0]["except"][0][-1], 3)
        self.assertEqual(region["except"][0][-1], "=diameter/2")
        for expr in ("=idx", "=1/0", "=sin("):
            with self.assertRaises(ValueError):
                gauges([{**region, "except": [["z", 0, 0, 0, 8, expr]]}], {})

    def test_invalid_restore_and_face_queries_preserve_revision(self):
        actions = iter(
            [
                {"tool": "build", "program": [DISK, HOLES]},
                {"tool": "restore", "turn": True},
                {"tool": "restore", "turn": 2},
                {"tool": "inspect", "faces": None},
                {"tool": "inspect", "faces": {"near": [0, 0, 0]}},
                {"tool": "inspect", "faces": {"offset": False}},
                {"tool": "inspect", "faces": {"kind": "unknown"}},
                {"tool": "submit"},
            ]
        )

        def agent(req):
            if len(req["feedback"]["history"]) >= 2:
                self.assertTrue(req["feedback"]["invalid_action"])
                self.assertEqual(req["feedback"]["restorable_turns"], [1])
                self.assertEqual(req["previous"], [DISK, HOLES])
            return next(actions)

        with TemporaryDirectory() as tmp:
            result = run(TASK, Path(tmp) / "trial", agent, "test", 8)
            self.assertEqual(result["status"], "passed_checks")

    def test_formula_privacy(self):
        privacy.check_payload([DISK, HOLES])
        for value in (
            "=/tmp/file",
            "=x/home/user",
            "=x /private/file",
            "=%2Ftmp%2Ffile",
        ):
            with self.assertRaises(privacy.Halt):
                privacy.check_payload({"shape": ["z", 0, 0, 0, 8, value]})

    def test_linear_pattern_and_paging(self):
        with TemporaryDirectory() as tmp:
            row = {
                "id": "row",
                "op": "cut",
                "repeat": 14,
                "shape": ["z", "=-32.5+idx*5", 0, -1, 10, 1],
            }
            result = measure(
                [DISK, row],
                BOUNDS,
                {},
                [],
                Path(tmp),
                {"kind": "Cylinder", "offset": 12},
            )
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["face_page"]["total"], 15)
            self.assertEqual(len(result["face_page"]["by_surface"]["Cylinder"]), 3)
