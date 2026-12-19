import tempfile
import unittest
from pathlib import Path

from forge.bore_agent import STUDIES, choose, episode, study, summarize
from forge.cohort_audit import choice_coverage
from forge.isolation import ROOT
from forge.replication import PUBLISHED, SIZES, decision, published_panels
from forge.strict import key, loads


class BoreAgentTests(unittest.TestCase):
    def test_selects_from_current_feedback_and_abstains(self):
        levels = {"left": [1, 2], "right": [2, 3]}
        current = {"left": 1, "right": 2}
        observation = {
            "decision": "review",
            "intrusion_mm": {"left": 0.2, "right": 0.1},
        }
        self.assertEqual(
            choose(levels, current, observation), {"axis": "left", "radius_mm": 2}
        )
        observation["intrusion_mm"]["right"] = 0.3
        self.assertEqual(
            choose(levels, current, observation), {"axis": "right", "radius_mm": 3}
        )
        for status in (
            "replicated_screen",
            "cad_rejected",
            "unverified",
            "placement_or_seed_sensitive",
        ):
            self.assertIsNone(
                choose(levels, current, {**observation, "decision": status})
            )
        observation["intrusion_mm"]["left"] = None
        with self.assertRaises(ValueError):
            choose(levels, current, observation)

    def test_trace_replay_and_live_rotor(self):
        panels = published_panels()
        report = loads((ROOT / "data/v12/bore-agent.json").read_bytes())
        self.assertEqual(report["panel_sha256"], PUBLISHED)
        self.assertFalse(report["paid_enabled"])
        episodes = report["episodes"]
        self.assertEqual(report["summary"], summarize(episodes))
        self.assertEqual(
            [(e["family"], e["size_mm"]) for e in episodes],
            [(f, h) for f in STUDIES for h in SIZES],
        )
        for e in episodes:
            trace = e["trace"]
            observations = {}
            for step in trace:
                for branch in (step, *step["branches"]):
                    answer = branch["observation"]
                    self.assertEqual(
                        observations.setdefault(key(branch["state"]), answer), answer
                    )
                    panel = panels[answer["child"], e["contract"], e["size_mm"]]
                    self.assertEqual(decision(panel["trials"]), answer["decision"])
                    first = panel["trials"][0]
                    for k in ("mesh_sha256", "elements", "cad"):
                        self.assertEqual(first[k], answer[k])
            self.assertEqual(
                episode(
                    e["permitted_radii_mm"],
                    trace[0]["state"],
                    lambda s, table=observations: table[key(s)],
                ),
                trace,
            )
        with tempfile.TemporaryDirectory() as tmp:
            live = study("rotor", 3.0, Path(tmp) / "trial", panels)
            self.assertIn(live, episodes)
            self.assertGreaterEqual(len(live["trace"]), 3)

    def test_fixed_tasks_do_not_merge_different_requirements_or_meshes(self):
        def row(i, status, size=3, gauge=1):
            return (
                {"edits": [i], "constraints": gauge, "mesher": size, "program": [0]},
                {
                    "cad": "pass",
                    "replication": status,
                    "graph": {"faces": [{"surface": "Cone"}]},
                },
                {"child": i, "parent": 0},
            )

        rows = [
            row(1, "review"),
            row(2, "replicated_screen", 6),
            row(2, "replicated_screen", gauge=2),
        ]
        self.assertEqual(choice_coverage(rows)["multiple_cad_passing_actions"], 0)
        rows.append(row(2, "replicated_screen"))
        result = choice_coverage(rows)
        self.assertEqual(result["groups"], 3)
        self.assertEqual(result["faces_once_per_child"], {"Cone": 2})
        self.assertEqual(result["screen_vs_review_among_cad_passes"], 1)
        with self.assertRaisesRegex(ValueError, "repeated action"):
            choice_coverage(rows + rows)
