import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import exchange
from data_gen.cad.session import evaluate, measure, run, validate
from data_gen.run import attempt
from data_gen.strict import key, loads

from .test_language import DISK, HOLES
from .test_language import TASK as PATTERN
from .test_session import HOLE, STOCK, TASK

BOUNDS = [0, 0, 0, 30, 20, 6]
PLATE = ["box", 0, 0, 0, 30, 20, 6]
BORE = {
    "id": "pin",
    "shape": ["z", 15, 10, 0, 6, 2],
    "center_tolerance_mm": 0.02,
    "diameter_tolerance_mm": 0.01,
}


def features(*shapes):
    return [
        {"id": f"feature_{i}", "op": "cut" if i else "add", "shape": shape}
        for i, shape in enumerate(shapes)
    ]


def probe(shapes, bounds=BOUNDS, **queries):
    with TemporaryDirectory() as tmp:
        return measure(features(*shapes), bounds, {}, [], Path(tmp), **queries)


class EvidenceTests(unittest.TestCase):
    def test_incomplete_mismatched_or_changed_evidence_stops_release(self):
        grid, spec = validate(TASK)
        for fault in ("gauge", "case", "trace", "comparison", "step", "replay"):
            with self.subTest(fault=fault), TemporaryDirectory() as tmp:
                root = Path(tmp)

                def inject(case, directory, timeout, defect=fault):
                    row = attempt(case, directory, timeout)
                    if defect == "gauge":
                        del row["checks"]["region:secret_witness"]
                    elif defect == "case":
                        row["case_id"] = "wrong"
                    elif defect == "trace":
                        row["trace"].pop()
                    elif defect == "comparison":
                        row["crosscheck"]["checked"] += 1
                    elif defect == "step" or (
                        defect == "replay" and case["id"] == "nominal-replay"
                    ):
                        with (directory / case["id"] / "part.step").open("ab") as f:
                            f.write(b"unexpected")
                    return row

                with patch("data_gen.cad.session.attempt", side_effect=inject):
                    result = evaluate([STOCK, HOLE], grid, spec, root)
                self.assertEqual(result["status"], "unverified")
                self.assertFalse((root / "model.step").exists())
                self.assertFalse((root / "evidence.json").exists())

    def test_release_binds_all_parameter_settings(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            grid, spec = validate(TASK)
            result = evaluate([STOCK, HOLE], grid, spec, root)
            self.assertTrue(result["nominal_replayed"])
            evidence = loads((root / "evidence.json").read_bytes())
            self.assertEqual(result["evidence_id"], key(evidence))
            self.assertEqual([r["values"] for r in evidence["grid"]], grid)
            self.assertFalse(evidence["manufacturing_qualified"])


class WallTests(unittest.TestCase):
    def test_annular_floor_off_center_and_narrow(self):
        for t in (0.04, 0.35, 0.5):
            with self.subTest(thickness=t):
                row = probe([PLATE, ["ring_z", 14, 11, t, 8, 5.9, 6]])
                self.assertEqual(row["status"], "fail" if t < 0.5 else "pass")
                if t < 0.5:
                    self.assertAlmostEqual(
                        row["checks"]["thin_planar_web"]["measured_mm"], t
                    )

    def test_stricter_limit_cannot_be_weakened(self):
        shapes = [PLATE, ["z", 2.6, 10, -1, 8, 2]]
        self.assertEqual(probe(shapes, minimum_web_mm=0.75)["status"], "fail")
        for value in (True, 0.49, None, "1"):
            with self.assertRaises(ValueError):
                probe(shapes, minimum_web_mm=value)

    def test_archived_thin_wall_studies_are_withheld(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(
                exchange,
                "BRIEFS",
                {k: exchange.BRIEFS[k] for k in ("bleed", "return_line", "guide")},
            ),
        ):
            root = Path(tmp) / "library"
            summary = exchange.library(root)
            self.assertEqual(list(summary["parents"]), ["guide"])
            self.assertFalse(summary["complete_population"])
            self.assertEqual(
                (summary["tested_grid_cases"], summary["grid_cases"]), (16, 6)
            )
            for name, radii in [
                ("bleed", [2.7, 2.9, 2.99, 3]),
                ("return_line", [1.8, 2]),
            ]:
                self.assertFalse((root / name).exists())
                failures = summary["withheld"][name]
                self.assertEqual(len(failures), len(radii))
                for r, row in zip(radii, failures, strict=True):
                    remaining = (
                        20 - math.hypot(7.688454, 15.105965)
                        if name == "bleed"
                        else 8 - math.hypot(4.11057, 4.232401)
                    )
                    self.assertAlmostEqual(
                        row["checks"]["wall_screen"]["measured_mm"], remaining - r
                    )

    def test_wall_and_gap_threshold_sweep(self):
        a = math.radians(29)
        for thickness in (0.05, 0.25, 0.499, 0.5, 0.6):
            t = thickness
            x = 5 * math.cos(a) + t / 2 * math.sin(a)
            y = 5 * math.sin(a) + t / 2 * math.cos(a)
            for label, shapes, bounds in [
                ("side", [PLATE, ["z", 2 + t, 10, -1, 8, 2]], BOUNDS),
                (
                    "bores",
                    [
                        PLATE,
                        ["z", 10, 10, -1, 8, 2],
                        [
                            "z",
                            10 + (4 + t) * math.cos(a),
                            10 + (4 + t) * math.sin(a),
                            -1,
                            8,
                            2,
                        ],
                    ],
                    BOUNDS,
                ),
                (
                    "tube",
                    [["ring_z", 0, 0, 0, 6, 10 - t, 10]],
                    [-10, -10, 0, 10, 10, 6],
                ),
                ("tilted", [["rotbox", 0, 0, 0, 10, t, 6, 29]], [-x, -y, 0, x, y, 6]),
                ("floor", [PLATE, ["box", 3, 3, t, 24, 14, 8]], BOUNDS),
                ("air", [PLATE, ["box", 10, 2, -1, t, 16, 8]], BOUNDS),
            ]:
                with self.subTest(case=label, thickness=t):
                    row = probe(shapes, bounds)
                    bad = t < 0.5 and label != "air"
                    self.assertEqual(row["status"], "fail" if bad else "pass")
                    name = (
                        "thin_planar_web"
                        if bad and label in ("floor", "tilted")
                        else "wall_screen"
                    )
                    evidence = row["checks"][name]
                    self.assertEqual(evidence["status"], row["status"])
                    if bad:
                        self.assertAlmostEqual(evidence["measured_mm"], t)
                        self.assertAlmostEqual(
                            math.dist(evidence["from_mm"], evidence["to_mm"]), t
                        )


class BoreTests(unittest.TestCase):
    def test_all_axes_and_reverse_tool(self):
        for axis, point, vector, length in [
            ("x", [0, 10, 3], [30, 0, 0], 30),
            ("y", [15, 0, 3], [0, 20, 0], 20),
            ("z", [15, 10, 0], [0, 0, 6], 6),
        ]:
            with self.subTest(axis=axis):
                end = [p + d for p, d in zip(point, vector, strict=True)]
                shape = ["cylinder", *end, *[-d for d in vector], 1]
                request = {**BORE, "shape": [axis, *point, length, 1]}
                self.assertEqual(
                    probe([PLATE, shape], through_bores=[request])["status"], "pass"
                )

    def test_diameter_position_and_boundary(self):
        for offset, radius, ok in [
            (0, 2, True),
            (0.02, 2.005, True),
            (0.021, 2, False),
            (0, 1.994, False),
            (0, 2.006, False),
        ]:
            with self.subTest(offset=offset, radius=radius):
                row = probe(
                    [PLATE, ["z", 15 + offset, 10, -1, 8, radius]],
                    through_bores=[BORE],
                    faces={"kind": "Cylinder"},
                )
                self.assertEqual(
                    row["checks"]["bore:pin"]["status"], "pass" if ok else "fail"
                )
                cylinder = row["face_page"]["by_surface"]["Cylinder"][0]
                self.assertTrue(cylinder["inward"])
                self.assertAlmostEqual(cylinder["diameter_mm"], 2 * radius)

    def test_interrupted_blind_counterbored_and_extra(self):
        through = ["z", 15, 10, -1, 8, 2]
        for tools in [
            [["z", 15, 10, 1, 8, 2]],
            [through, ["z", 15, 10, 4, 3, 3]],
            [through, ["z", 7, 10, -1, 8, 1]],
            [through, ["x", -1, 10, 3, 32, 0.8]],
        ]:
            with self.subTest(tools=tools):
                row = probe([PLATE, *tools], through_bores=[BORE])
                self.assertEqual(row["status"], "fail")
                self.assertEqual(row["checks"]["bore_count:z"]["status"], "fail")

    def test_private_pattern_metrology(self):
        pin = {
            **BORE,
            "id": "secret_axis",
            "repeat": "$count",
            "shape": [
                "z",
                "=cos(idx/count*360)*pitch/2",
                "=sin(idx/count*360)*pitch/2",
                0,
                8,
                "=diameter/2",
            ],
        }
        task = {
            **PATTERN,
            "private": {
                "regions": PATTERN["private"]["regions"][:1],
                "through_bores": [pin],
            },
        }
        wrong = {**HOLES, "shape": [*HOLES["shape"][:-1], "=diameter/2+0.02"]}
        with TemporaryDirectory() as tmp:
            for name, holes in [("good", HOLES), ("wrong", wrong)]:
                root = Path(tmp) / name
                actions = iter(
                    [{"tool": "build", "program": [DISK, holes]}, {"tool": "submit"}]
                )
                result = run(
                    task, root, lambda _, seq=actions: next(seq), "geometry", 2
                )
                self.assertEqual(
                    result["status"], "passed_checks" if name == "good" else "rejected"
                )
                self.assertNotIn(
                    "secret_axis", (root / "turn-2" / "request.json").read_text()
                )
                self.assertEqual((root / "model.step").exists(), name == "good")
                checks = loads((root / "check-0" / "report.json").read_bytes())[
                    "checks"
                ]
                self.assertEqual(checks["region:hub"]["status"], "pass")
                if name == "good":
                    self.assertEqual(result["checked"], 8)
                    self.assertAlmostEqual(
                        checks["bore:secret_axis_0"]["diameter_mm"], 4
                    )

    def test_invalid_contract_rejected_before_dispatch(self):
        for items in [[], [BORE], [{**BORE, "center_tolerance_mm": True}], [None]]:
            task = {
                **PATTERN,
                "private": {**PATTERN["private"], "through_bores": items},
            }
            with self.assertRaises(ValueError):
                validate(task)
