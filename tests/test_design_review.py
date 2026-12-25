import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import coupling, coupling_check, product, review_gate
from data_gen.strict import key
from ops import coupling_pilot, design_review, design_revision, keeper_margin


class ReviewTests(unittest.TestCase):
    def test_keeper_standoff_and_legacy_replay(self):
        dims = dict(
            zip(
                coupling.FIELDS,
                (29, 24, 66, 6.5, 6, 8, 8, 11, 2, 0.8, 3, 0.06, 0.06),
                strict=True,
            )
        )
        original = coupling.recipe(dims, 18, 50)
        self.assertEqual(original["dimensions"]["keeper"], "=hub/2+wire/2+0.5")
        with self.assertRaises(ValueError):
            coupling.recipe(dims, 18, 50, keeper_gap=0)
        self.assertAlmostEqual(keeper_margin.onset(29, 8.12), 1.08)
        self.assertAlmostEqual(keeper_margin.onset(29, 8.12, keeper_gap=0.3), 0.88)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "revised"
            out = product.run(folder, coupling.recipe(dims, 18, 50, keeper_gap=0.3))
            args = (
                folder,
                out["product_id"],
                dims,
                (18, 14, 700, 50),
                0,
                coupling_pilot.plan()["controls"],
            )
            with self.assertRaisesRegex(ValueError, "wrong product"):
                coupling_check.audit(*args)
            check = coupling_check.audit(*args, keeper_gap=0.3)
            self.assertEqual(check["failures"], [])
            self.assertAlmostEqual(check["interfaces"]["wire_radial_mm"], 0.1)

    def test_no_two_lug_override(self):
        good = {"reversal_deg": 0.5, "bolt_reserve_mm": 0.010}
        rows = {
            "uniform": good,
            "tip_biased": {**good, "reversal_deg": 0.501, "bolt_reserve_mm": 0},
        }
        self.assertEqual(
            design_review.motion(rows),
            ["tip_biased_reversal", "tip_biased_bolt_clearance"],
        )
        with self.assertRaises(ValueError):
            design_review.motion({"uniform": good})

    def test_mill_and_installation_evidence(self):
        clear = {
            "distance_mm": 1,
            "nearest_mm": [[0, 0, 0], [0, 1, 0]],
            "overlap_mm3": 0,
        }
        holder = [{"reach_mm": 2, "overlap_mm3": 2}, {"reach_mm": 12, **clear}]
        group = {
            "hub": {"holder": holder, "shank_mm3": 0},
            "plate": {
                "holder": holder,
                "outer_orbit_core_radius_mm": 0.346,
                "floor_core_radius_mm": 0.546,
                "center": clear,
            },
        }
        req = {
            "signatures": dict.fromkeys(("pin", "keeper", "hub", "shaft", "bolt_0")),
            "plate_radius": 4.346,
        }
        cross = {"axis": "x", "inner": True, "center": [0, 16], "diameter": 8.12}
        paths = {"hub": clear, "shaft": clear}
        data = {
            "request_id": key(req),
            "mill": [group, deepcopy(group)],
            "formed_mm3": [1, 1],
            "keeper_hub": clear,
            "head": paths,
            "shank": paths,
            "straight": {**paths, "pin": clear},
            "excluded_mm": {p: {"bolt_0": 1} for p in ("head", "shank", "straight")},
            "shaft": [
                {"axis": "z", "inner": False, "center": [0, 0], "diameter": 18},
                cross,
            ],
            "cross": cross,
            "pin": [
                {**cross, "inner": False, "diameter": 8},
                {"axis": "y", "inner": True, "center": [15.2, 16]},
            ],
            "wire": {"center": [15.2, 16]},
            "stem_mm": 8,
            "twist": [
                {"angle_deg": a, "overlap_mm3": int(abs(a) == 1)}
                for a in (-1, -0.3, 0, 0.3, 1)
            ],
        }
        result = review_gate.verify(req, data)
        self.assertEqual(result["whole_drive_half_degree"], "blocked")
        self.assertEqual(result["formed_straight_insertion"], "blocked")
        self.assertAlmostEqual(
            result["mill"]["outer_orbit_floor_core_diameter_mm"], 1.092
        )
        for path, value in (
            (["excluded_mm", "head"], {}),
            (["formed_mm3", 0], 0),
            (["twist", 1, "overlap_mm3"], 0.001),
            (["pin", 0, "center"], [0, 17]),
            (["mill", 0, "plate", "floor_core_radius_mm"], 0.346),
            (["mill", 1, "hub", "holder", 0, "overlap_mm3"], 0),
        ):
            bad = deepcopy(data)
            obj = bad
            for k in path[:-1]:
                obj = obj[k]
            obj[path[-1]] = value
            with self.assertRaises(ValueError):
                review_gate.verify(req, bad)

    def test_high_load_control_and_tighter_size(self):
        args = (
            design_revision.PROFILES["03"],
            {"pcd": 50, "od": 66, "id": 30, "holes": [None] * 6, "thickness": 7},
            6.5,
            0.165,
            14,
            1.5,
        )
        old = design_review.mechanical(*args, 0.005)
        self.assertEqual(old["target"]["failures"], [])
        self.assertIn("tip_biased_reversal", old["flange_failures"])
        self.assertIn("tip_biased_bolt_clearance", old["flange_failures"])
        new = design_review.mechanical(*args, design_revision.SIZE)
        self.assertEqual(new["flange_failures"], [])
        self.assertEqual(new["local_strength"], "unqualified")
        self.assertEqual(new["coupled"]["tip_biased"]["pairs"], 300)
