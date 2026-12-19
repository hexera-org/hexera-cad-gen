import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np

from forge.cases import variants
from forge.local import margin
from forge.replication import (
    ARMS,
    ROTATION,
    SIZES,
    decision,
    matched_decision,
    observe,
    placed,
    published_panels,
    summarize,
    transform,
)
from forge.run import attempt
from forge.strict import key, loads
from test_studio import studio


class Replication(unittest.TestCase):
    def test_placement_evidence_and_recovery(self):
        root = Path(__file__).parent / "data/v12/placements"
        report = loads((root / "report.json").read_bytes())
        panels = list(map(loads, (root / "panels.jsonl").read_bytes().splitlines()))
        plan = loads((root / "plan.json").read_bytes())
        self.assertEqual(
            report, {**summarize(panels), "plan": key(plan), "evidence": key(panels)}
        )
        self.assertEqual(report["attempts"], 1008)
        self.assertEqual(report["panel"]["replicated_screen"], 50)
        self.assertEqual(report["changes"]["translate_x100"]["count_changes"], 186)
        self.assertEqual(len(report["changes"]["translate_x100"]["flips"]), 5)
        index = {(p["case"], p["size_mm"]): p for p in panels}
        self.assertEqual(len(index), 252)
        self.assertEqual(len({p["child"] for p in panels}), 84)
        shoe = [t for p in panels if p["case"].startswith("shoe-") for t in p["trials"]]
        self.assertEqual(len(shoe), 120)
        self.assertTrue(all(t["patches"]["status"] == "pass" for t in shoe))
        self.assertEqual(sum(t["pocket"]["status"] == "fail" for t in shoe), 24)
        tapers = [
            t["taper"]
            for p in panels
            if p["case"].startswith("nozzle-")
            for t in p["trials"]
        ]
        self.assertEqual(len(tapers), 120)
        self.assertEqual(sum(t["status"] == "pass" for t in tapers), 96)
        self.assertEqual(sum(t["status"] == "unverified" for t in tapers), 12)
        self.assertEqual(sum(t["status"] == "fail" for t in tapers), 12)
        self.assertTrue(all(p["decision"] == decision(p["trials"]) for p in panels))
        recovery = loads((root / "recovery.json").read_bytes())
        self.assertEqual(recovery["panels"], key(panels))
        expected = {
            k
            for k, p in index.items()
            if p["trials"][0]["eligibility"] == "screened"
            and p["decision"] != "replicated_screen"
        }
        for row in recovery["coarse_passes_not_replicated"]:
            case = row["case"]
            expected.remove((case, row["from_mm"]))
            fine = index[case, min(SIZES)]
            self.assertEqual(fine["decision"], "replicated_screen")
            self.assertEqual(fine["trials"][0]["elements"], row["refined_elements"])
        self.assertFalse(expected)

    def test_rigid_motion_preserves_primitive_margin(self):
        rng = np.random.default_rng(665)
        points = rng.uniform(-4, 9, size=(500, 3))
        shapes = [
            ["box", 1, 2, 3, 4, 5, 6],
            ["rotbox", 1, 2, 3, 4, 5, 6, 163],
            ["cylinder", 1, 2, 3, 4, -1, 2, 3],
            ["frustum", 1, 2, 3, 4, -1, 2, 3, 2],
        ]
        for axis in "xyz":
            shapes.extend([[axis, 1, 2, 3, 5, 3], ["ring_" + axis, 1, 2, 3, 5, 1, 3]])
        for arm, moved in [
            ("translate_x100", points + [100, 0, 0]),
            ("rotate_z90", points @ ROTATION.T),
        ]:
            for shape in shapes:
                np.testing.assert_allclose(
                    margin(points, shape),
                    margin(moved, transform(shape, arm)),
                    atol=1e-12,
                )

    def test_rotate_parameter_region_exclusion_and_openings(self):
        doc = loads((Path(__file__).parent / "pilot/return_line.json").read_bytes())
        case = next(variants(doc))
        saved = deepcopy(case)
        rotated = placed(case, "rotate_z90")
        self.assertEqual(case, saved)
        self.assertEqual(rotated["spec"]["openings"], {"ymin": 2, "ymax": 2})
        self.assertEqual(
            rotated["spec"]["regions"][-1]["except"][-1],
            ["y", -4.11057, 0, 18.232401, 34, case["values"]["feed_r"]],
        )
        self.assertEqual(rotated["child"], case["child"])

    def test_real_panel_abstains_on_flip_failure_or_incomplete_evidence(self):
        case = next(variants(studio("shoe")))
        panel = []
        with tempfile.TemporaryDirectory() as tmp:
            for arm, seed in ARMS.items():
                root = Path(tmp) / arm
                root.mkdir()
                row = attempt(placed(case, arm), root, 30, 3.0, True, seed=seed)
                if arm == "baseline":
                    index = published_panels()
                    self.assertEqual(
                        matched_decision(index, case, row), "replicated_screen"
                    )
                    self.assertEqual(
                        matched_decision(index, case, {**row, "mesh_sha256": "wrong"}),
                        "not_replicated",
                    )
                    self.assertEqual(
                        matched_decision(index, {**case, "contract": "changed"}, row),
                        "not_replicated",
                    )
                panel.append(observe(case, 3.0, arm, row))
        self.assertEqual(decision(panel), "replicated_screen")
        for bad in (panel[:-1], panel[:-1] + [panel[0]]):
            with self.assertRaises(ValueError):
                decision(bad)
        for update, expected in [
            (
                {"eligibility": "review", "local": "review"},
                "placement_or_seed_sensitive",
            ),
            ({"stage": "generation_error"}, "unverified"),
            ({"cad": "fail"}, "cad_unverified"),
            ({"geometry": None}, "cad_unverified"),
            ({"mesh_sha256": None}, "unverified"),
        ]:
            self.assertEqual(decision(panel[:-1] + [{**panel[-1], **update}]), expected)
        with self.assertRaises(ValueError):
            observe(case, 3.0, "baseline", row)
