import cmath
import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import fourbar, linkage, product
from data_gen.isolation import ROOT
from data_gen.strict import key, loads
from ops import flight_control
from ops.mechanical_vision import make


def transform(metrics, role, pose, p):
    x, y, theta = fourbar.transform(metrics, role, pose)
    return complex(x, y) + complex(*p) * cmath.exp(1j * theta)


class FourBarTests(unittest.TestCase):
    def test_measured_parallel_linkage_and_eccentric_bore(self):
        # Four independent shaft/plate links, each with one integral boss
        # extending to a hole on the next layer. A public solver regression
        # with no dependence on a private answer or an inference service.
        parts = []
        points = [(0, 0), (0, 20), (40, 20), (40, 0)]
        pivots = []
        for i, name in enumerate(fourbar.GROUPS):
            x, y = points[i]
            a, b = points[i - 1]
            low = 0 if i % 2 == 0 else 6
            box = [min(x, a) - 4, min(y, b) - 4, low, abs(x - a) + 8, abs(y - b) + 8, 4]
            parts.append(
                {
                    "name": name,
                    "bounds": [*box[:2], 0, box[0] + box[3], box[1] + box[4], 10],
                    "program": [
                        {"id": "bar", "op": "add", "shape": ["box", *box]},
                        {"id": "stud", "op": "add", "shape": ["z", x, y, 0, 10, 1.8]},
                        {"id": "seat", "op": "cut", "shape": ["z", a, b, -1, 12, 2]},
                    ],
                    "regions": [
                        {
                            "id": "middle",
                            "expect": "material",
                            "shape": ["z", (x + a) / 2, (y + b) / 2, low, 4, 1],
                        }
                    ],
                }
            )
            pivots.append(
                {
                    "shaft": name,
                    "xy_mm": [x, y],
                    "radial_gap_mm": [0.15, 0.25],
                    "bearings": [
                        [fourbar.GROUPS[(i + 1) % 4], 8 if low == 0 else 2, 4]
                    ],
                }
            )
        recipe = {
            "dimensions": {},
            "parts": parts,
            "motion": {
                "kind": "fourbar",
                "groups": {g: [g] for g in fourbar.GROUPS},
                "pivots": pivots,
                "minimum_mm": 0.1,
                "limits_deg": [-10, 10],
                "minimum_transmission_deg": 60,
                "output": {
                    "part": "rocker",
                    "vertex_mm": [44, 24, 10],
                    "minimum_deg": 9,
                    "maximum_deg": 11,
                },
            },
        }
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "test"
            result = product.run(folder, recipe)
            self.assertEqual(result["motion"]["paths"], 6)
            self.assertAlmostEqual(result["motion"]["output_deg"][0], -10)
            self.assertAlmostEqual(result["motion"]["output_deg"][1], 10)
            data = loads((folder / "product.json").read_bytes())
            walls = data["assembly"]["walls"]
            (seat,) = [w for w in walls["rocker"] if w["inward"]]
            for point in seat["rims_mm"]:
                point[0] += 0.0002
            with self.assertRaisesRegex(ValueError, "eccentric"):
                linkage.measured_axes(walls, pivots)

    def test_real_sweep_clash_between_clear_stops(self):
        # The driver tip touches neither stop nor neutral obstacle position.
        # At +15 degrees it passes through a small fixed tab.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = math.radians(15)
            tab = ["z", -10 * math.sin(a), 10 * math.cos(a), 0, 2, 0.6]
            tip = ["z", 0, 10, 0, 2, 0.6]
            solids = {
                k: make([("add", shape)], root / k).read_bytes()
                for k, shape in [("tab", tab), ("tip", tip)]
            }
            rows = {
                "tip": {"bounds": [-0.6, 9.4, 0, 0.6, 10.6, 2]},
                "tab": {"bounds": [-4, 8, 0, 0, 11, 2]},
            }
            motion = {
                "groups": {
                    "ground": ["tab"],
                    "driver": ["tip"],
                    "coupler": [],
                    "rocker": [],
                },
                "minimum_mm": 0.1,
            }
            m = fourbar.analyze([[0, 0], [0, 10], [32, 10], [32, 0]], [-30, 30], 45)
            with self.assertRaisesRegex(ValueError, "sweep interference"):
                linkage.sweep(solids, rows, m, motion)

    def test_mirrored_parallelograms(self):
        for sign in (-1, 1):
            axes = [[0, 0], [0, 10 * sign], [32, 10 * sign], [32, 0]]
            metrics = fourbar.analyze(axes, [-30, 30], 45)
            self.assertEqual(metrics["branch"], sign)
            for degree in range(-30, 31):
                angle = math.radians(degree)
                pose = fourbar.solve(metrics, angle)
                self.assertAlmostEqual(pose["rocker"], angle)
                self.assertAlmostEqual(pose["coupler"], 0)
                self.assertAlmostEqual(
                    pose["c_mm"][0], 32 - 10 * sign * math.sin(angle)
                )

    def test_no_drift_and_bounded_velocity(self):
        axes = [[92, 6], [92, 42], [240, 42], [240, 0]]
        m = fourbar.analyze(axes, [-25, 25], 45)
        self.assertAlmostEqual(m["output_deg"][0], -21.23674467)
        self.assertAlmostEqual(m["output_deg"][1], 21.23942297)
        for value in (-25, -13, 0, 5, 25):
            theta = math.radians(value)
            self.assertAlmostEqual(
                flight_control.independent_angle(axes, theta),
                fourbar.solve(m, theta)["rocker"],
                places=10,
            )
        last = None
        step = math.radians(0.05)
        for i in range(-500, 501):
            pose = fourbar.solve(m, i * step)
            for j, p in enumerate(axes):
                a = transform(m, fourbar.GROUPS[j], pose, p)
                b = transform(m, fourbar.GROUPS[(j + 1) % 4], pose, p)
                self.assertLess(abs(a - b), 1e-9)
            if last:
                for j in (2, 3):
                    role = fourbar.GROUPS[j]
                    self.assertLess(abs(pose[role] - last[role]), m["rates"][j] * step)
            last = pose

    def test_hidden_unreachable_interval(self):
        # When the driver points directly left the diagonal exceeds 13.9,
        # though neutral and both stops close on the same branch.
        a = 0j
        b = 4 * cmath.exp(1j * math.radians(160))
        d = 10 + 0j
        c = (b + d) / 2 + 1j * (d - b) / abs(d - b) * math.sqrt(
            6.95**2 - abs(d - b) ** 2 / 4
        )
        axes = [[v.real, v.imag] for v in [a, b, c, d]]
        for angle in (-30, 0, 50):
            fourbar.solve({"axes_mm": axes, "branch": 1}, math.radians(angle))
        with self.assertRaisesRegex(ValueError, "within travel"):
            fourbar.analyze(axes, [-30, 50], 1)

    def test_dead_point_and_transmission(self):
        with self.assertRaisesRegex(ValueError, "driver transmission"):
            fourbar.analyze([[0, 0], [10, 0], [30, 0], [30, 10]], [-5, 5], 5)
        with self.assertRaisesRegex(ValueError, "rocker transmission"):
            fourbar.analyze([[0, 0], [0, 10], [32, 10], [32, 0]], [-30, 30], 65)

    def test_disconnected_and_invalid_groups(self):
        layout = loads((ROOT / "examples/control-drive.json").read_bytes())["motion"]
        env = {
            "drive_angle": 25,
            "drive_x": 92,
            "axis_x": 240,
            "horn": 42,
            "span": 240,
            "lug": 12,
            "end_gap": 1.5,
            "reach": 55,
            "drive_offset": 17,
        }
        names = [name for group in layout["groups"].values() for name in group]
        fourbar.contract(layout, names, env)
        for mutation in (
            "extra",
            "duplicate",
            "disconnected",
            "inverted",
            "gap",
            "output",
            "cross_drive",
            "missing_drive",
        ):
            item = deepcopy(layout)
            if mutation == "extra":
                item["angle"] = 10
            if mutation == "duplicate":
                item["groups"]["rocker"].append("pin")
            if mutation == "disconnected":
                item["pivots"][0]["bearings"].pop(0)
            if mutation == "inverted":
                item["limits_deg"] = [20, -20]
            if mutation == "gap":
                item["pivots"][0]["radial_gap_mm"] = [0, 1]
            if mutation == "output":
                item["output"]["part"] = "arm"
            if mutation == "cross_drive":
                item["drive_pins"][0]["bearings"][0][0] = "ground"
            if mutation == "missing_drive":
                item["drive_pins"].pop()
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                fourbar.contract(item, names, env)

    def test_missing_or_restamped_coverage(self):
        m = fourbar.analyze([[0, 0], [0, 10], [32, 10], [32, 0]], [-30, 30], 45)
        groups = {g: [g] for g in fourbar.GROUPS}
        boxes = {g: [-1, -1, 10 * i, 1, 1, 10 * i + 2] for i, g in enumerate(groups)}
        req = {"groups": groups, "metrics": m, "boxes": boxes, "minimum_mm": 0.1}
        evidence = {"request_id": key(req), "samples": [[] for _ in range(6)]}
        self.assertEqual(len(linkage.verify(req, evidence)), 6)
        evidence["samples"].pop()
        with self.assertRaises(ValueError):
            linkage.verify(req, evidence)
        boxes["driver"] = boxes["ground"]
        evidence["samples"].append([])
        with self.assertRaisesRegex(ValueError, "unbound"):
            linkage.verify(req, evidence)
        evidence["request_id"] = key(req)
        with self.assertRaisesRegex(ValueError, "missing"):
            linkage.verify(req, evidence)
