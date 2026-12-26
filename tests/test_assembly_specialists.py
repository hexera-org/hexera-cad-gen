import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ops import assembly_specialists as agents
from ops import production


class VisualControlTests(unittest.TestCase):
    def test_trial_labels_do_not_replace_engineering_case(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = {}
            visual = {
                "cases": {},
                "status": "unavailable",
                "trials": {"shaft": {"change": "omission", "results": {}}},
            }
            for family, label in agents.av.FAMILIES.items():
                (root / label).mkdir()
                (root / label / "assembly.step").write_bytes(b"fixture")
                digest = agents.attachment.digest(b"fixture")
                visual["cases"][family] = {"sha256": digest, "members": {}, "views": []}
                visual["trials"]["shaft"]["results"][family] = {
                    "expected": "AB",
                    "observed": "AA",
                }
                cases[family + "-nominal"] = {
                    "model": "example",
                    "corners": {
                        "nominal": {
                            "sheet": "svg",
                            "bom": "csv",
                            "evidence": {"request": {"sha256": digest}},
                            "process": {
                                "mill": {"outer_orbit_floor_core_diameter_mm": 0},
                                "fixed_pin_free_arc_deg": 0.6,
                                "formed_straight_insertion": "blocked",
                            },
                        }
                    },
                }
            agents.av.report(root, {"cases": cases, "models": {"example": {}}}, visual)
            page = (root / "index.html").read_text()
            self.assertEqual(page.count("expected AB, observed AA"), 2)
            self.assertEqual(page.count("fixed-pin free arc"), 2)

    def test_challenge_needs_both_answers(self):
        for one in "ABC":
            for two in "ABC":
                result = agents.compare({"choice": one}, {"choice": two})
                self.assertEqual(result["discriminated"], one + two == "AB")

    def test_pose_and_scale_follow_dimensions(self):
        for config in production.inputs()[0].values():
            d = config["dimensions"]
            dims = dict(
                d,
                shaft=config["load"][0],
                pcd=config["load"][3],
                lug_radius=3.4,
                lug_inset=0,
            )
            focus, width, eye = agents.aim("shaft", dims, "A")
            self.assertEqual(focus[2], d["height"] - d["end"])
            self.assertEqual(width, 1.5 * dims["shaft"])
            self.assertNotEqual(eye, agents.aim("shaft", dims, "C")[2])

    def test_followup_tracks_answer_and_unseen_face(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = {
                "part": "shaft",
                "image": "test",
                "step_sha256": "solid",
                "sha256": "frame",
                "camera": {"direction": [1, 0, 0], "focus_mm": [0, 0, 0], "zoom": 2},
            }
            data = {
                "step_sha256": "solid",
                "png_sha256": "frame",
                "width_mm": 20,
                "coverage": {
                    "followups": [
                        {"face": 55, "camera": {"zoom": 5, "focus_mm": [0, 0, 1]}}
                    ]
                },
            }
            production.save(root / "test.json", data)
            with patch.object(agents.av, "camera") as view:
                reason, _ = agents.revisit((root,), "geometry", first, "A")
                self.assertIn("55", reason)
                self.assertEqual(view.call_args.args[-1]["zoom"], 5)
                data["coverage"]["followups"][0]["camera"]["focus_mm"] = [0, 0, 25]
                production.save(root / "test.json", data)
                reason, _ = agents.revisit((root,), "geometry", first, "A")
                self.assertIn("axial depth", reason)
                self.assertEqual(view.call_args.args[-1]["focus_mm"], [0, 0, 0])
                agents.revisit((root,), "geometry", first, "C")
                self.assertTrue(view.call_args.args[-1]["cutaway"])
                with self.assertRaisesRegex(ValueError, "stale"):
                    agents.revisit(
                        (root,), "geometry", {**first, "sha256": "changed"}, "B"
                    )
