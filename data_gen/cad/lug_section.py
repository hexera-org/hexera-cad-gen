"""Local plane-stress surrogate. Quadratic triangles, mm, N, MPa; not a 3D rating."""

import math

import numpy as np


def material(modulus, nu):
    if not (1000 <= modulus <= 1e6 and 0 <= nu < 0.5):
        raise ValueError("invalid elastic material")
    return (
        modulus / (1 - nu**2) * np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]])
    )


def gradients(nodes, uv):
    """Physical engineering strain matrix for T6 ordering 0,1,2,01,12,20."""
    u, v = uv
    a = 1 - u - v
    deriv = np.array(
        [
            [1 - 4 * a, 4 * u - 1, 0, 4 * (a - u), 4 * v, -4 * v],
            [1 - 4 * a, 0, 4 * v - 1, -4 * u, 4 * u, 4 * (a - v)],
        ]
    )
    jac = deriv @ nodes
    det = np.linalg.det(jac)
    if not np.all(det > 1e-12):
        raise ValueError("inverted section element")
    grad = np.linalg.inv(jac) @ deriv
    b = np.zeros((len(nodes), 3, 12))
    b[:, 0, ::2] = b[:, 2, 1::2] = grad[:, 0, :]
    b[:, 1, 1::2] = b[:, 2, ::2] = grad[:, 1, :]
    return b, det


def stiffness(xy, triangles, elastic, depth):
    if len(xy) > 4200 or len(triangles) > 2500:
        raise ValueError("section mesh budget exceeded")
    coords = xy[triangles]
    dofs = (2 * triangles[:, :, None] + np.arange(2)).reshape(-1, 12)
    local = np.zeros((len(coords), 12, 12))
    # Symmetric six-point rule, weights normalized to the reference area 1/2.
    for a, w in (
        (0.445948490915965, 0.111690794839005),
        (0.091576213509771, 0.054975871827661),
    ):
        for uv in ((a, a), (1 - 2 * a, a), (a, 1 - 2 * a)):
            b, det = gradients(coords, uv)
            local += (b.transpose(0, 2, 1) @ elastic @ b) * (w * det * depth)[
                :, None, None
            ]
    k = np.zeros((2 * len(xy),) * 2)
    np.add.at(k, (dofs[:, :, None], dofs[:, None, :]), local)
    return k, dofs


def constrained(k, dofs, fixed, loads):
    """Eliminate one mesh adjacency layer at a time (block tridiagonal)."""
    # Only nodes on the previous and next fronts can couple to this layer.
    available = ~fixed.copy()
    fronts = []
    while available.any():
        if not fronts:
            indices = np.flatnonzero(available)[:1]
        else:
            previous = np.zeros_like(fixed)
            previous[fronts[-1]] = True
            neighbors = np.unique(dofs[previous[dofs].any(axis=1)])
            indices = neighbors[available[neighbors]]
            if not len(indices):
                raise ValueError("disconnected section mesh")
        available[indices] = False
        fronts.append(indices)
    result = np.zeros_like(loads)
    factors = []
    correction = rhs = 0
    for i, ids in enumerate(fronts):
        diagonal = k[np.ix_(ids, ids)] - correction
        right = loads[ids] - rhs
        if i == len(fronts) - 1:
            result[ids] = np.linalg.solve(diagonal, right)
            break
        coupling = k[np.ix_(ids, fronts[i + 1])]
        block = np.linalg.solve(diagonal, np.hstack((right, coupling)))
        result[ids] = block[:, : loads.shape[1]]
        factors.append(block[:, loads.shape[1] :])
        correction = coupling.T @ factors[-1]
        rhs = coupling.T @ result[ids]
    for i in reversed(range(len(factors))):
        result[fronts[i]] -= factors[i] @ result[fronts[i + 1]]
    return result


def solve(xy, triangles, edges, roots, radius, base, low, high, force, modulus, nu):
    """Two load profiles, equal total load. Clamp only the remote back edge."""
    elastic = material(modulus, nu)
    # Match I = pi*r^4/4 for bending across a rectangular strip of width 2r.
    depth = 3 * math.pi * radius / 8
    k, dofs = stiffness(xy, triangles, elastic, depth)
    loads = np.zeros((len(k), 2))
    for edge in edges:
        a, b, mid = edge
        length = abs(xy[b, 1] - xy[a, 1])
        for node, weight in ((a, 1), (b, 1), (mid, 4)):
            t = (xy[node, 1] - low) / (high - low)
            loads[2 * node] += (
                force * length * weight / (6 * (high - low)) * np.array([1, 2 * t])
            )
    centers = np.array([(high + low) / 2, (2 * high + low) / 3])
    if not (
        np.allclose(loads.sum(axis=0), force, rtol=1e-9)
        and np.allclose(xy[:, 1] @ loads[::2], force * centers, rtol=1e-9)
    ):
        raise ValueError("unbalanced section load")
    fixed = np.repeat(abs(xy[:, 1] + base) < 1e-8, 2)
    if fixed.sum() < 6:
        raise ValueError("missing section support")
    disp = constrained(k, dofs, fixed, loads)
    internal = k @ disp
    residual = internal - loads
    if not np.max(abs(residual[~fixed])) < 1e-7 * force:
        raise ValueError("unresolved section equilibrium")
    residual[~fixed] = 0
    balance = residual + loads
    moment = xy[:, 0] @ balance[1::2] - xy[:, 1] @ balance[::2]
    error = np.maximum(
        np.abs(moment) / (force * centers),
        np.hypot(balance[::2].sum(axis=0), balance[1::2].sum(axis=0)) / force,
    )
    work = (disp * loads).sum(axis=0)
    if not (
        np.max(error) < 1e-7
        and np.all(work > 0)
        and np.allclose(work, (disp * internal).sum(axis=0), rtol=1e-8)
    ):
        raise ValueError("unbalanced section reactions")
    # Sample the free surface at each curved edge midpoint, not at the
    # remote clamp or concentrated ends of the applied traction.
    root_nodes = set(roots[:, 2].tolist())
    samples = []
    for j, uv in enumerate(((0.5, 0), (0.5, 0.5), (0, 0.5))):
        selected = np.isin(triangles[:, 3 + j], list(root_nodes))
        if not selected.any():
            continue
        b, _ = gradients(xy[triangles[selected]], uv)
        stress = elastic @ b @ disp[dofs[selected]]
        sx, sy, shear = stress.transpose(1, 0, 2)
        vm = np.sqrt(sx * sx + sy * sy - sx * sy + 3 * shear**2)
        samples.extend(zip(triangles[selected, 3 + j], vm, strict=True))
    if {int(i) for i, _ in samples} != root_nodes or len(samples) != len(roots):
        raise ValueError("unmatched fillet samples")
    result = {}
    for col, name in enumerate(("uniform", "tip_biased")):
        node, peak = max(samples, key=lambda s: s[1][col])
        nominal = 4 * force * centers[col] / (math.pi * radius**3)
        result[name] = {
            "root_mpa": float(peak[col]),
            "xy_mm": xy[node].tolist(),
            "nominal_bending_mpa": float(nominal),
            "load_center_mm": float(centers[col]),
            "work_deflection_mm": float(work[col] / force),
            "balance_error": float(error[col]),
        }
    return result
