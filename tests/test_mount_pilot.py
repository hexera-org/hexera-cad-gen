import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from ops import mount_checks as checks
from ops import mount_geometry as geometry
from ops import mount_pilot as pilot


def example():
    studs = sorted(checks.corners(24, 40))
    return {
        "base": [144, 104, 8],
        "slide": [100, 96, 8],
        "studs": [list(point) for point in studs],
        "base_cuts": [[x, y, 3] for x, y in checks.corners(64, 44)]
        + [[x, y, 2.5] for x, y in studs]
        + [[-10, 10, 0, 6]],
        "slide_cuts": [[0, 0, 12]]
        + [[x, y, 2] for p in (16, 23) for x, y in checks.corners(p, p)]
        + [[x - 10, x + 10, y, 3] for x, y in studs],
    }


class MountTests(unittest.TestCase):
    def test_decimal_web_at_limit_and_just_below(self):
        size = [80, 60, 6]
        left = [-25, -5.1, 0, 3.35]
        right = [5.1, 25, 0, 3.35]
        self.assertTrue(checks._webs(size, [left, right], 3.5))
        right[0] = 5.0999999999
        self.assertFalse(checks._webs(size, [left, right], 3.5))

    def test_no_silent_reuse_of_incomplete_campaign(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            folder = Path(tmp) / "new"
            pilot.freeze(folder)
            with ledger.session(folder / "inference", pilot.plan()) as book:
                book.state["calls"].append(
                    ledger.reserve([], book.state["limits"], 2048)
                )
                ledger.checkpoint(book.path, book.state)
            with self.assertRaises(ledger.Halt):
                pilot.run(folder, consent=True, cents=31, finish=True)
            with self.assertRaises(ValueError):
                pilot.score(folder)
            send.assert_not_called()

    def test_capsule_distance_and_end_clearance(self):
        self.assertEqual(checks.web([-10, 10, 0, 3], [0, 8, 2]), 3)
        self.assertEqual(checks.web([-10, 10, 0, 3], [13, 25, 4, 2]), 0)
        self.assertTrue(checks.covers([-10, 10, 0, 3], 0, 0, 10, 3))
        self.assertFalse(checks.covers([-10, 9, 0, 3], 0, 0, 10, 3))

    def test_coverage_must_hold_at_both_limits(self):
        drawing = example()
        self.assertTrue(pilot._numeric(drawing))
        self.assertEqual(checks.inspect(pilot.BRIEFS[0], drawing), [])
        drawing["slide_cuts"][-1][1] -= 1
        drawing["base_cuts"][-1][0] += 1
        self.assertEqual(
            checks.inspect(pilot.BRIEFS[0], drawing), ["shaft_travel", "guide_travel"]
        )

    def test_no_charge_without_consent_or_with_altered_plan(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            root = Path(tmp) / "run"
            pilot.freeze(root)
            for consent, cents in ((False, 31), (True, 32), (1, 31), (True, 31.0)):
                with self.assertRaises(ValueError):
                    pilot.run(root, consent=consent, cents=cents)
            ledger.durable(root / "plan.json", {})
            with self.assertRaises(ValueError):
                pilot.run(root, consent=True, cents=31)
            send.assert_not_called()

    def test_non_numeric_response_is_not_an_edit(self):
        for value in (True, 301, "=2+2", None, {}, float("nan")):
            drawing = example()
            drawing["studs"][0][0] = value
            self.assertFalse(pilot._numeric(drawing))

    def test_registration_error_exposes_nominal_pass(self):
        drawing = example()
        brief = pilot.BRIEFS[0]
        self.assertFalse(checks.inspect(brief, drawing))
        before = checks.sensitivity(brief, drawing)
        self.assertEqual(len(before), 8)
        self.assertTrue(all(row["issues"] for row in before))
        self.assertAlmostEqual(
            min(row["guide_clearance_mm"] for row in before), 0.5 - 0.25 * 2**0.5
        )
        self.assertEqual(drawing, example())
        for s in drawing["slide_cuts"]:
            if len(s) == 4:
                s[3] = 3.5
        drawing["base_cuts"][-1][3] = 7
        self.assertEqual(checks.reserve_issues(brief, drawing), [])
        self.assertTrue(
            all(not r["issues"] for r in checks.sensitivity(brief, drawing))
        )
        self.assertEqual(checks.precision_issues(brief, drawing), [])
        drawing["slide_cuts"][-1][-1] = 3.35
        self.assertEqual(
            checks.precision_issues(brief, drawing), ["off_grid", "guide_reserve"]
        )

    def test_nominal_and_reserve_are_separate_campaigns(self):
        self.assertNotEqual(pilot.plan()["wires"], pilot.plan(pilot.BUFFERED)["wires"])
        for brief in pilot.BRIEFS:
            small = pilot.request(brief, pilot.BUFFERED)
            large = pilot.request(brief, pilot.EXTENDED)
            self.assertNotEqual(small["metadata"], large["metadata"])
            self.assertEqual(large["max_output_tokens"], 2048)
            self.assertEqual(small["instructions"], large["instructions"])
            self.assertEqual(
                pilot.request(brief)["input"],
                pilot.request(brief, pilot.BUFFERED)["input"],
            )

    def test_extended_campaign_cannot_use_smaller_authorization(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            folder = Path(tmp) / "run"
            pilot.freeze(folder, campaign=pilot.EXTENDED)
            with self.assertRaises(ValueError):
                pilot.run(folder, consent=True, cents=31)
            send.assert_not_called()

    def test_nonconforming_interface_rejected_before_build(self):
        with TemporaryDirectory() as tmp, patch.object(geometry, "audit") as build:
            for field in ("base_cuts", "slide_cuts", "studs"):
                drawing = example()
                drawing[field].pop()
                self.assertFalse(
                    pilot.evaluate(Path(tmp) / "case", pilot.BRIEFS[0], drawing)[
                        "passed"
                    ]
                )
            self.assertFalse(
                pilot.evaluate(Path(tmp) / "bad", pilot.BRIEFS[0], None)["passed"]
            )
            build.assert_not_called()

    def test_guide_stops_short_in_the_actual_solid(self):
        drawing = example()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stud = geometry.stud(folder, drawing, 0)
            slide, _, targets = geometry.plate(folder, drawing, "slide", 10)
            self.assertEqual(targets, 17)
            self.assertEqual(
                geometry.path(slide, stud, [-20, 0, 0])["path"]["status"], "clear"
            )
            shifted = checks.perturb(drawing, 0, 1)
            bad = folder / "bad"
            bad.mkdir()
            altered = geometry.plate(bad, shifted, "slide", 10)[0]
            result = geometry.path(altered, stud, [-20, 0, 0])
            self.assertEqual(result["path"]["status"], "interference")
