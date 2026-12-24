"""Production sampling and authorization invariants; never use live inference."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.strict import key
from ops import scale_pilot as pilot
from ops import scale_report
from ops import scale_review as review


class Scale(unittest.TestCase):
    def test_frozen_schema_after_compiler_upgrade(self):
        from tests.test_product import sample

        recipe = sample()
        recipe["dimensions"].update(pitch="=2*width", width=6)
        args = (recipe, "housing", {"width": 6}, {"width": 8})
        with self.assertRaisesRegex(ValueError, "finite number"):
            review.scale_checks.validate(*args)
        review.scale_checks.validate(*args, derived_study=True)

    def test_posthoc_probe_cannot_promote(self):
        case = {"status": "checks", "failures": ["rotor member"]}
        report = {"members": {"disc": {}}}
        case["product_id"] = key(report)
        initial = key(case)
        with (
            patch.object(
                review.critic,
                "_artifact",
                return_value=review.attachment.encode(report),
            ),
            patch.object(
                scale_report.vehicle_checks,
                "rotor",
                return_value={"tracks_mm": [[100, 155], [103, 155]]},
            ) as check,
        ):
            probe = scale_report.diagnostic(None, "rotor", {"vanes": 26}, case)
            self.assertEqual(probe["status"], "geometry_only")
            self.assertEqual(key(case), initial)
            self.assertIsNone(
                scale_report.diagnostic(
                    None, "rotor", {}, dict(case, failures=["pad margin"])
                )
            )
            check.assert_called_once()

    def test_design(self):
        frozen = pilot.plan()
        self.assertEqual(
            key(frozen),
            "f73215581a9e2723a74a10e492770aa9c9fd6b4dcc704269b09596cf98be0318",
        )
        rows = frozen["cases"]
        self.assertEqual(len(rows), 60)
        self.assertEqual(
            len({pilot.wire(c["family"], c["round"])["input"] for c in rows}), 60
        )
        for c in rows:
            self.assertNotEqual(c["nominal"], {**c["nominal"], **c["edit"]})
            self.assertTrue(c["edit"].keys() <= c["nominal"].keys())
        calls = []
        for _ in pilot.FAMILIES:
            calls.append(ledger.reserve(calls, pilot.LIMITS, 2048))
        self.assertEqual(ledger.totals(calls)["micro_usd"] * pilot.ROUNDS, 15360000)
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, pilot.LIMITS, 2048)

    def test_no_retry(self):
        digest = key(pilot.plan())
        with (
            TemporaryDirectory() as work,
            patch.object(
                pilot.astra_pilot, "metered", side_effect=ledger.Halt("stop")
            ) as send,
        ):
            root = Path(work) / "pilot"
            for approval, amount, expected in (
                (False, 1536, digest),
                (True, 1535, digest),
                (True, 1536, "wrong"),
            ):
                with self.assertRaises(ValueError):
                    pilot.run(root, consent=approval, cents=amount, expected=expected)
            send.assert_not_called()
            with self.assertRaises(ledger.Halt):
                pilot.run(root, consent=True, cents=1536, expected=digest)
            with self.assertRaises(FileExistsError):
                pilot.run(root, consent=True, cents=1536, expected=digest)
            send.assert_called_once()

    def test_paired_yield(self):
        entry = {
            "state": "settled",
            "input": 500,
            "output": 500,
            "micro_usd": 37500,
            "answer": {},
            "elapsed_ms": 30,
        }
        passed = {"status": "pass", "failures": [], "members": 8, "product_id": "a"}
        rejected = {**passed, "status": "checks", "failures": ["gap"]}
        data = review.stats(
            [
                (entry, passed, passed),
                (entry, passed, rejected),
                (entry, rejected, rejected),
            ]
        )
        self.assertEqual(data["calls"], 3)
        self.assertEqual(data["distinct_recipes"], 1)
        self.assertEqual(data["histories"], 48)
        self.assertEqual(data["nominal"], 2)
        self.assertEqual(data["both"], 1)
        self.assertEqual(data["failure_cases"], {"checks: gap": 2})
        self.assertEqual(data["micro_usd_per_pass"], 112500)

    def test_no_partial_output_credit(self):
        entry = {"case": ["rotor", 0], "provider_status": "incomplete", "answer": None}
        with patch.object(review.product, "run") as build:
            self.assertEqual(
                review.trial(None, entry, True, replay=False)["status"], "response"
            )
            entry.update(
                provider_status="completed", answer={"dimensions": {"vanes": 36}}
            )
            self.assertEqual(
                review.trial(None, entry, True, replay=False)["status"], "schema"
            )
            build.assert_not_called()
