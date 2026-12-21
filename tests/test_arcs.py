import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen import arcs, sketch
from data_gen.cad import attachment, brep, constraints, history, session, shortlist
from data_gen.cad.language import FeatureError, lower
from data_gen.isolation import ROOT
from data_gen.local import margin
from data_gen.program import resolve
from data_gen.run import attempt
from data_gen.strict import loads

PROBE = loads((ROOT / "examples/arc-slot.json").read_bytes())
STOCK, SLOT = PROBE["program"]
VALUES = PROBE["values"]
HEADER = ["arcprofile", 0, 0, 0, 3]
SQUARE = [4, -10, -10, 0, 10, -10, 0, 10, 10, 0, -10, 10, 0]
Q = math.sqrt(2) - 1


def hole(x, y, r):
    return [4, x + r, y, -Q, x, y - r, -Q, x - r, y, -Q, x, y + r, -Q]


class ArcTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_radius_repair_protected_edits_and_replay(self):
        task = {
            "schema": "data-gen/task/1",
            "public": {
                "brief": "Centered rounded slot through Z in plate",
                "bounds": PROBE["bounds"],
                "parameters": {"pitch": [18, 22], "radius": [4, 5]},
            },
            "private": {
                "regions": PROBE["regions"],
                "required_arcs": [
                    {
                        "id": "hidden_left",
                        "repeat": 2,
                        "shape": [
                            "arc",
                            "=24-pitch/2",
                            15,
                            "=8*idx",
                            0,
                            0,
                            -1,
                            "=24-pitch/2-radius",
                            15,
                            "=8*idx",
                            180,
                        ],
                    }
                ],
                "topology": {"handles": 1, "cavities": 0},
                "openings": {"zmin": 1, "zmax": 1},
                "edit_scopes": {
                    "pitch": {
                        "windows": [
                            ["box", 7, 9, -1, 9, 12, 10],
                            ["box", 32, 9, -1, 9, 12, 10],
                        ],
                        "mode": "remove",
                        "minimum_change_mm3": 200,
                    }
                },
            },
        }
        wrong = deepcopy(SLOT)
        wrong["constraints"][4][3] = "=radius-1"
        actions = iter(
            [
                {"tool": "build", "program": [STOCK, wrong]},
                {
                    "tool": "fit",
                    "regions": PROBE["regions"],
                    "variables": [
                        {
                            "id": "slot",
                            "constraint": 4,
                            "slot": 3,
                            "choices": ["=radius-1", "$radius", "=radius+1"],
                        }
                    ],
                },
                {"tool": "submit"},
            ]
        )
        root = self.root / "trial"
        result = session.run(task, root, lambda _: next(actions), "offline", 3)
        self.assertEqual((result["status"], result["checked"]), ("passed_checks", 4))
        record = history.recover(root / "model.step", replay=True)["history"]
        self.assertNotIn("hidden_left", str(record))
        self.assertNotIn("hidden_left", (root / "turn-3/request.json").read_text())
        self.assertEqual(record["source"]["program"], PROBE["program"])
        node = record["construction_graph"][1]
        self.assertEqual(node["parameters"], ["pitch", "radius"])
        self.assertEqual([row["rank"] for row in node["solutions"]], [8] * 4)
        for row in record["tested_settings"]:
            v = row["values"]
            self.assertAlmostEqual(
                row["volume_mm3"],
                8
                * (48 * 30 - 2 * v["pitch"] * v["radius"] - math.pi * v["radius"] ** 2),
            )
        diffs = loads((root / "edit-checks.json").read_bytes())
        self.assertEqual(len(diffs), 2)
        for diff in diffs:
            self.assertAlmostEqual(
                diff["removed"]["volume_mm3"],
                64 * record["tested_settings"][diff["to_case"]]["values"]["radius"],
            )
            self.assertEqual(diff["outside_mm3"], 0)
        circles = [
            e["circle"] for e in record["brep"]["edges"] if e["curve"] == "Circle"
        ]
        self.assertEqual(len(circles), 4)
        self.assertEqual({round(c["center_mm"][0]) for c in circles}, {15, 33})
        for c in circles:
            self.assertAlmostEqual(c["radius_mm"], 4)
            self.assertAlmostEqual(c["sweep_deg"], 180)
        for field, value in (
            ("radius_mm", 3),
            ("axis", [0, 1, 0]),
            ("midpoint_mm", [15, 15, 0]),
            ("sweep_deg", 90),
        ):
            bad = deepcopy(record)
            edge = next(e for e in bad["brep"]["edges"] if "circle" in e)
            edge["circle"][field] = value
            with self.assertRaisesRegex(ValueError, "circular"):
                attachment.validate(bad)

    def test_independent_rim_requirement_and_query(self):
        target = ["arc", 15, 15, 8, 0, 0, 1, 11, 15, 8, 180]
        regions = [
            {"id": "core", "expect": "void", "shape": ["box", 18, 14, 0, 10, 2, 8]}
        ]
        required = {"id": "rim", "shape": target}
        spec = {
            "bounds": PROBE["bounds"],
            "regions": regions,
            "required_arcs": [required],
        }
        faceted = {
            "id": "polygon",
            "op": "cut",
            "shape": [
                "profile",
                24,
                15,
                -1,
                10,
                6,
                -9,
                -4,
                9,
                -4,
                13,
                0,
                9,
                4,
                -9,
                4,
                -13,
                0,
            ],
        }
        for index, (feature, requirement, status) in enumerate(
            [
                (SLOT, [required], "pass"),
                (SLOT, [required, {**required, "id": "duplicate"}], "fail"),
                (faceted, [required], "fail"),
                (SLOT, [{**required, "shape": [*target[:7], 19, 15, 8, 180]}], "fail"),
            ]
        ):
            spec["required_arcs"] = requirement
            case = {
                "id": str(index),
                "values": VALUES,
                "steps": lower([STOCK, feature], VALUES)[0],
                **session._case_spec(spec, VALUES),
            }
            row = attempt(case, self.root, 30)
            self.assertEqual(row["checks"]["region:core"]["status"], "pass")
            self.assertEqual(row["status"], status)
            if status == "pass":
                session._confirmed(case, row, self.root)
                row["checks"]["required_arcs"]["matches"][0]["radius_mm"] = 3
                with self.assertRaisesRegex(ValueError, "arc measurement"):
                    session._confirmed(case, row, self.root)
        page = session.measure(**PROBE, root=self.root)["arc_page"]
        self.assertEqual(page["total"], 2)
        self.assertAlmostEqual(page["arcs"][0]["midpoint_mm"][0], 11)
        for bad in (
            [],
            [{"id": "wrong", "shape": [*target[:-1], 360]}],
            [{"id": "wrong", "shape": [*target[:7], 11, 15, 4, 180]}],
        ):
            with self.assertRaises(ValueError):
                brep.arc_contract(bad, VALUES)

    def test_exact_membership_including_virtual_chords(self):
        s = lower([STOCK, SLOT], VALUES)[0][1]["shape"]
        points = np.mgrid[-15:15.01:0.125, -6:6.01:0.125].reshape(2, -1).T
        expected = 4 - np.hypot(np.maximum(0, abs(points[:, 0]) - 9), points[:, 1])
        xyz = np.column_stack((points + [24, 15], np.full(len(points), 4)))
        np.testing.assert_allclose(margin(xyz, s), expected, atol=1e-10)
        np.testing.assert_allclose(
            margin(xyz.reshape(-1, 1, 3), s), expected[:, None], atol=1e-10
        )
        concave = [
            *HEADER,
            6,
            -10,
            -10,
            0,
            10,
            -10,
            0,
            10,
            10,
            0,
            4,
            10,
            -1,
            -4,
            10,
            0,
            -10,
            10,
            0,
        ]
        self.assertLess(margin(np.array([0, 8, 1]), concave), 0)
        self.assertGreater(margin(np.array([0, 5, 1]), concave), 0)
        row = session.measure(
            [{"id": "notch", "op": "add", "shape": concave}],
            [-10, -10, 0, 10, 10, 3],
            {},
            [],
            self.root,
        )
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(row["facts"]["volume_mm3"], 3 * (400 - 8 * math.pi))

    def test_cw_holes_and_curved_gauges(self):
        shape = [*HEADER, *SQUARE, *hole(-4, 0, 3), *hole(4, 0, 2)]
        fixture = {"id": "solid", "expect": "material", "shape": shape}
        gauges = [
            fixture,
            {"id": "hole", "expect": "void", "shape": ["z", -4, 0, 0, 3, 3]},
        ]
        row = session.measure(
            [{"id": "block", "op": "add", "shape": shape}],
            [-10, -10, 0, 10, 10, 3],
            {},
            gauges,
            self.root,
        )
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["facts"]["boundary_euler"], -2)
        self.assertAlmostEqual(row["facts"]["volume_mm3"], 3 * (400 - 13 * math.pi))
        # Horizontal and diagonal chord points are not circular boundaries.
        for p in ([-4, 0, 1], [-2.5, 1.5, 1], [5, 1, 1]):
            self.assertLess(margin(np.array(p), shape), 0)

    def test_arbitrary_plane_and_negative_normal(self):
        shape = [
            "arcprofile3d",
            0,
            3,
            0,
            6,
            0,
            -1,
            0,
            1,
            2,
            0,
            4,
            -5,
            -2,
            0,
            5,
            -2,
            1,
            5,
            2,
            0,
            -5,
            2,
            1,
        ]
        row = session.measure(
            [{"id": "rail", "op": "add", "shape": shape}],
            [-7, -3, -2, 7, 3, 2],
            {},
            [],
            self.root,
            sections={"y": 0},
        )
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(row["sections"]["y"]["area_mm2"], 40 + 4 * math.pi)
        for p, n in sketch.interfaces(shape):
            signs = margin(np.array([p + 0.0001 * n, p - 0.0001 * n]), shape)
            self.assertLess(signs[0] * signs[1], 0)

    def test_reject_crossings_even_when_chords_are_simple(self):
        # Arc vs opposite line; arc vs arc; second intersection of
        # adjacent features; overlapping holes; near-tangency at interior.
        for contour in (
            [4, 0, 0, 0, 10, 0, 0, 10, 4, -1, 0, 4, 0],
            [4, 0, 0, -0.6, 10, 0, 0, 10, 5, -0.6, 0, 5, 0],
            [4, 0, 0, 1, 4, 0, 0, 0, -3, 0, 0, 5, 0],
            [*SQUARE, *hole(-2, 0, 3), *hole(2, 0, 3)],
            [*SQUARE, *hole(0, 0, 3), *hole(0, 0, 2)],
            [*SQUARE, *hole(14, 0, 2)],
            [4, 0, 0, 0, 10, 0, 0, 10, 5.0005, -1, 0, 5.0005, 0],
            [*SQUARE, *hole(0, 0, 1), *hole(1.4143, 1.4143, 1)],
        ):
            with self.subTest(contour=contour), self.assertRaises(ValueError):
                resolve([*HEADER, *contour], {})

    def test_invalid_curves_and_references(self):
        shallow = {"id": "shallow", "op": "add", "shape": [*HEADER, *SQUARE[:-1], 1e-5]}
        with self.assertRaisesRegex(
            FeatureError, "arc_sagitta_below_0_001_mm"
        ) as error:
            lower([shallow], {})
        self.assertEqual(error.exception.details["operation_index"], 0)
        for invalid in (0, 1.01, True, 1e-7, -2):
            with self.assertRaises(ValueError):
                resolve([*HEADER, *SQUARE[:-1], invalid], {})
        for rule in (
            ["radius", 0, 1, 4],
            ["radius", 2, 1, 4],
            ["smooth", 1, 0, 3],
            ["smooth", 0, 1, 3],
            ["radius", 1, 2, 0],
        ):
            with self.subTest(rule=rule), self.assertRaises(FeatureError):
                lower([STOCK, {**SLOT, "constraints": [rule]}], VALUES)
        with self.assertRaises(ValueError):
            shortlist.variables_for(
                [STOCK, SLOT], [{"id": "slot", "slot": 8, "choices": [0, 1]}]
            )
        reverse = deepcopy(SLOT)
        reverse["shape"][11] = -1
        with self.assertRaisesRegex(FeatureError, "reversed_tangent"):
            lower([STOCK, reverse], VALUES)

    def test_arc_jacobian_and_tangent_branches(self):
        shape = [*HEADER, 4, 0, 0, 0, 8, 0, Q, 10, 2, Q, 8, 4, 0]
        loops = sketch.loops(shape)
        rules = constraints._parse(
            [["smooth", 0, 1, 2], ["smooth", 1, 2, 3], ["radius", 1, 2, 2]], 4, float
        )
        constraints._arc_rules(shape, loops, rules)
        basis = np.eye(8).reshape(4, 2, 8)
        pts = loops[0]
        residual, jac, _ = constraints._system(pts, basis, rules)
        np.testing.assert_allclose(residual, 0, atol=1e-12)
        for k in range(8):
            delta = basis[:, :, k] * 1e-5
            a, b = (
                constraints._system(pts + sign * delta, basis, rules)[0]
                for sign in (-1, 1)
            )
            np.testing.assert_allclose((b - a) / 2e-5, jac[:, k], atol=1e-8)
        loop = arcs.edges(shape)[0]
        self.assertAlmostEqual(loop[1].length, math.pi)
        self.assertAlmostEqual(loop[1].radius, 2)

    def test_patterned_sector_and_fillet(self):
        # Three quarter-annulus cuts create six independently measurable arcs
        # at each end. No tangent or seam may enter the corner selection.
        sector = {
            "id": "vents",
            "op": "cut",
            "repeat": 3,
            "shape": [
                "arcprofile",
                "=6+14*idx",
                11,
                -1,
                10,
                4,
                3,
                0,
                0,
                7,
                0,
                "$bulge",
                0,
                7,
                0,
                0,
                3,
                "=-bulge",
            ],
        }
        # Select a single corner to avoid including the straight radial edges.
        finish = {
            "id": "round",
            "op": "fillet",
            "shape": ["edges", 2, 0, 0, 1, 1, 0, 0, 4, 0.01],
        }
        row = session.measure(
            [STOCK, sector, finish],
            PROBE["bounds"],
            {"bulge": Q},
            [],
            self.root,
            arcs={"offset": 12},
        )
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["source_indices"], [0, 1, 1, 1, 2])
        self.assertEqual(row["arc_page"]["total"], 14)
        self.assertEqual(len(row["arc_page"]["arcs"]), 2)
        self.assertAlmostEqual(
            row["facts"]["volume_mm3"],
            8 * (48 * 30 - 30 * math.pi - (4 - math.pi)),
            places=6,
        )
