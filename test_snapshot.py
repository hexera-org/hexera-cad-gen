import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from forge.diagnostics import read_run, verified_snapshot
from forge.strict import loads


class ArchiveSnapshot(unittest.TestCase):
    def test_verified_bytes_not_reopened_by_path(self):
        source = Path(__file__).parent / "data/forge-v5-15.zip"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.zip"
            path.write_bytes(source.read_bytes())
            with verified_snapshot(path) as (z, rows):
                path.write_bytes(b"changed after verification")
                manifest = loads(z.read("manifest.json"))
                self.assertEqual(len(rows), len(manifest["cases"]))
                self.assertEqual(rows[0]["child"], manifest["cases"][0]["child"])
                self.assertTrue(
                    z.read(rows[0]["id"] + "/part.step").startswith(b"ISO-10303-21;")
                )

    def test_reject_expansion_and_duplicates_before_reading_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.zip"
            with ZipFile(path, "w") as z:
                z.writestr("sha256.json", b"{}")
                z.writestr("oversized", b"abcd")
            for name, maximum in [
                ("MAX_BUNDLE", 10),
                ("MAX_TOTAL", 5),
                ("MAX_MEMBER", 3),
            ]:
                with (
                    patch("forge.diagnostics." + name, maximum),
                    patch.object(ZipFile, "read", side_effect=AssertionError),
                    self.assertRaisesRegex(ValueError, "budget"),
                ):
                    read_run(path)
            with ZipFile(path, "a") as z, self.assertWarns(UserWarning):
                z.writestr("sha256.json", b"{}")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_run(path)
