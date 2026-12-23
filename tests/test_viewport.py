import hashlib
import json
import unittest
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import defect_audit, session, viewport

from .test_session import HOLE, STOCK, TASK


class ViewportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_camera_contract(self):
        for query in [
            None,
            {"zoom": True},
            {"zoom": 33},
            {"focus_mm": [0, 0, float("nan")]},
            {"direction": [0] * 3},
            {"edges": 1},
            {"filename": "output"},
        ]:
            with self.subTest(query=query), self.assertRaises(ValueError):
                viewport.camera(query)

    def test_offline_visual_revision(self):
        requests = []

        def author(req):
            requests.append(req)
            if len(requests) == 1:
                return {"tool": "build", "program": [STOCK], "camera": {}}
            if len(requests) == 2:
                return {
                    "tool": "build",
                    "program": [STOCK, HOLE],
                    "camera": {
                        "direction": [0, 0, 1],
                        "zoom": 2,
                        "focus_mm": [15, 10, 3],
                    },
                }
            return {"tool": "submit"}

        author.visual_feedback = True
        folder = self.root / "design"
        result = session.run(TASK, folder, author, "control", 3)
        self.assertEqual(result["status"], "passed_checks")
        for i in (1, 2):
            turn = folder / f"turn-{i}"
            view = requests[i]["feedback"]["viewport"]
            self.assertNotIn("step_sha256", view)
            self.assertNotIn("secret_witness", json.dumps(requests[i]))
            image = bytes.fromhex(view["png_hex"])
            self.assertEqual(image, (turn / "view.png").read_bytes())
            self.assertTrue(image.startswith(b"\x89PNG"))
            offset = image.index(b"IDAT")
            length = int.from_bytes(image[offset - 4 : offset], "big")
            rgb = zlib.decompress(image[offset + 4 : offset + 4 + length])
            width = int.from_bytes(image[16:20], "big")
            # Top view is the third panel, or the only one after the edit.
            center = (
                (viewport.SIDE // 2) * (3 * width + 1)
                + 1
                + 3 * (width - 1 - viewport.SIDE // 2)
            )
            self.assertEqual(rgb[center : center + 3] == bytes([245, 248, 252]), i == 2)
            report = json.loads((turn / "view.json").read_bytes())
            self.assertEqual(report["png_sha256"], hashlib.sha256(image).hexdigest())
            self.assertEqual(len(view["views"]), 6 if i == 1 else 1)
            self.assertTrue(
                all(v["visible_pixels"] > 0 for v in view["views"].values())
            )
        step = turn / "preview/part.step"
        r, repeat = viewport.inspect(
            step, {"direction": [0, 0, 1], "zoom": 2, "focus_mm": [15, 10, 3]}
        )
        self.assertEqual(repeat, image)
        self.assertEqual(r, report)
        with self.assertRaises(ValueError):
            viewport.inspect(step, expected="0" * 64)

    def test_centered_subpixel_plate_has_visible_side(self):
        thin = {**STOCK, "shape": ["box", 0, 0, 0, 100, 70, 0.1]}
        session.measure([thin], [0, 0, 0, 100, 70, 0.1], {}, [], self.root)
        report, _ = viewport.inspect(
            self.root / "preview/part.step", {"direction": [0, -1, 0]}
        )
        self.assertGreater(report["views"]["custom"]["visible_pixels"], 200)

    def test_default_author_cannot_request_pixels(self):
        with self.assertRaises(ValueError):
            session.act(
                {"tool": "build", "program": [STOCK], "camera": {}},
                [],
                TASK["public"],
                self.root,
            )

    def test_overlap_requires_unique_witnesses(self):
        regions = [{"center": [0] * 3, "half_size": [s] * 3} for s in (2, 1)]
        self.assertEqual(len(defect_audit.match([[0] * 3], regions)), 1)
        self.assertEqual(defect_audit.match([[0] * 3, [2] * 3], regions), [0, 1])

    def test_registered_reference_suppresses_only_same_kind_at_same_location(self):
        face = {"kind": "small_face", "point_mm": [0, 0, 0]}
        moved = {**face, "point_mm": [0, 0, 1]}
        edge = {**face, "kind": "short_edge"}
        self.assertEqual(
            defect_audit.new_points([face, moved, edge], [face]), [[0, 0, 1], [0, 0, 0]]
        )

    def test_campaign_closes_predictions_before_answers(self):
        dataset = self.root / "fixtures"
        manifest = dataset / "answers/run/manifest.json"
        manifest.parent.mkdir(parents=True)
        reference = dataset / "answers/references"
        reference.mkdir()
        base = hashlib.sha256(b"base").hexdigest()
        sample = hashlib.sha256(b"sample").hexdigest()
        (reference / f"{base}.step").write_bytes(b"base")
        (dataset / "sample.step").write_bytes(b"sample")
        answer = {
            "case_id": "one",
            "candidate_sha256": sample,
            "reference_sha256": base,
            "defects": [
                {
                    "causal_edit": {"operator": "test"},
                    "region_of_interest_mm": {"center": [0] * 3, "half_size": [1] * 3},
                }
            ],
        }
        raw = json.dumps(answer).encode()
        case = {
            "case_id": "one",
            "sample_sha256": sample,
            "reference_sha256": base,
            "sample_path": "sample.step",
            "answer_path": "answer.json",
            "answer_sha256": hashlib.sha256(raw).hexdigest(),
            "defect_count": 1,
        }
        manifest.write_text(json.dumps({"cases": [case]}))
        out = self.root / "score"

        def scan(path, *, expected):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected)
            return {
                "findings": [{"point_mm": [0] * 3}] if expected == sample else []
            }, None

        with patch.object(defect_audit, "inspect", scan):
            with self.assertRaises(FileNotFoundError):
                defect_audit.run(manifest, out)
            self.assertEqual(
                len((out / "predictions.jsonl").read_text().splitlines()), 2
            )
            self.assertFalse((out / "score.json").exists())
            (dataset / "answer.json").write_bytes(raw)
            result = defect_audit.run(manifest, self.root / "next")
            self.assertEqual(result["localized"], 1)
            self.assertEqual(result["controls_flagged"], 0)
            with self.assertRaises(ValueError):
                defect_audit.run(manifest, dataset / "output")
