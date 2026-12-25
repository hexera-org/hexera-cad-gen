import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.strict import key
from ops import redesign_pilot as pilot
from ops import redesign_reserve as reserve
from ops import redesign_review as review
from ops import redesign_stress as stress_test


class RedesignTests(unittest.TestCase):
    def test_cost_and_single_use(self):
        calls = []
        for _ in range(8):
            calls.append(ledger.reserve(calls, pilot.LIMITS, 2048))
        self.assertEqual(ledger.totals(calls)["micro_usd"], 1228800)
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, pilot.LIMITS, 1)
        frozen = {"limits": pilot.LIMITS, "wires": [str(k) for k in range(8)]}
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot, "prepare", return_value=({}, [(4, 0, {})] * 8, frozen)),
            patch.object(
                pilot.astra_pilot, "metered", side_effect=ledger.Halt("stop")
            ) as send,
        ):
            out = Path(tmp) / "pilot"
            for flag, cents, expected in [
                (False, 123, key(frozen)),
                (True, 123.0, key(frozen)),
                (1, 123, key(frozen)),
                (True, 124, key(frozen)),
                (True, 123, "other"),
            ]:
                with self.assertRaises(ValueError):
                    pilot.run(
                        Path("/source"),
                        Path("/loads"),
                        out,
                        consent=flag,
                        cents=cents,
                        expected=expected,
                    )
            send.assert_not_called()
            for error in (ledger.Halt, FileExistsError):
                with self.assertRaises(error):
                    pilot.run(
                        Path("/source"),
                        Path("/loads"),
                        out,
                        consent=True,
                        cents=123,
                        expected=key(frozen),
                    )
            send.assert_called_once()

    def test_only_two_profiles(self):
        source = {
            "dimensions": {"arm": 30, "web_width": 3},
            "parts": [
                {
                    "name": name,
                    "program": [
                        {
                            "id": name + "_web",
                            "op": "add",
                            "shape": ["box", -1.5, 0, 2, 3, 30, 4],
                        }
                    ],
                }
                for name in ("lever", "horn", "rod")
            ],
        }
        before = key(source)
        changed = pilot.apply(source, {"stations": [[0, 6], [10, 5], [30, 4]]})
        baseline, reduced = stress_test.reduced(
            source, {"stations": [[0, 6], [10, 5], [30, 4]]}
        )
        self.assertEqual(baseline, changed)
        self.assertEqual(reduced["parts"][2], changed["parts"][2])
        for old, new in zip(changed["parts"][:2], reduced["parts"][:2], strict=True):
            a, b = (part["program"][0]["shape"] for part in (old, new))
            self.assertEqual(a[:6], b[:6])
            self.assertEqual(a[7::2], b[7::2])
            self.assertEqual(b[6::2], [2.975, 2.475, 1.975, -1.975, -2.475, -2.975])
        self.assertEqual(key(source), before)
        self.assertEqual(changed["parts"][2], source["parts"][2])
        for p, x in zip(changed["parts"][:2], (0, "$pitch"), strict=True):
            self.assertEqual(
                p["program"][0]["shape"],
                [
                    "profile",
                    x,
                    0,
                    2,
                    4,
                    6,
                    3,
                    0,
                    2.5,
                    10,
                    2,
                    30,
                    -2,
                    30,
                    -2.5,
                    10,
                    -3,
                    0,
                ],
            )
        for rows in (
            [],
            [[0, 3], [30, 2]],
            [[0, 5], [31, 5]],
            [[0, True], [30, 5]],
            [[0, 5.11], [30, 5]],
            [[0, 5], [1, 4], [30, 4]],
            [[0, 5], [15, 4], [30, 3]],
            [[0, 5], [30, 8]],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                pilot.apply(source, {"stations": rows})
        with self.assertRaises(ValueError):
            pilot.apply(source, {"stations": [[0, 6], [30, 4]], "pitch": 120})

    def test_extrema_between_stations(self):
        for rows in (
            [[0, 6], [20, 3.6], [30, 3.6]],
            [[0, 6.5], [30, 3]],
            [[0, 4], [30, 4]],
            [[0, 4], [8, 5], [30, 4]],
        ):
            result = review.peak(rows)

            def stress(y, stations=rows):
                width = review.width_at(stations, y)
                return (
                    20
                    / 30
                    / 4
                    * (math.tan(math.radians(25)) / width + 6 * (30 - y) / width**2)
                )

            dense = max(stress(5.5 + 19 * i / 10000) for i in range(10001))
            self.assertAlmostEqual(result["limit_n"], 160 / dense, delta=0.01)
            self.assertLessEqual(result["limit_n"], 160 / dense + 1e-7)

    def test_pair_ranking(self):
        rows = {
            f"{i}-{style}-{label}": {"status": "reject"}
            for i in pilot.PARENTS
            for style in range(4)
            for label in ("nominal", "edit")
        }
        for style, cost in enumerate((0.3, 0.1, 0.2, 0.2)):
            for label in ("nominal", "edit"):
                rows[f"4-{style}-{label}"] = {
                    "status": "pass",
                    "added_g": cost,
                    "limit_n": 122 + style,
                }
        rows["4-1-edit"] = {"status": "unverified"}
        self.assertEqual(
            [v["attempt"] for v in review.rank(rows)["4"]], ["4-3", "4-2", "4-0"]
        )
        self.assertEqual(review.rank(rows)["7"], [])

    def test_width_reserve_is_not_a_repair(self):
        profile = [[0, 5], [30, 5]]
        before = key(profile)
        data = reserve.sensitivity(profile)
        self.assertEqual(before, key(profile))
        self.assertGreater(data["max_uniform_loss_mm"], 0)
        minimum = 5 - data["max_uniform_loss_mm"]
        self.assertAlmostEqual(
            review.peak([[0, minimum], [30, minimum]])["limit_n"], pilot.TARGET
        )
        self.assertLess(data["reduced_n"]["0.05"], data["reduced_n"]["0.01"])
        self.assertEqual(
            reserve.sensitivity([[0, 3], [30, 3]])["max_uniform_loss_mm"], 0
        )

    def test_internal_maximum_is_not_just_a_station(self):
        stations = [[0, 5.8], [20, 3], [30, 3]]
        result = review.peak(stations)
        self.assertTrue(5.5 < result["station_mm"] < 20)
        self.assertLess(
            result["limit_n"],
            160 / (20 / 30 / 4 * (math.tan(math.radians(25)) / 3 + 60 / 9)),
        )
