"""Independent discrete elasticity implementation for the six fixed V9 designs.

No imports from elasticity, quadratic, mesh or shared. Use Gmsh reference
bases, component-major unknowns, tensor inner products, numerical surface
integration and an iterative solve, in a displaced, rotated physical frame.
"""

from itertools import combinations

import gmsh
import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import cg


def basis(dimension, degree):
    mesh = gmsh.model.mesh
    tag = mesh.getElementType("Tetrahedron" if dimension == 3 else "Triangle", degree)
    _, dim, order, count, local, primary = mesh.getElementProperties(tag)
    if (dim, order, primary) != (dimension, degree, dimension + 1):
        raise ValueError("unsupported reference simplex")
    nodes = local.reshape(count, dim)
    edges = []
    for point in nodes[primary:]:
        # Derive node order from the reference element, not the production table.
        a, b = np.flatnonzero(np.isclose(np.r_[1 - point.sum(), point], 0.5))
        edges.append((int(a), int(b)))
    coords, weights = mesh.getIntegrationPoints(tag, "Gauss2")
    space = "GradLagrange" if dim == 3 else "Lagrange"
    components, values, orientations = mesh.getBasisFunctions(tag, coords, space)
    if orientations != 1 or components != (3 if dim == 3 else 1):
        raise ValueError("unsupported reference basis")
    return edges, weights, values.reshape(len(weights), count, components)


def boundary(cells):
    faces = np.concatenate([cells[:, idx] for idx in combinations(range(4), 3)])
    unique, counts = np.unique(np.sort(faces, axis=1), axis=0, return_counts=True)
    if np.any(counts > 2):
        raise ValueError("non-manifold reference mesh")
    return unique[counts == 1]


def connectivity(table, edges, midpoints, offset):
    if not edges:
        return table
    extra = []
    for a, b in edges:
        ids = []
        for i, j in table[:, [a, b]]:
            pair = (min(i, j), max(i, j))
            ids.append(midpoints.setdefault(pair, offset + len(midpoints)))
        extra.append(ids)
    return np.column_stack([table, *extra])


def assemble(points, cells, indices, weights, gradients, young, poisson, n):
    # Kelvin representation: six orthonormal components of symmetric strain.
    # The material operator has one volumetric and five deviatoric eigenmodes.
    normal = np.r_[np.ones(3), np.zeros(3)] / np.sqrt(3)
    volumetric = np.outer(normal, normal)
    material = young * (
        (np.eye(6) - volumetric) / (1 + poisson) + volumetric / (1 - 2 * poisson)
    )
    rows, cols, data = [], [], []
    volumes = 0.0
    for start in range(0, len(cells), 256):
        block = slice(start, start + 256)
        nodes = indices[block]
        corners = points[cells[block]]
        jac = (corners[:, 1:] - corners[:, :1]).transpose(0, 2, 1)
        det = np.linalg.det(jac)
        if not (np.isfinite(det).all() and np.all(det > 0)):
            raise ValueError("inverted reference element")
        volumes += float(det.sum() * weights.sum())
        nd = nodes.shape[1]
        ids = np.hstack([nodes + axis * n for axis in range(3)]).astype(np.int32)
        local = np.zeros((len(nodes), 3 * nd, 3 * nd))
        for weight, grad in zip(weights, gradients, strict=True):
            dx, dy, dz = np.linalg.solve(
                jac.transpose(0, 2, 1), np.broadcast_to(grad.T, (len(nodes), 3, nd))
            ).transpose(1, 0, 2)
            z = np.zeros_like(dx)
            b = np.stack(
                [
                    np.hstack(triple)
                    for triple in (
                        (dx, z, z),
                        (z, dy, z),
                        (z, z, dz),
                        (dy, dx, z),
                        (z, dz, dy),
                        (dz, z, dx),
                    )
                ],
                axis=1,
            )
            b[:, 3:] /= np.sqrt(2)
            local += (b.transpose(0, 2, 1) @ material @ b) * (
                weight * det[:, None, None]
            )
        rows.append(np.repeat(ids, 3 * nd, axis=1).ravel())
        cols.append(np.tile(ids, (1, 3 * nd)).ravel())
        data.append(local.ravel())
    matrix = coo_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))),
        shape=(3 * n, 3 * n),
    )
    return matrix.tocsr(), volumes


def solve(points, cells, design, degree, *, rotation, translation, maxiter=12000):
    if (
        type(degree) is not int
        or degree not in (1, 2)
        or rotation.shape != (3, 3)
        or not (
            np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-12)
            and np.linalg.det(rotation) > 0
        )
    ):
        raise ValueError("invalid reference setup")
    world = points @ rotation.T + translation
    axis = rotation[:, 0]
    force = rotation @ design.force
    ends = boundary(cells)
    coordinate = (world - translation) @ axis
    midpoints = {}
    edges, w, g = basis(3, degree)
    indices = connectivity(cells, edges, midpoints, len(points))
    n = len(points) + len(midpoints)
    # Independent support detection and traction integration from induced facets.
    surface_edges, weights, functions = basis(2, degree)
    loads = np.zeros((3, n))
    fixed = np.zeros(n, dtype=bool)
    for plane in (0.0, design.length):
        faces = ends[(np.abs(coordinate[ends] - plane) < 1e-8).all(axis=1)]
        boundary_ids = connectivity(faces, surface_edges, midpoints, len(points))
        if len(midpoints) + len(points) != n or not len(faces):
            raise ValueError("unmatched reference boundary")
        a, b, c = world[faces].transpose(1, 0, 2)
        area2 = np.linalg.norm(np.cross(a - b, c - b), axis=1)
        if not np.isclose(
            area2.sum() / 2, design.width * design.depth, atol=0, rtol=1e-8
        ):
            raise ValueError("wrong reference interface area")
        if plane == 0:
            fixed[boundary_ids] = True
        else:
            fractions = (
                area2[:, None]
                * (weights @ functions[:, :, 0])
                / (design.width * design.depth)
            )
            for component, value in enumerate(force):
                np.add.at(loads[component], boundary_ids, value * fractions)
    if not np.allclose(loads.sum(axis=1), force, rtol=1e-11, atol=1e-11):
        raise ValueError("incorrect resultant")
    k, volume = assemble(world, cells, indices, w, g, 70000.0, 0.33, n)
    free = np.tile(~fixed, 3)
    reduced = k[free][:, free]
    rhs = loads.ravel()[free]
    steps = 0

    def iteration(_):
        nonlocal steps
        steps += 1

    u, info = cg(
        reduced,
        rhs,
        rtol=1e-10,
        atol=0.0,
        M=diags(1 / reduced.diagonal()),
        maxiter=maxiter,
        callback=iteration,
    )
    residual = float(np.linalg.norm(reduced @ u - rhs) / np.linalg.norm(rhs))
    if info != 0 or not residual < 1e-7 or not np.isfinite(u).all():
        raise ValueError("reference solver did not converge")
    displacements = np.zeros(3 * n)
    displacements[free] = u
    work = float(u @ rhs)
    if not 0 < work < np.inf:
        raise ValueError("invalid reference compliance")
    return {
        "compliance_nmm": work,
        "energy_nmm": float(u @ (reduced @ u)) / 2,
        "max_displacement_mm": float(
            np.linalg.norm(displacements.reshape(3, n), axis=0).max()
        ),
        "integrated_volume_mm3": volume,
        "relative_residual": residual,
        "iterations": steps,
        "dofs": 3 * n,
    }
