import unittest

import numpy as np
from scipy.sparse.linalg import spsolve

import test_generate
from elasticity import solve, stiffness
from forge import quadratic


class StraightQuadratic(unittest.TestCase):
    def setUp(self):
        self.xyz, self.cells, self.ends = test_generate.Mechanics().cube()
        self.setup = {
            "young": 1000.0,
            "poisson": 0.0,
            "force": [10.0, 0.0, 0.0],
            "displacement_degree": 2,
        }

    def test_constant_traction_and_shared_edges(self):
        nodes, cells, faces = quadratic.enrich(self.xyz, self.cells, self.ends)
        self.assertEqual(nodes.shape, (27, 3))
        self.assertEqual(cells.shape, (6, 10))
        self.assertEqual(len(np.unique(faces)), 10)
        answer = solve(self.xyz, self.cells, self.ends, 1.0, 1.0, self.setup)
        self.assertAlmostEqual(answer["compliance_nmm"], 0.1, places=12)
        self.assertAlmostEqual(answer["max_displacement_mm"], 0.01, places=12)
        for change in (
            {"order": 2},
            {"displacement_degree": True},
            {"load": "point"},
            {"support": "free"},
        ):
            with self.assertRaises(ValueError):
                solve(
                    self.xyz, self.cells, self.ends, 1.0, 1.0, {**self.setup, **change}
                )

    def test_quadratic_manufactured_energy(self):
        # u=(x²-y²,-2xy,z²) has strain diag(2x,-2x,2z), xy=-2y.
        # Integrate mu*eps:eps + lambda/2*tr(eps)^2 over the unit cube.
        points, cells, _ = quadratic.enrich(self.xyz, self.cells, self.ends)
        x, y, z = points.T
        u = np.column_stack((x * x - y * y, -2 * x * y, z * z)).ravel()
        for nu in (-0.2, 0.0, 0.33):
            mu = 1000 / (2 * (1 + nu))
            lam = 2 * mu * nu / (1 - 2 * nu)
            matrix, volume = quadratic.stiffness(points, cells, 1000, nu)
            self.assertAlmostEqual(volume, 1.0)
            self.assertAlmostEqual(
                u @ (matrix @ u) / 2, (20 * mu + 2 * lam) / 3, places=9
            )

    def test_full_p1_subspace_on_skew_mesh(self):
        xyz = self.xyz @ np.array([[1.0, 0.22, 0.5], [-0.8, 1.0, 0.2], [0.2, 0.0, 1.0]])
        points, cells, _ = quadratic.enrich(xyz, self.cells, self.ends)
        k2, _ = quadratic.stiffness(points, cells, 71000.0, 0.31)
        k1, _ = stiffness(xyz, self.cells, 71000.0, 0.31)
        # Prolong all vertex basis vectors, not just a uniform strain field.
        p = np.zeros((len(points), len(xyz)))
        p[: len(xyz)] = np.eye(len(xyz))
        for i, j in quadratic.EDGES:
            for a, b in self.cells[:, [i, j]]:
                pos = np.flatnonzero(np.all(points == (xyz[a] + xyz[b]) / 2, axis=1))
                p[pos, [a, b]] = 0.5
        prolong = np.kron(p, np.eye(3))
        np.testing.assert_allclose(prolong.T @ (k2 @ prolong), k1.toarray(), atol=1e-9)

    def test_pure_bending_exact_displacement_and_work(self):
        # Rectangular prism, nu=0. Exact end stress sigma_xx=-E*kappa*y,
        # y measured from the neutral axis. No transverse or body forces.
        # Assemble the varying end traction independently by triangle moments.
        length, width, depth = 3.0, 2.0, 0.7
        young, kappa = 71000.0, 0.0012
        xyz = (self.xyz - [0, 0.5, 0]) * [length, width, depth]
        nodes, cells, mid = quadratic.enrich(xyz, self.cells, self.ends)
        k, _ = quadratic.stiffness(nodes, cells, young, 0.0)
        force = np.zeros_like(nodes)
        for face, mids in zip(self.ends[2:], mid[2:], strict=True):
            traction = -young * kappa * xyz[face, 1]
            area = width * depth / 2
            # Integral of L_i * (2L_i-1) against a linear pressure.
            force[face, 0] += area * (3 * traction - traction.sum()) / 60
            for index, (a, b) in zip(mids, ((0, 1), (0, 2), (1, 2)), strict=True):
                force[index, 0] += (
                    area * (traction.sum() + traction[a] + traction[b]) / 15
                )
        x, y, _ = nodes.T
        exact = kappa * np.column_stack((-x * y, x**2 / 2, np.zeros_like(x)))
        free = np.repeat(x > 0, 3)
        u = np.zeros(nodes.size)
        u[free] = spsolve(k[free][:, free], force.ravel()[free])
        np.testing.assert_allclose(u.reshape(-1, 3), exact, atol=1e-13, rtol=1e-10)
        inertia = depth * width**3 / 12
        self.assertAlmostEqual(
            force.ravel() @ u, young * kappa**2 * inertia * length, places=11
        )

    def test_enrichment_compliance_and_load_scaling(self):
        def run(degree, factor):
            return solve(
                self.xyz,
                self.cells,
                self.ends,
                1.0,
                1.0,
                {
                    **self.setup,
                    "displacement_degree": degree,
                    "poisson": 0.32,
                    "force": [0, 0, 10 * factor],
                },
            )["compliance_nmm"]

        coarse, fine = run(1, 1), run(2, 1)
        self.assertGreater(fine, coarse)
        self.assertAlmostEqual(run(2, -3), 9 * fine, places=10)
