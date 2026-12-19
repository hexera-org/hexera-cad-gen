import unittest

import numpy as np
from scipy.optimize import linprog

from forge.overlap import check_overlap, overlaps


class TetraOverlap(unittest.TestCase):
    def test_strict_contact_and_budget(self):
        a = np.vstack([np.zeros(3), np.eye(3)])
        cells = np.arange(8).reshape(2, 4)
        for offset in ([0.05] * 3, [0.2, 0.1, 0.69]):
            with self.assertRaisesRegex(ValueError, "overlapping"):
                check_overlap(np.vstack([a, a + offset]), cells)
        for offset in ([1, 0, 0], [0.2, 0.1, 0.7], [0.4, 0.4, 0.4]):
            check_overlap(np.vstack([a, a + offset]), cells)
        with self.assertRaisesRegex(ValueError, "budget"):
            check_overlap(np.vstack([a, a + 0.4]), cells, 0)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            check_overlap(np.vstack([a * 0.02 + 0.05, a]), cells)

    def test_crosscheck_with_barycentric_feasibility(self):
        # A strict interior point has four positive barycentric weights on each side.
        rng = np.random.default_rng(4501)
        a, b = rng.normal(size=(2, 48, 4, 3))
        actual = overlaps(a, b, 1e-10)
        expected = []
        for left, right in zip(a, b, strict=True):
            eq = np.zeros((5, 9))
            eq[:3, :4] = left.T
            eq[:3, 4:8] = -right.T
            eq[3, :4] = 1
            eq[4, 4:8] = 1
            result = linprog(
                [0] * 8 + [-1],
                A_eq=eq,
                b_eq=[0, 0, 0, 1, 1],
                A_ub=np.column_stack([-np.eye(8), np.ones(8)]),
                b_ub=np.zeros(8),
                method="highs",
            )
            expected.append(result.success and result.x[-1] > 1e-8)
        self.assertTrue(any(expected) and not all(expected))
        np.testing.assert_array_equal(actual, expected)
