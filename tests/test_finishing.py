import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import gmsh

from data_gen.cad import attachment, finishing, history, session
from data_gen.cad.language import FeatureError, lower
from data_gen.inspect import import_step
from data_gen.isolation import ROOT
from data_gen.run import attempt
from data_gen.strict import loads

EXAMPLE = loads((ROOT / "examples/finished-plate.json").read_bytes())
BLANK, BORE, ROUND = EXAMPLE["program"]
BOUNDS = EXAMPLE["bounds"]
VALUES = EXAMPLE["values"]
TASK = {
    "schema": "data-gen/task/1",
    "public": {
        "brief": "Round four vertical corners of a bored plate without changing the seat.",
        "parameters": {"bore": [10, 12], "radius": [2, 3]},
        "bounds": BOUNDS,
    },
    "private": {
        "regions": EXAMPLE["regions"],
        "through_bores": EXAMPLE["through_bores"],
        "edit_scopes": {
            "radius": {
                "mode": "remove",
                "minimum_change_mm3": 1,
                "windows": [
                    ["box", x, y, -1, 4, 4, 10] for x in (0, 36) for y in (0, 26)
                ],
            },
            "bore": {"mode": "remove", "windows": [["z", 20, 15, -1, 10, 7]]},
        },
    },
}


class FinishingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def preview(self, program, **kwargs):
        directory = self.root / str(len(list(self.root.iterdir())))
        directory.mkdir()
        row = session.measure(
            program,
            kwargs.pop("bounds", BOUNDS),
            kwargs.pop("values", VALUES),
            kwargs.pop("regions", []),
            directory,
            **kwargs,
        )
        return directory / "preview", row

    def test_edge_query_excludes_seam_and_concave_edges(self):
        _, row = self.preview([BLANK, BORE], faces={"normal": [0, 0, 2], "loops": 2})
        page = row["face_page"]
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["by_surface"]["Plane"][0]["normal"], [0, 0, 1])
        self.assertAlmostEqual(page["by_surface"]["Plane"][0]["centroid_mm"][2], 8)
        slot = {"id": "slot", "op": "cut", "shape": ["box", 3, 4, -1, 4, 6, 10]}
        for direction in ([0, 0, 1], [0, 0, -3]):
            _, row = self.preview(
                [BLANK, BORE, slot], edges={"direction": direction, "offset": 2}
            )
            self.assertEqual(row["edge_page"]["total"], 4)
            self.assertEqual(
                [e["midpoint_mm"] for e in row["edge_page"]["edges"]],
                [[40, 0, 4], [40, 30, 4]],
            )
        _, row = self.preview(
            [BLANK, BORE],
            edges={"direction": [0, 0, 1], "near": [0, 0, 4], "within": 0.01},
        )
        self.assertEqual(row["edge_page"]["total"], 1)
        self.assertNotIn("tag", str(row["edge_page"]))

    def test_fillet_and_chamfer_preserve_bore_across_edits(self):
        for op, factor in (("fillet", 1 - math.pi / 4), ("chamfer", 0.5)):
            with self.subTest(op=op):
                root = self.root / op
                program = [BLANK, BORE, {**ROUND, "op": op}]
                actions = iter(
                    [{"tool": "build", "program": program}, {"tool": "submit"}]
                )
                task = deepcopy(TASK)
                task["private"]["required_finishes"] = [
                    {
                        "id": "private_corner",
                        "shape": [op, "$radius", 0, 0, 0, 0, 0, 8, 1, 0, 0, 0, 1, 0],
                    }
                ]
                result = session.run(
                    task, root, lambda _, seq=actions: next(seq), "test", 2
                )
                self.assertEqual(
                    (result["status"], result["checked"]), ("passed_checks", 4)
                )
                record = history.recover(root / "model.step", replay=True)["history"]
                self.assertNotIn("private_corner", str(record))
                self.assertEqual(record["source"]["program"], program)
                finish = record["construction_graph"][-1]
                self.assertEqual(finish["parameters"], ["radius"])
                self.assertEqual(len(finish["finishes"]), 4)
                self.assertEqual(len(record["operations"][-1]["selected_edges"]), 4)
                self.assertEqual(
                    len(loads((root / "edit-checks.json").read_bytes())), 4
                )
                for i, case in enumerate(record["tested_settings"]):
                    row = loads((root / f"check-{i}" / "report.json").read_bytes())
                    self.assertEqual(row["crosscheck"]["status"], "consistent")
                    self.assertEqual(row["checks"]["bore:seat"]["diameter_error_mm"], 0)
                    self.assertEqual(row["checks"]["edge_finish"]["matched_faces"], 4)
                    bore = case["values"]["bore"]
                    radius = case["values"]["radius"]
                    self.assertAlmostEqual(
                        case["volume_mm3"],
                        8 * (1200 - math.pi * (bore / 2) ** 2 - 4 * radius**2 * factor),
                        places=6,
                    )
                supported = [
                    face
                    for face in record["brep"]["faces"]
                    if any(
                        c["operation_index"] == 2
                        for c in face["sampled_support"]["candidates"]
                    )
                ]
                self.assertEqual(len(supported), 4)
                bad = deepcopy(record)
                bad["construction_graph"][-1]["finishes"].pop()
                with self.assertRaises(ValueError):
                    attachment.validate(bad)

    def test_localized_finish_and_rotated_bounds(self):
        _, row = self.preview(
            [BLANK, {**ROUND, "shape": ["edges", 2, 0, 0, 1, 1, 0, 0, 4, 0.01]}]
        )
        self.assertEqual(row["status"], "pass")
        self.assertAlmostEqual(row["facts"]["volume_mm3"], 9600 - 8 * (4 - math.pi))
        angle = math.radians(31)
        c, s = math.cos(angle), math.sin(angle)
        for op, shrink in (("chamfer", 2 * min(c, s)), ("fillet", 2 * (c + s - 1))):
            x, y = 15 * c + 10 * s - shrink, 10 * c + 15 * s - shrink
            block = {**BLANK, "shape": ["rotbox", 0, 0, 0, 30, 20, 6, 31]}
            _, row = self.preview(
                [block, {**ROUND, "op": op}],
                values={"radius": 2},
                bounds=[-x, -y, 0, x, y, 6],
            )
            self.assertEqual(row["status"], "pass")

    def test_wrong_corner_at_equal_volume_is_rejected(self):
        a = {**ROUND, "shape": ["edges", 2, 0, 0, 1, 1, 0, 0, 4, 0.01]}
        b = {**ROUND, "shape": ["edges", 2, 0, 0, 1, 1, 40, 0, 4, 0.01]}
        folder_a, row_a = self.preview([BLANK, a])
        folder_b, row_b = self.preview([BLANK, b])
        self.assertAlmostEqual(
            row_a["facts"]["volume_mm3"], row_b["facts"]["volume_mm3"]
        )
        trace = loads((folder_a / "report.json").read_bytes())["trace"]
        gmsh.initialize([], readConfigFiles=False)
        self.addCleanup(gmsh.finalize)
        gmsh.option.setNumber("General.Terminal", 0)
        import_step(folder_b / "part.step")
        with self.assertRaises(finishing.FinishError):
            finishing.verify(folder_b / "part.step", [BLANK, a], trace)
        # Even an incorrect face classification cannot bypass the full solid comparison.
        with patch.object(finishing, "_matching_faces", return_value=1):
            wrong = finishing.verify(folder_b / "part.step", [BLANK, a], trace)
        self.assertEqual(wrong["status"], "fail")
        self.assertAlmostEqual(wrong["missing_mm3"], 8 * (4 - math.pi))
        self.assertAlmostEqual(wrong["excess_mm3"], 8 * (4 - math.pi))

    def test_cardinality_and_overlap_fail_closed(self):
        for shape, error in [
            (["edges", 2, 0, 0, 1, 3], "edge_count_mismatch"),
            (["edges", 2, 0, 0, 1, 1, 20, 15, 4, 1], "edge_count_mismatch"),
            (["edges", 15, 0, 0, 1, 4], "overlapping_finishes"),
        ]:
            _, row = self.preview([BLANK, {**ROUND, "shape": shape}])
            self.assertEqual(row["status"], "unverified")
            self.assertTrue(row["finish_error"][error])
            self.assertEqual(row["finish_error"]["source_index"], 1)
        for invalid in (
            [ROUND],
            [BLANK, ROUND, BORE],
            [BLANK, {**ROUND, "repeat": 2}],
            [BLANK, {**ROUND, "shape": ["edges", 0, 0, 0, 1, 4]}],
            [BLANK, {**ROUND, "shape": ["edges", 2, 0, 0, 0, 4]}],
            [BLANK, {**ROUND, "shape": ["edges", 2, 0, 0, 1, True]}],
        ):
            with self.assertRaises(FeatureError):
                lower(invalid, VALUES)
        for query in (
            {},
            {"direction": [0, 0, 0]},
            {"direction": [0, 0, 1], "near": [1, 1, 1]},
            {"direction": [0, 0, 1], "offset": True},
        ):
            with self.assertRaises(ValueError):
                self.preview([BLANK], edges=query)

    def test_private_finish_intent_does_not_rely_on_trace(self):
        shape = ["chamfer", 2, 0, 0, 0, 0, 0, 8, 1, 0, 0, 0, 1, 0]
        private = [{"id": "edge_a", "shape": shape}]
        spec = {
            "bounds": BOUNDS,
            "regions": EXAMPLE["regions"],
            "required_finishes": private,
        }
        for i, (shape_override, expected) in enumerate(
            [
                (None, "fail"),
                (["edges", 2, 0, 0, 1, 1, 40, 0, 4, 0.01], "fail"),
                (["edges", 3, 0, 0, 1, 1, 0, 0, 4, 0.01], "fail"),
                (["edges", 2, 0, 0, 1, 1, 0, 0, 4, 0.01], "pass"),
            ]
        ):
            program = [BLANK, BORE]
            if shape_override:
                program.append({**ROUND, "op": "chamfer", "shape": shape_override})
            case = {
                "id": str(i),
                "values": VALUES,
                "steps": lower(program, VALUES)[0],
                **session._case_spec(spec, VALUES),
            }
            row = attempt(case, self.root, 30)
            self.assertEqual(row["checks"]["required_finishes"]["status"], expected)
            self.assertEqual(row["status"], expected)
        case["id"] = "duplicate"
        case["required_finishes"].append(
            {**case["required_finishes"][0], "id": "other"}
        )
        self.assertEqual(attempt(case, self.root, 30)["status"], "fail")
        for bad in (
            [],
            [{"id": "bad", "shape": shape[:-1]}],
            [{"id": "bad", "shape": [*shape[:-2], -1, 0]}],
        ):
            with self.assertRaises(ValueError):
                finishing.contract(bad, VALUES)

    def test_same_count_corner_swap_is_not_a_stable_edit(self):
        finish = {**ROUND, "shape": ["edges", 2, 0, 0, 1, 1, "$side", 0, 4, 0.01]}
        grid = [{"side": 0}, {"side": 40}]
        spec = {
            "bounds": BOUNDS,
            "regions": [
                {
                    "id": "core",
                    "expect": "material",
                    "shape": ["box", 10, 10, 0, 10, 10, 8],
                }
            ],
        }
        result = session.evaluate([BLANK, finish], grid, spec, self.root)
        self.assertTrue(result["selection_changed"])
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())

    def test_selection_tracks_a_moving_shoulder_and_rejects_split(self):
        notch = {
            "op": "cut",
            "id": "notch",
            "shape": ["box", "$start", 20, -1, 40, 20, 10],
        }
        finish = {**ROUND, "shape": ["edges", 2, 0, 0, 1, 1, "$start", 30, 4, 0.01]}
        for start in (12, 16):
            root, row = self.preview([BLANK, notch, finish], values={"start": start})
            self.assertEqual(row["status"], "pass")
            trace = loads((root / "report.json").read_bytes())["trace"]
            self.assertEqual(
                trace[-1]["selected_edges"][0]["midpoint_mm"], [start, 30, 4]
            )
        split = {"op": "cut", "id": "split", "shape": ["box", 10, 28, 3, 4, 4, 2]}
        _, row = self.preview([BLANK, notch, split, finish], values={"start": 12})
        self.assertEqual(row["finish_error"]["matched"], 0)

    def test_incomplete_evidence_cannot_publish(self):
        def altered(case, directory, timeout):
            result = attempt(case, directory, timeout)
            result["checks"]["edge_finish"]["removed_mm3"] += 1
            return result

        grid, spec = session.validate(TASK)
        with patch("data_gen.cad.session.attempt", side_effect=altered):
            result = session.evaluate(EXAMPLE["program"], grid, spec, self.root)
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())
