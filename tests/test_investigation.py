import unittest
from itertools import product

from ops import inspection_tools as tools
from ops import investigation


class InvestigationTests(unittest.TestCase):
    def test_followup_selection_keeps_controller_separate(self):
        from ops import review_evidence

        state = {
            "decisions": [{"fallback": True, "selected": "motion"}],
            "history": [{"request": {"tool": "motion"}, "origin": "directed"}],
            "uncertain": True,
        }
        inquiry = {"roles": {"geometry": [state]}}
        self.assertEqual(
            review_evidence.metrics(inquiry)["first_model_quantitative"], 0
        )
        self.assertEqual(
            review_evidence.actions(inquiry, 0)["geometry"][0],
            ("shaft", "first_contact"),
        )
        with self.assertRaisesRegex(ValueError, "unsupported"):
            review_evidence.dispatch(
                (None, {"sha256": "d"}, None, None),
                {"process": {"request": {"sha256": "d"}}},
                "lug",
                "remove",
            )

    def test_prompt_order_survives_persistence(self):
        import json

        state = {
            "feature": "lug",
            "requirements": {"torque_nm": 1, "axial_n": 2},
            "role": "manufacturing",
            "family": "00",
            "objective": "inspect",
            "previous_views": ["A", "B"],
            "observation_codes": ["A", "A"],
            "history": [
                {
                    "request": {"tool": "measure"},
                    "result": {
                        "tip_gap_mm": 0.4,
                        "straight_land_mm": 3.1,
                        "seat_mm2": 45,
                    },
                }
            ],
        }
        replay = json.loads(json.dumps(state, sort_keys=True))
        self.assertEqual(
            investigation.question(state, ["motion"]),
            investigation.question(replay, ["motion"]),
        )

    def test_all_paths_have_quantitative_evidence(self):
        for feature, uncertain in product(tools.INTERFACES, (True, False)):
            pending = [[]]
            while pending:
                history = pending.pop()
                options = investigation.menu(
                    {"feature": feature, "uncertain": uncertain, "history": history}
                )
                if options:
                    pending.extend(
                        [*history, {"request": {"tool": t}}] for t in options
                    )
                else:
                    done = {r["request"]["tool"] for r in history}
                    self.assertLessEqual(len(history), investigation.LIMIT)
                    self.assertEqual(len(history), len(done))
                    self.assertTrue({"motion", "measure"} <= done)
                    if uncertain:
                        self.assertIn("section", done)
                    if feature == "lug":
                        self.assertTrue({"opposite", "local_gap"} <= done)

    def test_tool_boundary(self):
        ctx = None, {"sha256": "a"}, None, None
        for digest, tool in [("bad", "motion"), ("a", "exec"), ("a", "opposite")]:
            with self.assertRaises(ValueError):
                tools.invoke(
                    ctx,
                    {"evidence": {"request": {"sha256": "a"}}},
                    {"step_sha256": digest, "tool": tool, "feature": "shaft"},
                )

    def test_missing_bearing_is_not_a_valid_graph(self):
        names = {"hub", "plate", "keeper", "shaft", "pin"} | {
            f"{p}_{i}" for p in ("upper", "lower", "nut", "bolt") for i in range(4)
        }
        sig = {name: [1, 0, 0, 0] for name in names}
        dims = {"holes": 4, "pcd": 36, "lug_inset": -1.7, "lug_gap": 0.04}
        record = tools.graph(sig, dims, [12, 2.4, 200, 36], "d")
        self.assertEqual(len(record["nodes"]), 21)
        self.assertEqual(len(record["edges"]), 36)
        del sig["upper_1"]
        with self.assertRaises(ValueError):
            tools.graph(sig, dims, [12, 2.4, 200, 36], "d")
