"""Small-strain isotropic 3-D elasticity on linear tetrahedra, mm and N."""

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def stiffness(points, cells, young, poisson):
    x = points[cells]
    edges = x[:, 1:] - x[:, :1]
    volumes = np.linalg.det(edges) / 6
    if not np.all(volumes > 0) or not 0 < young or not -1 < poisson < 0.5:
        raise ValueError("invalid tetrahedron or constitutive parameters")
    gradients = np.linalg.inv(edges).transpose(0, 2, 1)
    g = np.concatenate([-gradients.sum(axis=1, keepdims=True), gradients], axis=1)
    # Normal and engineering shear strains; node-major vector degrees of freedom.
    b = np.zeros((len(cells), 6, 12))
    for i in range(3):
        b[:, i, i::3] = g[:, :, i]
    for k, (i, j) in enumerate(((0, 1), (1, 2), (2, 0)), 3):
        b[:, k, i::3] = g[:, :, j]
        b[:, k, j::3] = g[:, :, i]
    mu = young / (2 * (1 + poisson))
    tensor = np.diag([2 * mu] * 3 + [mu] * 3)
    tensor[:3, :3] += young * poisson / ((1 + poisson) * (1 - 2 * poisson))
    ke = (b.transpose(0, 2, 1) @ tensor @ b) * volumes[:, None, None]
    ids = (cells[:, :, None] * 3 + np.arange(3)).reshape(-1, 12)
    k = coo_matrix(
        (
            ke.ravel(),
            (np.repeat(ids, 12, axis=1).ravel(), np.tile(ids, (1, 12)).ravel()),
        ),
        shape=(3 * len(points),) * 2,
    )
    return k.tocsr(), float(volumes.sum())


def solve(points, cells, surface, length, end_area, setup):
    k, volume = stiffness(points, cells, setup["young"], setup["poisson"])
    force = np.asarray(setup["force"], dtype=float)
    loads = np.zeros_like(points, dtype=float)
    for side in (0, length):
        faces = surface[
            np.all(np.isclose(points[surface, 0], side, atol=1e-8, rtol=0), axis=1)
        ]
        a, b, c = points[faces].transpose(1, 0, 2)
        areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
        if not np.isclose(areas.sum(), end_area, rtol=1e-7):
            raise ValueError("end face missing or changed")
        if side == 0:
            fixed = np.unique(faces)
        else:
            np.add.at(loads, faces, (areas[:, None, None] / (3 * end_area)) * force)
    free = np.ones(len(points), dtype=bool)
    free[fixed] = False
    dof = np.repeat(free, 3)
    u = np.zeros(3 * len(points))
    u[dof] = spsolve(k[dof][:, dof], loads.ravel()[dof])
    residual = (k @ u).reshape(-1, 3) - loads
    ratio = np.linalg.norm(residual[free]) / np.linalg.norm(force)
    balance = np.linalg.norm(residual[fixed].sum(axis=0) + force) / np.linalg.norm(
        force
    )
    compliance = float(loads.ravel() @ u)
    if not (
        np.isfinite(u).all() and ratio < 1e-7 and balance < 1e-7 and compliance > 0
    ):
        raise ValueError("equilibrium or displacement check failed")
    return {
        "compliance_nmm": compliance,
        "energy_nmm": float(u @ (k @ u)) / 2,
        "max_displacement_mm": float(np.linalg.norm(u.reshape(-1, 3), axis=1).max()),
        "relative_residual": float(ratio),
        "relative_imbalance": float(balance),
        "integrated_volume_mm3": volume,
    }
