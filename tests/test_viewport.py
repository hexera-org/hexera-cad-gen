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
            {"mode": "unknown"},
            {"mode": "compare"},
            {"detail": True},
            {"preset": "axis", "direction": [1, 0, 0]},
            {"cutaway": 1},
            {"extended": 1},
            {"cad_normals": True},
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
        self.assertEqual(result["visual_evidence"]["revision"], 2)
        self.assertEqual(result["visual_evidence"]["status"], "incomplete")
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
        self.assertIn("low_occupancy", report["views"]["custom"]["warnings"])
        self.assertEqual(report["status"], "incomplete")

    def test_stale_preview_after_unseen_edit(self):
        actions = iter(
            [
                {"tool": "build", "program": [STOCK], "camera": {}},
                {"tool": "edit", "steps": [HOLE]},
                {"tool": "submit"},
            ]
        )

        def propose(_):
            return next(actions)

        propose.visual_feedback = True
        result = session.run(TASK, self.root / "revision", propose, "test", 3)
        self.assertEqual(
            result["visual_evidence"],
            {"status": "reinspection_required", "revision": 2},
        )

    def test_sampling_policy(self):
        for label, opts, expected in [
            ("missing", {}, "visual_sample_required"),
            (
                "alternate",
                {"camera": {"preset": "full"}, "values": {"radius": 3}},
                "visual_sample_required",
            ),
            ("nominal", {"camera": {"preset": "full"}}, "passed_checks"),
        ]:
            with self.subTest(label=label):
                actions = iter(
                    [
                        {"tool": "build", "program": [STOCK, HOLE], **opts},
                        {"tool": "submit"},
                    ]
                )

                def propose(_, actions=actions):
                    return next(actions)

                propose.require_visual_sample = True
                propose.visual_feedback = True
                result = session.run(TASK, self.root / label, propose, "control", 2)
                self.assertEqual(
                    result["status"], expected, result.get("visual_evidence")
                )

    def test_detail_fallback_is_bounded(self):
        from data_gen.cad import view_worker

        with (
            patch.object(
                view_worker,
                "triangles",
                side_effect=[view_worker.MeshBudgetExceeded(), ("mesh", "faces")],
            ) as mesh,
            patch.object(view_worker.gmsh.model.mesh, "clear") as clear,
        ):
            self.assertEqual(view_worker.tessellate(1, True), ("mesh", "faces", True))
            clear.assert_called_once()
            mesh.assert_called_with(1, False)
            self.assertEqual(mesh.call_count, 2)

    def test_hidden_void_and_arbitrary_cut_plane(self):
        cavity = {"id": "void", "op": "cut", "shape": ["box", 10, 5, 1, 10, 10, 4]}
        session.measure([STOCK, cavity], TASK["public"]["bounds"], {}, [], self.root)
        step = self.root / "preview/part.step"
        report, _ = viewport.inspect(step, {})
        deep, _ = viewport.inspect(step, {"extended": True})
        self.assertEqual(report["mesh_sha256"], deep["mesh_sha256"])
        self.assertEqual(deep["extended"]["inner_shell_count"], 1)
        hit = deep["extended"]["review"][0]
        self.assertEqual(hit["kind"], "inner_shell")
        for x, y in zip(hit["point_mm"], [15, 10, 3], strict=True):
            self.assertAlmostEqual(x, y)
        self.assertEqual(report["coverage"]["total_faces"], 12)
        for item in report["coverage"]["followups"]:
            viewport.camera(item["camera"])
            self.assertIn(item["face"], report["coverage"]["unseen_ids"])
        full, _ = viewport.inspect(step, {"preset": "full", "mode": "faces"})
        self.assertEqual(len(full["panel_order"]), 14)
        self.assertEqual(full["coverage"]["unseen_count"], 6)
        self.assertEqual(full["mesh_sha256"], report["mesh_sha256"])
        self.assertEqual(report["coverage"]["unseen_count"], 6)
        self.assertEqual(report["status"], "incomplete")
        diag, _ = viewport.inspect(step, {"preset": "oblique", "mode": "normals"})
        self.assertEqual(len(diag["views"]), 8)
        self.assertEqual(diag["coverage"]["unseen_count"], 6)
        cut, _ = viewport.inspect(
            step,
            {"direction": [1, 1, 1], "mode": "depth", "detail": True, "cutaway": True},
        )
        self.assertEqual(cut["side"], 641)
        self.assertTrue(
            set(report["coverage"]["unseen_ids"]) - set(cut["coverage"]["unseen_ids"])
        )
        self.assertEqual(cut["status"], "incomplete")
        missed, _ = viewport.inspect(
            step, {"direction": [0, 0, 1], "focus_mm": [100, 100, 0]}
        )
        self.assertIn("empty", missed["views"]["custom"]["warnings"])

    def test_extended_wall_checks_material_not_open_slots(self):
        for name, cut, expected in [
            ("pocket", ["box", 5, 5, 0.2, 10, 10, 7], "fail"),
            ("slot", ["box", 5, 5, 3, 10, 0.2, 4], "pass"),
        ]:
            with self.subTest(name=name):
                root = self.root / name
                root.mkdir()
                session.measure(
                    [STOCK, {"id": name, "op": "cut", "shape": cut}],
                    TASK["public"]["bounds"],
                    {},
                    [],
                    root,
                )
                step = root / "preview/part.step"
                baseline, _ = viewport.inspect(step)
                deep, _ = viewport.inspect(step, extended=True)
                self.assertEqual(deep["findings"], baseline["findings"])
                checks = deep["extended"]
                self.assertEqual(checks["inner_shell_count"], 0)
                self.assertEqual(checks["wall_screen"]["status"], expected)
                if expected == "fail":
                    self.assertAlmostEqual(checks["review"][0]["measured_mm"], 0.2)
                    self.assertAlmostEqual(checks["review"][0]["point_mm"][2], 0.1)

    def test_adjacent_hits_can_be_distinct(self):
        from data_gen.cad.view_worker import nearby, review_queue

        hits = [
            {"point_mm": [x, 0, 0], "relative_size": 0.0005}
            for x in (0, 0.001, 0.12, 0.23)
        ]
        self.assertEqual(nearby(hits, hits[:1], 100), hits[2:])
        duplicate = {"kind": "thin_material", "point_mm": [1e-6, 0, 0]}
        self.assertEqual(review_queue([duplicate, *hits]), [duplicate, *hits[1:]])

    def test_cad_normals_do_not_change_coverage_or_depth(self):
        cylinder = {"id": "shaft", "op": "add", "shape": ["z", 15, 10, 0, 6, 6]}
        session.measure([cylinder], TASK["public"]["bounds"], {}, [], self.root)
        step = self.root / "preview/part.step"
        camera = {"direction": [0, 1, 0], "edges": False}
        raw, faceted = viewport.inspect(step, camera)
        cad, shaded = viewport.inspect(step, {**camera, "cad_normals": True})
        self.assertNotEqual(faceted, shaded)
        for field in ("mesh_sha256", "coverage"):
            self.assertEqual(raw[field], cad[field])
        images = [
            viewport.inspect(step, {**camera, "mode": "depth", "cad_normals": flag})[1]
            for flag in (True, False)
        ]
        self.assertEqual(*images)

    def test_shallow_floor_needs_depth_not_relighting(self):
        recess = {"id": "groove", "op": "cut", "shape": ["box", 10, 5, 5.98, 10, 10, 1]}
        session.measure([STOCK, recess], TASK["public"]["bounds"], {}, [], self.root)
        report, image = viewport.inspect(
            self.root / "preview/part.step", {"direction": [0, 0, 1], "mode": "compare"}
        )
        self.assertEqual(int.from_bytes(image[16:20], "big"), 963)
        self.assertEqual(int.from_bytes(image[20:24], "big"), 642)
        panels = report["views"]
        self.assertEqual(len({p["visible_pixels"] for p in panels.values()}), 1)
        self.assertEqual(
            report["panel_order"],
            ["left", "right", "normals", "above", "below", "depth"],
        )
        for mode in ("left", "right", "above", "below", "normals"):
            self.assertIn("flat_tone", panels[mode]["warnings"])
        self.assertGreater(panels["depth"]["tone_range"], 150)
        _, studio = viewport.inspect(
            self.root / "preview/part.step", {"direction": [0, 0, 1]}
        )
        # The central row crosses two pocket boundaries as well as the silhouette.
        row = zlib.decompress(studio[41:-16])[160 * 964 : 161 * 964]
        self.assertEqual(row.count(bytes([26, 46, 66])), 4)
        self.assertAlmostEqual(
            panels["depth"]["depth_range_px"] * report["width_mm"] / 321, 0.02, places=5
        )

    def test_split_sloped_plane_has_no_false_step(self):
        import numpy as np

        from data_gen.cad.view_worker import step_edges

        face = np.array([[1, 2], [3, 4]])
        depth = np.array([[0.0, 0.5], [0.25, 0.75]])
        normals = np.tile([-0.5, -0.25, 1.0], (2, 2, 1))
        normals /= np.linalg.norm(normals, axis=2)[:, :, None]
        for axis in (0, 1):
            self.assertFalse(step_edges(face, depth, normals, axis).any())
        depth[1, 1] += 0.05
        for axis in (0, 1):
            self.assertEqual(step_edges(face, depth, normals, axis).sum(), 1)

    def test_equal_legacy_shading_has_alternative_evidence(self):
        import numpy as np

        from data_gen.cad.view_worker import colors

        # Opposing shallow slopes perpendicular to the legacy light's XY projection.
        z = 0.99**0.5
        n = np.array([[[0.08, -0.06, z], [-0.08, 0.06, z]]])

        def contrast(mode):
            a, b = colors(n, None, None, mode)[0].astype(int)
            return int((a - b)[2])

        self.assertEqual(contrast("legacy"), 0)
        self.assertGreater(contrast("right"), 15)
        self.assertLess(contrast("left"), -15)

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
                "findings": [{"kind": "small_face", "point_mm": [0] * 3}]
                if expected == sample
                else []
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

        def extended_scan(path, *, expected, extended):
            self.assertTrue(extended)
            raw, _ = scan(path, expected=expected)
            raw["extended"] = {
                "inner_shell_count": 0,
                "wall_screen": {"status": "unverified"},
                "review": [
                    {"kind": "inner_shell", "point_mm": [2, 0, 0]},
                    *raw["findings"],
                ],
                "nearby": [],
                "remaining_small_hits": 0,
                "shells_truncated": False,
            }
            return raw, None

        with patch.object(defect_audit, "inspect", extended_scan):
            extended = defect_audit.run(manifest, self.root / "extended", extended=True)
            self.assertEqual(extended["unverified_files"], 2)
            self.assertEqual(
                extended["review_budgets"]["1"], {"localized": 0, "findings": 1}
            )
            self.assertEqual(
                extended["review_budgets"]["3"], {"localized": 1, "findings": 2}
            )
