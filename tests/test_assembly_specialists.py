import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ops import assembly_specialists as agents
from ops import production


class VisualControlTests(unittest.TestCase):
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
                "camera": {"direction": [1, 0, 0]},
            }
            data = {
                "step_sha256": "solid",
                "png_sha256": "frame",
                "coverage": {"followups": [{"face": 55, "camera": {"zoom": 5}}]},
            }
            production.save(root / "test.json", data)
            with patch.object(agents.av, "camera") as view:
                reason, _ = agents.revisit((root,), "geometry", first, "A")
                self.assertIn("55", reason)
                self.assertEqual(view.call_args.args[-1]["zoom"], 5)
                agents.revisit((root,), "geometry", first, "C")
                self.assertTrue(view.call_args.args[-1]["cutaway"])
                with self.assertRaisesRegex(ValueError, "stale"):
                    agents.revisit(
                        (root,), "geometry", {**first, "sha256": "changed"}, "B"
                    )
