"""Production sampling and authorization invariants; never use live inference."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.strict import key
from ops import scale_pilot as pilot


class Scale(unittest.TestCase):
    def test_design(self):
        frozen = pilot.plan()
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
