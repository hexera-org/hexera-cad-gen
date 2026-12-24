import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.strict import loads
from ops import probe_checks as checks
from ops import probe_concepts as concepts
from ops import probe_trial as trial

YOKE = {"W": 8, "a": 4, "b": 9, "s": 6.5, "H": 10, "p": 5, "e": 6, "t": 4, "u": 5}
LINK = {"W": 8, "L": 16, "B": 7, "e": 6, "t": 4, "u": 4}
DISK = {"R": 10, "H": 7, "b": 7, "p": 3.5, "e": 6, "t": 4, "u": 4}


class ProbeTests(unittest.TestCase):
    def test_no_candidate_names_in_first_request_and_no_implicit_dispatch(self):
        wire = concepts.jobs()[0][2]
        for text in ("crank", "yoke", "eccentric", "cam", "linkage"):
            self.assertNotIn(text, (wire["input"] + wire["instructions"]).lower())
        with (
            TemporaryDirectory() as tmp,
            patch.object(concepts.mount_concepts, "_collect") as send,
        ):
            root = Path(tmp) / "probe"
            for fn, budget in (
                (concepts.run, 16),
                (concepts.draw, 77),
                (concepts.revise, 77),
            ):
                for flag, cents in (
                    (True, float(budget)),
                    (1, budget),
                    (False, budget),
                    (True, budget + 1),
                ):
                    with self.assertRaises(ValueError):
                        fn(root, consent=flag, cents=cents)
            with (
                patch.object(concepts, "selection", return_value={"concepts": []}),
                self.assertRaisesRegex(ValueError, "unreviewed"),
            ):
                concepts.draw(root, consent=True, cents=77)
            send.assert_not_called()

    def test_perturbation_and_interface_failures(self):
        for kind, d, changed, reason in (
            ("yoke", YOKE, {"s": 6.25}, "slot_end"),
            ("yoke", YOKE, {"e": 6.05}, "stroke"),
            ("disk", DISK, {"R": 9.5}, "web"),
            ("disk", DISK, {"H": 6.5}, "contact_runoff"),
            ("link", LINK, {"L": 14.2}, "rod_angle"),
            ("link", LINK, {"t": 8, "u": 8}, "envelope"),
        ):
            row = checks.bounds(kind, {**d, **changed}, perturbed=True)
            self.assertIn(reason, row["failures"])
        for bad in ({"W": True}, {"p": 5.01}, {"extra": 1}, {"e": float("nan")}):
            with self.assertRaises(ValueError):
                checks.validate("yoke", {**YOKE, **bad})

    def test_timing_and_stroke(self):
        for e in (5.95, 6, 6.05):
            angle = checks.take_up(e)
            self.assertGreater(angle, 3)
            self.assertAlmostEqual(e * (1 - math.cos(math.radians(angle))), 0.1)
        for kind, d in zip(concepts.KINDS, (YOKE, DISK, LINK), strict=True):
            xs = []
            for i in range(361):
                x, y, phi = checks.pose(kind, d, math.radians(i))
                length = d["L"] if kind == "link" else d["p"]
                xs.append(x + length * math.cos(phi))
                self.assertAlmostEqual(y + length * math.sin(phi), 0)
            self.assertAlmostEqual(max(xs) - min(xs), 12)
            self.assertEqual(xs.index(min(xs)), 180)
            self.assertTrue(all(xs[i] > xs[i + 1] for i in range(180)))
            self.assertTrue(all(xs[i] < xs[i + 1] for i in range(180, 360)))

    def test_margin_is_a_separate_gate(self):
        for kind, d, reason in (
            ("link", {**LINK, "L": 15}, "rod_angle"),
            ("yoke", YOKE, "slot_end"),
            ("disk", DISK, "contact_runoff"),
        ):
            self.assertFalse(checks.bounds(kind, d, perturbed=True)["failures"])
            self.assertIn(
                reason, checks.bounds(kind, d, perturbed=True, margin=True)["failures"]
            )

    def test_ranking_excludes_rejected_and_requires_all_entries(self):
        row = {"status": "pass", "volume_mm3": 30, "pieces": 2}
        rows = {
            "link": row,
            "disk": {**row, "pieces": 1},
            "yoke": {"status": "rejected"},
        }
        self.assertEqual(checks.rank(rows), ["disk", "link"])
        with self.assertRaises(ValueError):
            checks.rank({"link": row})

    def test_real_step_poses_and_tampering(self):
        with TemporaryDirectory() as tmp:
            for kind, d in zip(concepts.KINDS, (YOKE, DISK, LINK), strict=True):
                folder = Path(tmp) / kind
                report = trial.evaluate(folder, kind, d)
                self.assertEqual(report["status"], "pass")
                audit = loads((folder / "audit.json").read_bytes())
                self.assertEqual(report["poses"], 24)
                evidence = audit["evidence"]
                if kind in ("disk", "yoke"):
                    gap = evidence["samples"][1][
                        "roller" if kind == "yoke" else "release"
                    ]
                    previous = gap["nearest_mm"]
                    gap["nearest_mm"] = [[0, 0, 0], [gap["distance_mm"], 0, 0]]
                    with self.assertRaises(ValueError):
                        trial.verify(audit["request"], evidence)
                    gap["nearest_mm"] = previous
                evidence["samples"][3]["output_mm"][0] += 0.1
                with self.assertRaises(ValueError):
                    trial.verify(audit["request"], evidence)
                evidence["samples"].pop()
                with self.assertRaises(ValueError):
                    trial.verify(audit["request"], evidence)
