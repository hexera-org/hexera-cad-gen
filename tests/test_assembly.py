import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from data_gen.cad import assembly, fit, session
from data_gen.strict import loads

from .test_session import HOLE, STOCK, TASK


def build(folder, task, program):
    actions = iter([{"tool": "build", "program": program}, {"tool": "submit"}])
    result = session.run(task, folder, lambda _: next(actions), "fixture", 2)
    if result["status"] != "passed_checks":
        raise ValueError(result["status"])
    return folder


def pin(folder, radius, extra=()):
    task = {
        "schema": TASK["schema"],
        "public": {
            "brief": "Flanged pin with 0.4 mm radial clearance in the plate.",
            "parameters": {"radius": [2, 3]},
            "bounds": [10, 5, -4, 20, 15, 7],
        },
        "private": {
            "regions": [
                {
                    "id": "core",
                    "expect": "material",
                    "shape": ["z", 15, 10, -4, 11, "=radius-0.4"],
                }
            ]
        },
    }
    return build(
        folder,
        task,
        [
            {"id": "head", "op": "add", "shape": ["z", 15, 10, -4, 3, 5]},
            {"id": "shaft", "op": "add", "shape": ["z", 15, 10, -2, 9, radius]},
            *extra,
        ],
    )


class AssemblyTests(unittest.TestCase):
    def test_axis_join_and_limits(self):
        axes = [{"b": [4, 6, 5]}, {"b": [4, 5, 6], "a": [2, 1]}, {}]
        grid = assembly._grid(axes)
        self.assertEqual(grid, [{"a": a, "b": b} for a in [2, 1] for b in [4, 5, 6]])
        self.assertEqual(assembly._grid(axes[::-1]), grid)
        self.assertEqual(assembly._grid([{}, {}]), [{}])
        for wrong in ([4, 5], [6, 5, 4], [4, 5, 6.0]):
            with self.assertRaises(ValueError):
                assembly._grid([axes[0], {"b": wrong}])
        with self.assertRaises(ValueError):
            assembly._grid([{k: list(range(8))} for k in "abc"])
        with self.assertRaises(ValueError):
            assembly._grid([{k: list(range(8))} for k in "ab"] + [{}, {}])

    def test_invalid_requests_do_not_open_sessions(self):
        parts = [("a", Path("a")), ("b", Path("b"))]
        with patch.object(assembly.corpus, "_verify") as verify:
            for group, minimum, options in [
                (parts[:1], 0, {}),
                (parts * 2, 0, {}),
                (parts, True, {}),
                (parts, -1, {}),
                (parts, 0, {"scope": {}}),
                (parts, 0, {"replace": parts[0]}),
                (parts, 0, {"replace": parts[0], "scope": {}}),
                (parts, 0, {"sections": [[0, 0, 0, 0]]}),
                (parts, 0, {"sections": [[0, 0, 0, 1]] * 4}),
            ]:
                with self.assertRaises(ValueError):
                    assembly.run(Path("unused"), group, minimum, **options)
            with self.assertRaises(ValueError):
                assembly.run(parts[0][1] / "audit", parts, 0)
            verify.assert_not_called()

    def test_wrong_task_or_review_downgrade_blocks_replacement(self):
        binding = {"evaluation_id": "task", "reviewed": True, "review_variants": True}
        for changes in (
            {"evaluation_id": "other"},
            {"reviewed": False},
            {"review_variants": False},
        ):
            with self.assertRaises(ValueError):
                assembly._changes(
                    SimpleNamespace(binding=binding),
                    SimpleNamespace(binding={**binding, **changes}),
                    {},
                )

    def test_inconsistent_worker_clearance_cannot_pass(self):
        def worker(root, module):
            self.assertEqual(module, "cad.fit_worker")
            (root / "fit.json").write_text(
                json.dumps(
                    {
                        "distance_mm": 3,
                        "overlap_mm3": 0,
                        "nearest_mm": [[0, 0, 0], [0, 0, 0.1]],
                    }
                )
            )
            return []

        with (
            patch.object(fit, "kernel", worker),
            patch.object(fit.subprocess, "run"),
            self.assertRaises(ValueError),
        ):
            fit.check_bytes(b"a", b"b", 0.5)

    def test_variant_clash_and_scoped_replacement(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate = build(root / "plate", TASK, [STOCK, HOLE])
            original = pin(root / "pin", "=radius-0.4+0.8*(radius-2)")
            fixed = pin(root / "corrected", "=radius-0.4")
            parts = [("plate", plate), ("pin", original)]
            options = {
                "replace": ("pin", fixed),
                "scope": {"windows": [["box", 11, 6, -1, 8, 8, 8]], "mode": "remove"},
                "sections": [[15, 10, 3, 15]],
            }
            out = root / "result"
            result = assembly.run(out, parts, 0.3, **options)
            self.assertEqual(result["status"], "clear")
            audit = loads((out / "audit.json").read_bytes())
            self.assertNotIn("secret_witness", json.dumps(audit))
            self.assertEqual(
                [r["status"] for r in audit["original"]], ["clear", "interference"]
            )
            self.assertEqual(audit["changes"][0]["symmetric_difference_mm3"], 0)
            self.assertGreater(audit["changes"][1]["removed"]["volume_mm3"], 0)
            self.assertGreater(audit["original"][1]["sections"]["shared_pixels"], 0)
            for row in audit["revised"]:
                self.assertAlmostEqual(row["distance_mm"], 0.4)
                self.assertEqual(row["sections"]["shared_pixels"], 0)
            replay = assembly.run(out, parts[::-1], 0.3, replay=True, **options)
            self.assertEqual(replay, {**result, "replayed": True})
            (out / "original-1.png").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                assembly.run(out, parts, 0.3, replay=True, **options)
            with self.assertRaises(ValueError):
                assembly.run(out, parts, 0.3, **options)

    def test_clear_fit_does_not_override_collateral_damage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate = build(root / "plate", TASK, [STOCK, HOLE])
            original = pin(root / "pin", "=radius+0.4")
            # A smaller shaft now clears, but a through cut in the head
            # is invisible to both the fit check and the component's core gauge.
            nick = {"id": "nick", "op": "cut", "shape": ["z", 19, 10, -5, 5, 0.5]}
            fixed = pin(root / "changed", "=radius-0.4", [nick])
            parts = [("plate", plate), ("pin", original)]
            out = root / "audit"
            result = assembly.run(
                out,
                parts,
                0.3,
                replace=("pin", fixed),
                scope={"windows": [["box", 11, 6, -1, 8, 8, 8]], "mode": "remove"},
            )
            self.assertEqual(result["nonclear_pairs"], 0)
            self.assertEqual(result["status"], "rejected")
            audit = loads((out / "audit.json").read_bytes())
            self.assertTrue(all(c["outside_mm3"] > 0 for c in audit["changes"]))

    def test_changed_alternate_session_cannot_create_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate = build(root / "plate", TASK, [STOCK, HOLE])
            (plate / "check-1/part.step").write_bytes(
                (plate / "check-0/part.step").read_bytes()
            )
            with self.assertRaisesRegex(ValueError, "candidate solid changed"):
                assembly.run(
                    root / "out", [("plate", plate), ("pin", root / "missing")], 0
                )
            self.assertFalse((root / "out").exists())

    def test_nonclear_states_are_never_approved(self):
        for state, expected in [
            ("interference", "rejected"),
            ("insufficient_clearance", "rejected"),
            ("contact_or_unresolved", "unverified"),
            ("unverified", "unverified"),
            ("unknown", "unverified"),
        ]:
            self.assertEqual(
                assembly._status([{"status": "clear"}, {"status": state}]), expected
            )
        self.assertEqual(assembly._status([]), "unverified")
