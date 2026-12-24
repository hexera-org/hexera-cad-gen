import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.strict import key
from ops import mount_screen as screen


class MountScreenTests(unittest.TestCase):
    def test_distinct_in_range_settings(self):
        for f in screen.FAMILIES:
            for i in range(screen.scale_pilot.ROUNDS):
                _, _, nominal, edit = screen.scale_pilot.task(f, i)
                settings = screen.settings(f, i)
                self.assertEqual(settings["edit"], edit)
                self.assertEqual(
                    len({key({**nominal, **changes}) for changes in settings.values()}),
                    3,
                )
                stress = settings["stress"]
                if f == "rotor":
                    self.assertTrue(24 <= stress["vanes"] <= 36)
                else:
                    self.assertEqual(stress, {"journal": 20, "bolts": 7})

    def test_stress_does_not_rescue_or_inflate_pair(self):
        good = {"product_id": "ok", "status": "pass"}
        bad = {"status": "build"}
        rows = [
            {"nominal": good, "edit": good, "stress": bad},
            {"nominal": bad, "edit": good, "stress": good},
        ]
        result = screen.summarize(rows)
        self.assertEqual(result["submissions"], 2)
        self.assertEqual(result["paired"], 1)
        self.assertEqual(result["all_three"], 0)
        self.assertEqual(result["built"], 4)

    def test_archive_untouched_and_replay_detects_drift(self):
        def restore(root, i, seen):
            return [
                {"case": [f, i], "answer": None, "provider_status": "incomplete"}
                for f in screen.FAMILIES
            ]

        with (
            TemporaryDirectory() as tmp,
            patch.object(screen.scale_pilot, "restore", restore),
            patch.object(screen.scale_pilot.astra_pilot, "metered") as send,
        ):
            root = Path(tmp) / "source"
            root.mkdir()
            out = Path(tmp) / "study"
            with self.assertRaises(ValueError):
                screen.run(root, root / "results")
            first = screen.run(root, out)
            self.assertEqual(first["summary"]["rotor"]["outcomes"], {"response": 30})
            self.assertEqual(
                first["screen_id"], screen.run(root, out, replay=True)["screen_id"]
            )
            with self.assertRaises(FileExistsError):
                screen.run(root, out)
            path = out / "screen.json"
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "diverged"):
                screen.run(root, out, replay=True)
            self.assertFalse(list(root.iterdir()))
            send.assert_not_called()

    def test_corrupt_export_is_not_a_design_rejection(self):
        entry = {
            "case": ["rotor", 1],
            "answer": {"parts": [{"name": "disc"}]},
            "provider_status": "completed",
        }
        with (
            patch.object(screen.scale_checks, "validate"),
            patch.object(screen.product, "run", side_effect=ValueError("bad STEP")),
            self.assertRaisesRegex(ValueError, "changed mounting product"),
        ):
            screen.evaluate(Path("unused"), entry, {}, {"product_id": "a"})
