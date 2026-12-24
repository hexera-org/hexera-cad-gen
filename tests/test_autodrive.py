import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.cad import fourbar
from ops import autodrive_audit as audit
from ops import autodrive_checks as checks
from ops import autodrive_fits as fits
from ops import autodrive_pilot as pilot
from ops import autodrive_repair as repair
from ops import autodrive_review as review
from ops.mechanical_vision import make


class CompetitionTests(unittest.TestCase):
    def test_no_implicit_inference_or_uncertain_repair(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            root = Path(tmp) / "study"
            for flag, cap in [(1, 104), (False, 104), (True, 104.0), (True, 105)]:
                for fn in (pilot.run, repair.run):
                    with self.assertRaises(ValueError):
                        fn(root, consent=flag, cents=cap)
            with self.assertRaises(ValueError):
                pilot.run(pilot.ROOT, consent=True, cents=104)
            with ledger.session(root, pilot.plan()) as book:
                book.state["calls"] = [
                    ledger.reserve([], book.state["limits"], 2048)
                ] * 2
                ledger.checkpoint(book.path, book.state)
            with self.assertRaises(ledger.Halt):
                repair.run(root, consent=True, cents=104)
            with self.assertRaises(FileExistsError):
                pilot.run(root, consent=True, cents=104)
            send.assert_not_called()

    def test_frozen_policy_and_ceiling(self):
        self.assertEqual(
            pilot.key(pilot.plan()),
            "dafd4ec0f1a328eef4713bc6304df677aa21587e76624bed5f770ab916836553",
        )
        limits = pilot.plan()["limits"]
        calls = []
        for _ in range(4):
            calls.append(ledger.reserve(calls, limits, 2048))
        self.assertLessEqual(ledger.totals(calls)["micro_usd"], 1040000)
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, limits, 2048)

    def test_only_one_dimension_and_never_a_replacement(self):
        answers = [
            {"dimensions": {"arm": 30}},
            {"dimensions": {"arm": 40, "pitch": 120}},
        ]
        for patch_ in (
            {"arm": True},
            {"arm": 40},
            {"arm": 32.23},
            {"pitch": 60},
            {"arm": 31, "pitch": 90},
            None,
        ):
            with self.assertRaises(ValueError):
                repair.apply(answers, patch_)
        revised = repair.apply(answers, {"arm": 35.2})
        self.assertEqual(revised[0], answers[0])
        self.assertEqual(revised[1]["dimensions"], {"arm": 35.2, "pitch": 120})
        self.assertEqual(answers[1]["dimensions"]["arm"], 40)
        with patch.object(review.product, "run") as build:
            self.assertEqual(
                review.evaluate(Path("unused"), None, 120, replay=False)["status"],
                "unverified",
            )
            build.assert_not_called()

    def test_both_pitches_and_worst_case_ranking(self):
        rows = {
            k: {"status": "pass", "score": v}
            for k, v in zip(
                ("0-120", "0-132", "1-120", "1-132"), (1, 10, 8, 9), strict=True
            )
        }
        self.assertEqual(review.rank(rows)[0]["case"], 1)
        with self.assertRaises(ValueError):
            review.rank({**rows, "0-132": {"status": "pass", "score": float("nan")}})
        rows["1-120"]["status"] = "unverified"
        self.assertEqual(review.rank(rows), [{"case": 0, "worst_score": 10}])
        rows["0-132"]["status"] = "rejected"
        self.assertFalse(review.rank(rows))
        with self.assertRaises(KeyError):
            review.rank({})

    def test_interior_box_extremum_not_caught_at_stops(self):
        box = [114, -3, -2, 161.8, 6, 2]
        self.assertLess(
            41.8 * math.cos(math.radians(25)) + 6 * math.sin(math.radians(25)), 42
        )
        exact = audit.rocker_margin(box, [120, 0], [-25, 25], 120)
        self.assertAlmostEqual(exact, 42 - math.hypot(41.8, 6))
        self.assertLess(exact, 0)
        m = fourbar.analyze([[0, 0], [0, 36], [120, 36], [120, 0]], [-25, 25], 45)
        self.assertLessEqual(checks.envelope(m, "rocker", box, 120), exact)
        loss = checks.proxy([[0.2, 0.2]] * 4, [32, 120, 40, 120])
        self.assertGreater(loss[0], loss[-1])

    def test_transverse_section_is_centroidal(self):
        with TemporaryDirectory() as tmp:
            step = make([("add", ["box", 10, 24, -1, 30, 3, 4])], Path(tmp) / "plate")
            row = audit.section(step.read_bytes(), [25, 25.5, 1], [1, 0, 0])
            self.assertAlmostEqual(row["area_mm2"], 12)
            self.assertAlmostEqual(row["in_plane_bending_i_mm4"], 9)

    def test_output_hole_is_not_the_output_corner(self):
        def pose(angle):
            x, y = 120 + 20 * math.cos(angle), 20 * math.sin(angle)
            return {
                "walls": {
                    "horn": [
                        {
                            "inward": True,
                            "axis": "z",
                            "radius_mm": 3,
                            "rims_mm": [[x, y, 1], [x, y, 5]],
                        }
                    ]
                }
            }

        angle = math.radians(25)
        r = {
            "members": {"horn": {"bounds": [0, 0, 1, 150, 40, 5]}},
            "assembly": pose(0),
            "motion": {
                "limits": [pose(-angle), pose(angle)],
                "summary": {"output_deg": [-25, 25]},
            },
        }
        points = checks.attachment_travel(r, 120)
        self.assertAlmostEqual(points[2][1] - points[1][1], 40 * math.sin(angle))
        r["motion"]["limits"][0]["walls"]["horn"][0]["rims_mm"][1][0] += 0.01
        with self.assertRaisesRegex(ValueError, "output attachment"):
            checks.attachment_travel(r, 120)

    def test_fit_study_separates_edits_from_pilot(self):
        settings = dict(fits.settings())
        self.assertEqual(len(settings), 10)
        for pitch in (120, 132):
            cases = [v for v in settings.values() if v["pitch"] == pitch]
            self.assertEqual(len(cases), 5)
            self.assertEqual(
                {round(v["bore_radius"] - v["pin_radius"], 3) for v in cases},
                {0.17, 0.2, 0.23},
            )
            self.assertTrue(
                all(
                    v["boss_radius"] - v["bore_radius"] > 2 and v["pin_radius"] > 2.5
                    for v in cases
                )
            )

    def test_repair_never_forwards_unreviewed_content(self):
        with (
            patch.object(repair.review, "restore", return_value=([{}, {}], {})),
            patch.object(pilot.astra_pilot, "metered") as send,
        ):
            with self.assertRaisesRegex(ValueError, "unreviewed"):
                repair.prepare(Path("unused"))
            send.assert_not_called()
