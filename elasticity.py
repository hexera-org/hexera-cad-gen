"""Small-strain isotropic 3-D elasticity on straight tetrahedra, mm and N."""

import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve

from forge import quadratic
from forge.mesh import tetra_boundary
from forge.overlap import check_overlap


def stiffness(points, cells, young, poisson):
    x = points[cells]
    edges = x[:, 1:] - x[:, :1]
    volumes = np.linalg.det(edges) / 6
    if not (
        np.isfinite(volumes).all()
        and np.all(volumes > 0)
        and math.isfinite(young)
        and 0 < young
        and -1 < poisson < 0.5
    ):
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
    degree = setup.get("displacement_degree", 1)
    if type(degree) is not int or degree not in (1, 2) or setup.get("order", 1) != 1:
        raise ValueError("use linear geometry and displacement degree 1 or 2")
    if (
        setup.get("support", "clamp x=0") != "clamp x=0"
        or setup.get("load", "uniform traction x=length") != "uniform traction x=length"
    ):
        raise ValueError("unsupported structural boundary conditions")
    points = np.asarray(points, dtype=float)
    cells = np.asarray(cells)
    surface = np.asarray(surface)
    skin, _ = tetra_boundary(points, cells, surface)
    check_overlap(points, cells)
    force = np.asarray(setup["force"], dtype=float)
    if not (
        force.shape == (3,)
        and np.isfinite(force).all()
        and 0 < np.linalg.norm(force) < math.inf
        and math.isfinite(length)
        and length > 2e-8
        and math.isfinite(end_area)
        and end_area > 0
        and points[:, 0].min() >= -1e-8
        and points[:, 0].max() <= length + 1e-8
    ):
        raise ValueError("invalid load or end planes")

    def end_faces(table, side):
        return table[
            np.all(np.isclose(points[table, 0], side, atol=1e-8, rtol=0), axis=1)
        ]

    if degree == 2:
        points, cells, mid_faces = quadratic.enrich(points, cells, surface)
    loads = np.zeros_like(points, dtype=float)
    for side in (0, length):
        faces = end_faces(surface, side)
        expected = end_faces(skin, side)
        # The API also accepts a boundary subset containing only both ends.
        # Winding does not affect a prescribed vector traction.
        if not len(expected) or set(map(tuple, np.sort(faces, axis=1))) != set(
            map(tuple, np.sort(expected, axis=1))
        ):
            raise ValueError("support or load faces differ from tetrahedral boundary")
        a, b, c = points[faces].transpose(1, 0, 2)
        areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
        if not np.isclose(areas.sum(), end_area, rtol=1e-7, atol=0):
            raise ValueError("end face missing or changed")
        if degree == 2:
            # Quadratic triangle: corner functions integrate to zero, edge
            # functions to A/3. The clamp must constrain both types of DOF.
            mids = mid_faces[
                np.all(np.isclose(points[surface, 0], side, atol=1e-8, rtol=0), axis=1)
            ]
            faces = np.column_stack((faces, mids)) if side == 0 else mids
        if side == 0:
            fixed = np.unique(faces)
        else:
            np.add.at(loads, faces, (areas[:, None, None] / (3 * end_area)) * force)
    assemble = quadratic.stiffness if degree == 2 else stiffness
    k, volume = assemble(points, cells, setup["young"], setup["poisson"])
    free = np.ones(len(points), dtype=bool)
    free[fixed] = False
    dof = np.repeat(free, 3)
    u = np.zeros(3 * len(points))
    u[dof] = spsolve(
        k[dof][:, dof],
        loads.ravel()[dof],
        permc_spec="MMD_AT_PLUS_A" if degree == 2 else "COLAMD",
    )
    residual = (k @ u).reshape(-1, 3) - loads
    ratio = np.linalg.norm(residual[free]) / np.linalg.norm(force)
    balance = np.linalg.norm(residual[fixed].sum(axis=0) + force) / np.linalg.norm(
        force
    )
    compliance = float(loads.ravel() @ u)
    reactions = loads.copy()
    reactions[fixed] = residual[fixed]
    moment = np.linalg.norm(
        np.cross(points - points.mean(axis=0), reactions).sum(axis=0)
    )
    moment_ratio = moment / (
        np.linalg.norm(force) * np.linalg.norm(np.ptp(points, axis=0))
    )
    energy = float(u @ (k @ u)) / 2
    if not (
        np.isfinite(u).all()
        and ratio < 1e-7
        and balance < 1e-7
        and moment_ratio < 1e-7
        and 0 < compliance < math.inf
        and math.isclose(compliance, 2 * energy, rel_tol=1e-6)
    ):
        raise ValueError("equilibrium or displacement check failed")
    return {
        "compliance_nmm": compliance,
        "energy_nmm": energy,
        "relative_moment_imbalance": float(moment_ratio),
        "max_displacement_mm": float(np.linalg.norm(u.reshape(-1, 3), axis=1).max()),
        "relative_residual": float(ratio),
        "relative_imbalance": float(balance),
        "integrated_volume_mm3": volume,
    }
