import base64
import json
import math
import subprocess
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import attachment, construction, exchange, history, package, session
from data_gen.strict import key, loads

from .test_language import DISK, HOLES, TASK
from .test_session import HOLE, STOCK
from .test_session import TASK as PLATE


class ExportHistory(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_formula_lineage_and_private_revisions(self):
        abandoned = {**HOLES, "id": "abandoned"}
        actions = iter(
            [
                {"tool": "build", "program": [DISK, HOLES]},
                {"tool": "build", "program": [DISK, abandoned]},
                {"tool": "restore", "turn": 1},
                {"tool": "edit", "steps": [HOLES]},
                {"tool": "submit"},
            ]
        )
        root = self.root / "trial"
        result = session.run(TASK, root, lambda _: next(actions), "private_author", 5)
        self.assertEqual(result["status"], "passed_checks")
        revisions = loads((root / "revisions.json").read_bytes())
        self.assertEqual(revisions["active_turn"], 4)
        self.assertEqual(revisions["events"][-1]["parent_turn"], 1)
        self.assertEqual(revisions["events"][1]["program"], [DISK, abandoned])
        evidence = loads((root / "evidence.json").read_bytes())
        self.assertEqual(key(revisions), evidence["revision_id"])
        copied = self.root / "renamed.step"
        copied.write_bytes((root / "model.step").read_bytes())
        data = history.recover(copied, replay=True)
        self.assertEqual(data, loads((root / "model.step.json").read_bytes()))
        self.assertEqual(data["step_sha256"], result["step_sha256"])
        for private in ("private_pin", "private_author", "abandoned", "private_land"):
            self.assertNotIn(private, json.dumps(data))
        record = data["history"]
        self.assertEqual(record["source"]["program"], [DISK, HOLES])
        self.assertEqual(len(record["tested_settings"]), 8)
        effects = {r["parameter"]: r["delta"] for r in record["edit_effects"]}
        self.assertEqual(effects["count"]["boundary_euler"], -4)
        self.assertAlmostEqual(effects["pitch"]["volume_mm3"], 0)
        pattern = record["construction_graph"][1]
        self.assertEqual(pattern["operations"], [1, 2, 3, 4])
        self.assertEqual(pattern["parameters"], ["count", "diameter", "pitch"])
        self.assertEqual(len(record["operations"]), 5)
        graph = record["brep"]
        self.assertEqual(graph["surface_counts"]["Cylinder"], 5)
        self.assertTrue(all(len(e["face_uses"]) == 2 for e in graph["edges"]))
        self.assertTrue(
            any(e["face_uses"][0] == e["face_uses"][1] for e in graph["edges"])
        )
        inner = [f for f in graph["faces"] if f.get("cylinder", {}).get("inward")]
        self.assertEqual(len(inner), 4)
        self.assertEqual(
            {
                c["operation_index"]
                for f in inner
                for c in f["sampled_support"]["candidates"]
            },
            {1, 2, 3, 4},
        )
        edited = construction.probe(record, {"count": 6, "diameter": 6})
        preview = session.measure(**edited, regions=[], root=self.root)
        self.assertEqual(preview["status"], "pass")
        self.assertAlmostEqual(
            preview["facts"]["volume_mm3"], 8 * math.pi * (1600 - 54)
        )
        with self.assertRaises(ValueError):
            construction.probe(record, {"count": 7})

    def test_catalog_graph_replay_edit_and_swapped_files(self):
        files = package.build("bushing", {"bore": 16, "length": 28, "flange": 4})
        root = self.root / "part"
        package.publish(root, files)
        step = root / "model.step"
        data = history.recover(step, replay=True)
        self.assertEqual(len(data["history"]["edit_effects"]), 6)
        self.assertEqual(
            data["history"]["intent"]["proposed"]["material"], "Bearing bronze"
        )
        edited = construction.probe(data["history"], {"length": 40})
        self.assertAlmostEqual(edited["bounds"][2], -40)
        self.assertEqual(edited["program"][0]["shape"][4], 40)
        (root / "model.step.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "companion"):
            history.recover(step)
        with self.assertRaisesRegex(ValueError, "replay mismatch"):
            package.verify(root)
        bare, record = attachment.extract(files["model.step"])
        with self.assertRaises(ValueError):
            attachment.extract(files["model.step"] + b" ")
        with self.assertRaises(ValueError):
            attachment.extract(bare)
        for incomplete in (
            {**record, "units": {}},
            {**record, "construction_graph": []},
            {**record, "qualification": {"manufacturing_qualified": True}},
        ):
            with self.assertRaises(ValueError):
                attachment.extract(attachment.attach(bare, incomplete))
        record["brep"]["faces"][0]["area_mm2"] += 42
        tampered = self.root / "edited.step"
        tampered.write_bytes(attachment.attach(bare, record))
        with self.assertRaises((ValueError, subprocess.SubprocessError)):
            history.recover(tampered, replay=True)

    def test_component_records(self):
        files = exchange.assembly(32)
        manifest = loads(files["manifest.json"])
        self.assertEqual(len(manifest["histories"]), 4)
        for name, companion in manifest["histories"].items():
            step = self.root / name
            step.write_bytes(files[name])
            data = history.recover(step, replay=True)
            self.assertEqual(data, loads(files[companion]))
            record = data["history"]
            self.assertEqual(record["role"] + ".step", name)
            self.assertEqual(record["design_id"], manifest["design_id"])
            self.assertTrue(record["intent"]["assembly_interfaces"])
            self.assertTrue(record["intent"]["measured_fit"]["accepted"])
        (self.root / "shaft.step.json").write_bytes(files["cover.step.json"])
        with self.assertRaises(ValueError):
            history.recover(self.root / "shaft.step")

    def test_program_history(self):
        doc = exchange.document("guide")
        files = exchange.program_files("guide", doc["program"])
        record = loads(files["model.step.json"])["history"]
        self.assertEqual(len(record["tested_settings"]), 6)
        self.assertEqual(record["source"]["axes"], doc["parameters"])
        self.assertEqual(
            record["construction_graph"][-1]["parameters"], ["offset", "width"]
        )
        self.assertEqual(
            record["source"]["program"][-1]["shape"], doc["program"][-1]["shape"]
        )

    def test_missing_or_oversize_attachment_blocks_export(self):
        raw = b"x" * (attachment.LIMIT + 1)
        bad = (
            attachment.HEADER
            + attachment.MARKER
            + attachment.digest(raw).encode()
            + b"\n"
            + base64.b64encode(zlib.compress(raw))
            + b"\n*/\n"
        )
        with self.assertRaises(ValueError):
            attachment.extract(bad)
        with patch("data_gen.cad.history._worker", side_effect=ValueError):
            grid, spec = session.validate(PLATE)
            result = session.evaluate([STOCK, HOLE], grid, spec, self.root)
        self.assertEqual(result["status"], "unverified")
        self.assertFalse((self.root / "model.step").exists())
        self.assertFalse((self.root / "model.step.json").exists())
