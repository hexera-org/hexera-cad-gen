import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import attachment, clamp, face_friction, thread
from data_gen.strict import key, loads
from ops import clamp_revision, clamp_study, flange_job, keeper_margin, keeper_revision

POLICY = clamp.Policy()
JOINT = {
    "torque_nm": 14,
    "axial_n": 700,
    "radius_mm": 25,
    "count": 4,
    "core_mm2": 8.39,
    "seat_mm2": 27.9,
}


class ClampTests(unittest.TestCase):
    def test_barrel_search_preserves_pin_strength_gate(self):
        spec = loads(
            (
                Path(__file__).resolve().parents[1] / "examples/clamp-drive.json"
            ).read_bytes()
        )
        dims = {**spec["dimensions"], "flange": 62, "thick": 6.5}
        load = (18, 14, 700, 50)
        hub, trials = keeper_revision.size(dims, load, 0.15)
        self.assertEqual(hub, 29)
        self.assertGreater(trials[0]["contact_mm"], 1.25)
        self.assertLess(trials[1]["contact_mm"], 1.25)
        self.assertIn("pin", trials[2]["failures"])
        with self.assertRaisesRegex(ValueError, "no barrel"):
            keeper_revision.size(dims, load, 0.19)

    def test_extra_play_reduces_shift_without_weakening_control(self):
        prior = {
            "product_id": "test",
            "interfaces": {"wire_radial_mm": 0.1},
            "audit": {"controls_mm3": {"-1": {"keeper": 0.01}}},
        }
        dims = {"hub": 27, "pin": 8, "drill": 0.04}
        missed = {**prior, "audit": {"controls_mm3": {"-1": {"keeper": 0.0}}}}
        with patch.object(
            keeper_margin.coupling_check, "audit", return_value=missed
        ) as audit:
            row = keeper_margin.challenge(
                None, prior, dims, None, 0, extra_loss_mm=0.05
            )
            self.assertEqual(audit.call_args.args[5]["pin_walk_mm"], 1.1)
            self.assertEqual(row["results"][0]["wire_shift_mm"], 1.25)
            self.assertFalse(row["meets_shift_control"])
            for loss in (-0.01, True, math.nan, 1.15):
                with self.assertRaises(ValueError):
                    keeper_margin.challenge(
                        None, prior, dims, None, 0, extra_loss_mm=loss
                    )
            audit.assert_called_once()

    def test_keeper_change_is_a_separate_load_checked_revision(self):
        dims = {
            "hub": 25,
            "height": 30,
            "flange": 58,
            "thick": 4,
            "holes": 4,
            "pin": 8,
            "end": 8,
            "head": 12,
            "cap": 3,
            "wire": 1,
            "tail": 4,
            "radial": 0.04,
            "drill": 0.04,
        }
        load = (16, 9, 500, 46)
        revise = clamp_revision.candidate
        self.assertEqual(revise(dims, load, ["face_preload_window"], 0.1), dims)
        result = revise(dims, load, ["keeper_play"], 0.1)
        self.assertEqual(result, {**dims, "pin": 7})
        self.assertEqual(dims["pin"], 8)
        with self.assertRaisesRegex(ValueError, "sizing proxy"):
            revise(result, load, ["keeper_play"], 0.1)
        with self.assertRaisesRegex(ValueError, "engagement"):
            revise(dims, load, ["keeper_play"], 0.25)
        with self.assertRaisesRegex(ValueError, "outside revision"):
            revise(dims, load, ["socket"], 0.1)

    def test_repair_selection_replay_and_keeper_veto(self):
        edit = {"holes": 4, "phase": 45}
        policy = vars(POLICY)
        failures = ["face_preload_window"]

        def build(folder, spec, revision, *, policy, replay):
            if not replay:
                (folder / "threaded").mkdir(parents=True)
                (folder / "threaded/summary.json").write_bytes(
                    attachment.encode(source)
                )
            passed = revision["holes"] == 6
            row = {"failures": [] if passed else list(failures)}
            return {
                "edit": revision,
                "status": "screen_pass" if passed else "blocked",
                "cases": {"nominal": row, "short": row},
                "threaded_id": key(source),
                "screen_id": key(revision),
                "replayed": replay,
            }

        # Five passes the bolt-circle estimate but not the modeled rebuild.
        source = {
            "cases": {"nominal": {"inputs": {**JOINT, "torque_nm": 9, "axial_n": 500}}}
        }

        with (
            TemporaryDirectory() as tmp,
            patch.object(flange_job, "run", side_effect=build),
        ):
            root = Path(tmp)

            def run(name, replay=False):
                return flange_job.repair(
                    root / name, {}, edit, policy=policy, replay=replay
                )

            result = run("trial")
            self.assertEqual(result["selected"], "engineering-6")
            self.assertEqual(
                list(result["trials"]), ["submitted", "engineering-5", "engineering-6"]
            )
            self.assertEqual(result["release"], "HOLD")
            self.assertEqual(run("trial", True), {**result, "replayed": True})
            (root / "trial/repair.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "changed repair"):
                run("trial", True)
            failures.append("keeper_play")
            blocked = run("veto")
            self.assertIsNone(blocked["selected"])
            self.assertEqual(list(blocked["trials"]), ["submitted"])

    def test_pressure_model_reverses_borderline_result(self):
        plate = {
            "id": 20,
            "od": 58,
            "pcd": 46,
            "holes": [[23, 0, 4.5], [0, 23, 4.5], [-23, 0, 4.5], [0, -23, 4.5]],
        }
        area = math.pi * (29**2 - 10**2 - 4 * 2.25**2)
        joint = {
            "assembly": {
                "pairs": [{"parts": ["plate", "hub"], "seat": {"area_mm2": area}}]
            }
        }
        args = {
            **JOINT,
            "torque_nm": 9,
            "axial_n": 500,
            "radius_mm": 23,
            "core_mm2": 8.39333884,
        }
        base = {"inputs": args, "window": clamp.window(**args, policy=POLICY)}
        with patch.object(face_friction.plate_sheet, "dimensions", return_value=plate):
            alt = face_friction.compare(joint, base, POLICY)
            self.assertAlmostEqual(alt["effective_radius_mm"], 20.98697, places=5)
            self.assertFalse(alt["agrees"])
            self.assertAlmostEqual(alt["window"]["window_width_n"], -1.66, places=2)
            args["count"] = 5
            with self.assertRaisesRegex(ValueError, "changed bolt circle"):
                face_friction.compare(joint, base, POLICY)

    def test_face_radius_integral(self):
        plate = {"id": 16.0, "od": 48.0, "holes": []}
        area = math.pi * (24**2 - 8**2)
        r = face_friction.effective_radius(plate, area)
        self.assertAlmostEqual(r, 2 * (24**3 - 8**3) / (3 * (24**2 - 8**2)))
        plate["holes"] = [[20, 0, 4], [0, 20, 4], [-20, 0, 4], [0, -20, 4]]
        measured = face_friction.effective_radius(plate, area - 16 * math.pi)
        self.assertLess(measured, r)
        with self.assertRaises(ValueError):
            face_friction.effective_radius(plate, area)
        for extra in ([20, 0, 4], [0, 0, 4], [23, 0, 4]):
            with self.assertRaises(ValueError):
                face_friction.effective_radius(
                    {**plate, "holes": [*plate["holes"], extra]}, area - 20 * math.pi
                )

    def test_minimal_pattern_and_no_solution(self):
        result = clamp.size_pattern(JOINT, POLICY)
        self.assertEqual(result["selected"], {"holes": 6, "phase": 30})
        self.assertEqual(
            [t["window"]["status"] for t in result["trials"]], ["blocked", "feasible"]
        )
        self.assertIsNone(
            clamp.size_pattern(JOINT, replace(POLICY, friction=0.08))["selected"]
        )
        self.assertIsNone(clamp.size_pattern({**JOINT, "count": 6}, POLICY)["selected"])

    def test_interlock_cannot_clear_parent_rejection(self):
        with TemporaryDirectory() as tmp:
            row = {"failures": ["keeper_play"], "status": "reject"}
            result = clamp_study.upgrade(
                Path(tmp), Path(tmp), {"nominal": (row, (18, 14, 700, 50))}, POLICY
            )
            self.assertEqual(result["cases"]["nominal"]["status"], "blocked")
            self.assertIn("keeper_play", result["cases"]["nominal"]["failures"])
            self.assertFalse(result["masters"])

    def test_window_edges(self):
        for count in (3, 4, 5, 6):
            result = clamp.window(**{**JOINT, "count": count}, policy=POLICY)
            low = result["minimum_target_per_bolt_n"]
            high = result["maximum_target_per_bolt_n"]
            # Reconstruct total axial and tangential equilibrium independently.
            self.assertAlmostEqual((count * low * 0.75 * 0.9 - 1050) * 0.15 * 25, 21000)
            self.assertAlmostEqual((1.25 * high + 1050 / count) / 8.39, 300)
            self.assertEqual(result["status"] == "feasible", count == 6)
            self.assertEqual(result["minimum_friction_at_ceiling"] <= 0.15, count == 6)
            self.assertEqual(result["max_service_torque_nm"] >= 14, count == 6)
            self.assertFalse(result["manufacturing_qualified"])

    def test_seat_governs_and_no_clamp(self):
        result = clamp.window(**{**JOINT, "seat_mm2": 1}, policy=POLICY)
        self.assertEqual(result["governing_ceiling"], "seat_pressure")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["max_service_torque_nm"], 0)
        self.assertIsNone(result["minimum_friction_at_ceiling"])

    def test_reject_invalid_values(self):
        for changes in [
            {"loss": 1},
            {"factor": 0.5},
            {"friction": 0},
            {"friction": math.nan},
            {"scatter": True},
            {"tensile_limit_mpa": -1},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(POLICY, **changes)
        for changes in [
            {"count": 4.0},
            {"axial_n": -7},
            {"seat_mm2": 0},
            {"core_mm2": math.inf},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                clamp.window(**{**JOINT, **changes}, policy=POLICY)

    def test_small_pair_real_geometry(self):
        p = thread.Pair(
            length=20,
            head=2.8,
            flats=7,
            shank=2,
            nut=3.2,
            projection=1.2,
            pitch=0.7,
            turns=9,
            depth=0.30,
            relief=0.08,
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "pair"
            report = thread.run(root, p)
            self.assertAlmostEqual(report["engaged_turns"], 3.2 / 0.7)
            self.assertGreater(
                p.clearance(radial_error=0.015, lead_error=0.01)["distance_lower_mm"],
                0.015,
            )
            controls = loads((root / "scan.json").read_bytes())["scans"]["controls"]
            controls["straight"]["nut_local_mm"][0] += 1
            with self.assertRaisesRegex(ValueError, "inconsistent interference"):
                thread.validate_controls(p, controls)
            with self.assertRaises(ValueError):
                replace(p, pitch=0.69)

    def test_pin_source_before_build(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir(mode=0o700)
            (root / "summary.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "wrong flange"):
                clamp_study.run(root, Path(tmp) / "out")
            self.assertFalse((Path(tmp) / "out").exists())
