import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import ledger
from data_gen.strict import key
from ops import flange_access as access
from ops import flange_pilot as pilot


class FlangeServiceTests(unittest.TestCase):
    def test_authorization_and_no_retry(self):
        calls = []
        for _ in range(4):
            calls.append(ledger.reserve(calls, pilot.LIMITS, 2048))
        self.assertEqual(ledger.totals(calls)["micro_usd"] * 4, 4096000)
        with self.assertRaises(ledger.Halt):
            ledger.reserve(calls, pilot.LIMITS, 1)
        bodies = [{"i": i} for i in range(16)]
        frozen = {"wires": list(map(key, bodies))}
        with (
            TemporaryDirectory() as tmp,
            patch.object(pilot, "prepare", return_value=(bodies, frozen)),
            patch.object(
                pilot.astra_pilot, "metered", side_effect=ledger.Halt("stop")
            ) as send,
        ):
            d = Path(tmp)
            args = (d / "campaign", d / "margin", d / "access", d / "out")
            for flag, cents, expected in [
                (False, 410, key(frozen)),
                (1, 410, key(frozen)),
                (True, 410.0, key(frozen)),
                (True, 411, key(frozen)),
                (True, 410, "other"),
            ]:
                with self.assertRaises(ValueError):
                    pilot.run(*args, consent=flag, cents=cents, expected=expected)
            send.assert_not_called()
            for error in (ledger.Halt, FileExistsError):
                with self.assertRaises(error):
                    pilot.run(*args, consent=True, cents=410, expected=key(frozen))
            send.assert_called_once()

    def test_access_must_cover_neighbors(self):
        request = {
            "centers": [[18, 0]],
            "signatures": dict.fromkeys(("pin", "bolt_0", "nut_0", "bolt_1")),
        }
        clear = {
            "distance_mm": 1,
            "nearest_mm": [[0, 0, 0], [0, 0, 1]],
            "overlap_mm3": 0,
        }
        station = {k: {"pin": clear, "bolt_1": clear} for k in ("upper", "lower")}
        evidence = {"request_id": key(request), "stations": [station]}
        self.assertEqual(access.verify(request, evidence), [])
        station["upper"]["pin"] = {
            "distance_mm": 0,
            "nearest_mm": [[0, 0, 0]] * 2,
            "overlap_mm3": 0.5,
        }
        self.assertEqual(access.verify(request, evidence)[0]["part"], "pin")
        del station["lower"]["bolt_1"]
        with self.assertRaises(ValueError):
            access.verify(request, evidence)
