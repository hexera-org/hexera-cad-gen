import io
import unittest
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from ops import package_audit as audit
from ops import production


class PackageAuditTests(unittest.TestCase):
    def test_audit_failure_stops_publication(self):
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            (root / "review").mkdir()
            stack.enter_context(patch("ops.assembly_vision.report", return_value=[]))
            stack.enter_context(patch("ops.production_metadata.export"))
            stack.enter_context(
                patch("ops.production_panel.run", return_value={"roles": {}})
            )
            publish = stack.enter_context(patch.object(production, "publish"))
            with self.assertRaisesRegex(ValueError, "missing or oversized"):
                production.finish(root, {}, {"status": "reviewed"}, root / "latest")
            publish.assert_not_called()
            self.assertFalse((root / "review/Hexera.zip").exists())

    def archive(self, payload, manifest):
        buf = io.BytesIO()
        with ZipFile(buf, "w") as z:
            for path, data in payload.items():
                z.writestr(path, data)
            z.writestr("SHA256SUMS", manifest)
        return ZipFile(buf)

    def test_exact_inventory_and_payloads(self):
        digest = sha256(b"abc").hexdigest()
        line = digest + "  a.step\n"
        with self.archive({"a.step": b"abc"}, line) as z:
            self.assertEqual(audit.hashes(z), {"a.step": digest})
        for payload, manifest in [
            ({"a.step": b"bad"}, line),
            ({"a.step": b"abc"}, line * 2),
            ({"a.step": b"abc", "extra": b"0"}, line),
            ({"../other": b"abc"}, digest + "  ../other\n"),
        ]:
            with self.archive(payload, manifest) as z, self.assertRaises(ValueError):
                audit.hashes(z)

    def test_refuses_hash_substitution_and_invalid_zip(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.zip"
            path.write_bytes(b"incomplete")
            with self.assertRaisesRegex(ValueError, "package hash"):
                audit.run(path, "0" * 64)
            with self.assertRaisesRegex(ValueError, "invalid review"):
                audit.run(path)

    def test_sidecar_uses_member_not_parent_and_no_promotion(self):
        files = {"Compact/hub.step": "part", "Compact/hub.step.json": "metadata"}
        record = {**audit.HOLD, "sha256": "part", "assembly_sha256": "parent"}
        self.assertEqual(len(audit.check_steps(files, lambda _: record)), 1)
        with self.assertRaisesRegex(ValueError, "unbound"):
            audit.check_steps(
                files,
                lambda _: {**record, "sha256": "parent", "assembly_sha256": "part"},
            )
        with self.assertRaisesRegex(ValueError, "release"):
            audit.check_steps(
                files, lambda _: {**record, "manufacturing_qualified": True}
            )
        with self.assertRaisesRegex(ValueError, "promotion"):
            audit.check_steps(
                {"PlatePilot/a.step": "part", "PlatePilot/a.step.json": "meta"},
                lambda _: {**record, "promoted": True},
            )
        with self.assertRaisesRegex(ValueError, "sidecar"):
            audit.check_steps({"part.step": "value"}, lambda _: record)
