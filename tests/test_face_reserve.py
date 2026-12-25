import math
import unittest
from copy import deepcopy

import numpy as np

from data_gen.cad import face_drive, lug_couple, lug_finish, lug_section
from ops import reserve_review, root_review


class ReserveTests(unittest.TestCase):
    def test_original_errors_still_fail(self):
        for pcd, inner, holes, torque, p in (
            (36, 8, 4, 2.4, face_drive.Profile(3, 3.4, 0.04, -2.1)),
            (40, 9, 4, 5, face_drive.Profile(3.4, 3.4, 0.04, -1.7)),
            (46, 10, 6, 9, face_drive.Profile(3.6, 3.4, 0.043, -1.3)),
            (50, 15, 6, 14, face_drive.Profile(4, 3.4, 0.046, 0)),
        ):
            args = (p, pcd, pcd + 16, inner, holes, 6, 7.5, 0.165, torque, 1.5)
            self.assertTrue(lug_finish.check(*args, offset=0.027)["failures"])
            for offset, size in ((0.027, 0.004), (0.030, 0.002)):
                check = lug_finish.check(*args, offset=offset, radial_error=size)
                self.assertEqual(check["failures"], [])
                self.assertAlmostEqual(
                    check["loads"]["tight_gap_mm"], p.gap - 2 * size - offset
                )
                self.assertEqual(check["floating"]["radial_error_each_mm"], size)
                self.assertLess(
                    max(v["reversal_bound_deg"] for v in check["elastic"]), 0.5
                )
                self.assertGreater(
                    lug_finish.overlap(0.09, p, size_delta=size),
                    lug_finish.overlap(0.09, p, size_delta=-size),
                )

    def test_explicit_offset_envelope(self):
        p = face_drive.Profile(3, 3.4, 0.04, -2.1)
        args = (20.1, 3600, (0.030j, -0.030j), (0.002, -0.002), 4375)
        with self.assertRaisesRegex(ValueError, "location"):
            lug_couple.equilibrium(*args, profile=p)
        with self.assertRaisesRegex(ValueError, "running clearance"):
            lug_couple.equilibrium(
                *args[:3], (0.005, 0.005), 4375, profile=p, position=0.030
            )
        for moment in (-3600, 3600):
            row = lug_couple.equilibrium(
                args[0],
                moment,
                *args[2:],
                position=0.030,
                profile=p,
                land_loss=lug_finish.LAND_LOSS,
            )
            self.assertAlmostEqual(row["moment_nmm"], moment, places=4)
        with self.assertRaises(ValueError):
            lug_couple.sweep(20.1, 2.4, 1.5, 0.165, -2.1, profile=p, position=0.031)

    def test_shared_retention_across_corners(self):
        interval = {"maximum_target_per_bolt_n": 500, "minimum_target_per_bolt_n": 200}
        row = {
            "target": {"failures": []},
            "balanced": True,
            "tight": {"retention": [interval, interval]},
            "loose": {"retention": [interval, interval]},
        }
        cases = {
            f"{i:02}-{k}": {"30": deepcopy(row)}
            for i in range(16)
            for k in ("nominal", "short")
        }
        self.assertEqual(len(reserve_review.paired(cases, 30)["paired"]), 16)
        cases["00-short"]["30"]["loose"]["retention"][1] = {
            "minimum_target_per_bolt_n": 501,
            "maximum_target_per_bolt_n": 700,
        }
        cases["01-nominal"]["30"]["balanced"] = False
        self.assertEqual(reserve_review.paired(cases, 30)["paired"], list(range(2, 16)))


class SectionTests(unittest.TestCase):
    def test_section_compliance_replaces_beam_in_both_contacts(self):
        from data_gen.cad import lug_contact

        p = face_drive.Profile(4, 3.4, 0.046, 0)
        args = (25, 21000, (0j, 0j), (0, 0), 4375)
        for compliance in (1e-6, 1.5e-5):
            result = lug_couple.equilibrium(
                *args, profile=p, land_loss=lug_finish.LAND_LOSS, compliance=compliance
            )
            force = result["force_each_n"]
            travel = 50 * math.sin(math.radians(result["angle_deg"]) / 2)
            self.assertAlmostEqual(
                travel,
                lug_contact.solve(force, 0.046, 4, 3.01, 4375) + force * compliance,
                places=9,
            )
            self.assertAlmostEqual(math.hypot(*result["translation_mm"]), 0)
        for bad in (0, -1e-5, float("nan")):
            with self.assertRaisesRegex(ValueError, "compliance"):
                lug_couple.equilibrium(*args, profile=p, compliance=bad)

    def test_patch_and_rigid_modes(self):
        xy = np.array([[0.0, 0.0], [3, 1], [1, 3], [1.5, 0.5], [2, 2], [0.5, 1.5]])
        ux, uy = xy.T
        affine = np.stack((2 * ux + 3 * uy + 4, 5 * ux - uy + 7), axis=1).ravel()
        spin = np.stack((-uy, ux), axis=1).ravel()
        for uv in ((0.25, 0.6), (0.5, 0), (0, 0)):
            b, det = lug_section.gradients(xy[None], uv)
            np.testing.assert_allclose(b[0] @ affine, [2, -1, 8], atol=1e-12)
            np.testing.assert_allclose(b[0] @ spin, 0, atol=1e-12)
            self.assertAlmostEqual(det[0], 8)
        with self.assertRaisesRegex(ValueError, "inverted"):
            lug_section.gradients(xy[None, :, ::-1], (0.5, 0))
        elastic = lug_section.material(70000, 0.3)
        k, _ = lug_section.stiffness(xy, np.arange(6)[None], elastic, 2)
        strain = np.array([2.0, -1.0, 8.0])
        self.assertAlmostEqual(
            (affine @ k @ affine) / (strain @ elastic @ strain), 8, places=10
        )
        np.testing.assert_allclose(k @ spin, 0, atol=1e-8)

    def test_block_solver_vs_dense(self):
        xy = np.array(
            [
                [0.0, 0.0],
                [1, 0],
                [1, 1],
                [0.5, 0],
                [1, 0.5],
                [0.5, 0.5],
                [0, 1],
                [0.5, 1],
                [0, 0.5],
            ]
        )
        triangles = np.array([[0, 1, 2, 3, 4, 5], [0, 2, 6, 5, 7, 8]])
        k, dofs = lug_section.stiffness(
            xy, triangles, lug_section.material(70000, 0.3), 1
        )
        fixed = np.repeat(xy[:, 1] == 0, 2)
        applied = np.arange(36, dtype=float).reshape(-1, 2)
        result = lug_section.constrained(k, dofs, fixed, applied)
        expected = np.linalg.solve(k[np.ix_(~fixed, ~fixed)], applied[~fixed])
        np.testing.assert_allclose(result[~fixed], expected, rtol=1e-10, atol=1e-13)
        self.assertFalse(result[fixed].any())

    def test_real_fillet_linearity_and_work(self):
        req = {
            "radius_mm": 3.998,
            "root_mm": 0.13,
            "web_mm": 3.674,
            "base_mm": 7.5,
            "force_n": 1200,
            "modulus_mpa": 70000,
            "nu": 0.30,
        }
        full = root_review.section(req)
        half = root_review.section({**req, "force_n": 600})
        self.assertTrue(full["refined"])
        for mode in ("uniform", "tip_biased"):
            a, b = (row["measured"]["meshes"][-1][mode] for row in (full, half))
            for k in ("work_deflection_mm", "root_mpa"):
                self.assertTrue(math.isclose(a[k], 2 * b[k], rel_tol=1e-8))
            self.assertLess(a["balance_error"], 1e-7)
            self.assertGreater(a["root_mpa"], a["nominal_bending_mpa"])
