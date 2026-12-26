"""3D solid sensitivity: clamped cylindrical lugs, unilateral radial foundation.

The measured straight land is represented by a polygonal prism. No fillet stress,
plasticity, friction, plate flexure or shaft compliance credit. mm, N and MPa.
"""

import math

import numpy as np

from . import lug_section


def prism(radius, n):
    # Rings extruded in layers. Sort the triangle vertices before splitting each
    # triangular prism so adjacent cells share the same diagonal.
    if n not in (12, 24, 36) or not 2.9 < radius < 5.1:
        raise ValueError("unsupported lug volume mesh")
    angle = np.arange(n) * math.tau / n
    unit = np.column_stack((np.cos(angle), np.sin(angle)))
    rings = n // 12 + 1
    xy = np.vstack(
        [np.zeros((1, 2)), *[unit * (radius * j / rings) for j in range(1, rings + 1)]]
    )
    stride = len(xy)
    faces = []
    for j in range(n):
        a, b = 1 + j, 1 + (j + 1) % n
        faces.append([0, a, b])
        for _ in range(1, rings):
            faces.extend([[a, b, a + n], [a + n, b, b + n]])
            a, b = a + n, b + n
    levels = np.r_[0, np.linspace(0.22, 3.23, n // 6 + 1), 3.4]
    xyz = np.vstack([np.column_stack((xy, np.full(stride, z))) for z in levels])
    cells = []
    for j in range(len(levels) - 1):
        for a, b, c in np.sort(faces) + j * stride:
            cells.extend(
                [
                    [a, b, c, c + stride],
                    [a, b, b + stride, c + stride],
                    [a, a + stride, b + stride, c + stride],
                ]
            )
    site = (
        np.arange(stride - n, stride) + np.arange(1, len(levels) - 1)[:, None] * stride
    )
    areas = np.full(site.shape, math.tau * radius / n * 3.01 / (len(site) - 1))
    areas[[0, -1]] *= 0.5
    return (
        xyz,
        np.array(cells),
        site.ravel(),
        areas.ravel(),
        np.tile(unit, (len(site), 1)),
    )


def stiffness(xyz, cells, modulus, nu):
    if not (0 < modulus <= 1e6 and 0 < nu < 0.5 and len(xyz) <= 1600):
        raise ValueError("invalid volume problem")
    nodes = xyz[cells]
    jac = nodes[:, 1:] - nodes[:, :1]
    volumes = abs(np.linalg.det(jac)) / 6
    if not np.all(volumes > 1e-10):
        raise ValueError("collapsed tetrahedron")
    grad = np.linalg.inv(jac) @ np.column_stack((-np.ones(3), np.eye(3)))
    strain = np.zeros((len(cells), 6, 12))
    for i in range(3):
        j = (i + 1) % 3
        strain[:, i, i::3] = grad[:, i]
        strain[:, 3 + i, i::3] = grad[:, j]
        strain[:, 3 + i, j::3] = grad[:, i]
    g = modulus / (2 * (1 + nu))
    elastic = np.diag([2 * g] * 3 + [g] * 3)
    elastic[:3, :3] += 2 * g * nu / (1 - 2 * nu)
    element = (strain.transpose(0, 2, 1) @ elastic @ strain) * volumes[:, None, None]
    dofs = (3 * cells[:, :, None] + np.arange(3)).reshape(-1, 12)
    k = np.zeros((3 * len(xyz),) * 2)
    np.add.at(k, (dofs[:, :, None], dofs[:, None, :]), element)
    return k, dofs, volumes.sum()


def compliance(radius, n):
    xyz, cells, sites, area, normals = prism(radius, n)
    k, dofs, volume = stiffness(xyz, cells, 70000, 0.30)
    expected = 0.5 * n * math.sin(math.tau / n) * radius**2 * 3.4
    if not math.isclose(volume, expected, rel_tol=1e-9):
        raise ValueError("incomplete volume")
    loads = np.zeros((len(k), len(sites)))
    for i in range(2):
        loads[sites * 3 + i, np.arange(len(sites))] = normals[:, i]
    fixed = np.repeat(xyz[:, 2] == 0, 3)
    disp = lug_section.constrained(k, dofs, fixed, loads)
    residual = k @ disp - loads
    reactions = residual.copy()
    reactions[~fixed] = 0
    total = (loads + reactions).reshape(len(xyz), 3, -1).transpose(2, 0, 1)
    error = max(
        abs(residual[~fixed]).max(),
        abs(total.sum(axis=1)).max(),
        abs(np.cross(xyz, total).sum(axis=1)).max(),
    )
    c = loads.T @ disp
    if not error < 1e-7 or not np.allclose(c, c.T, atol=1e-12):
        raise ValueError("unbalanced 3D solution")
    return (
        c,
        normals,
        area,
        {
            "nodes": len(xyz),
            "tetrahedra": len(cells),
            "balance_error": float(error),
            "volume_mm3": float(volume),
        },
    )


def contact(c, normals, area, approach, gap, foundation):
    # Solve complementarity on the surface condensed from the solid stiffness.
    if not (0 < gap < 0.2 and 0 < foundation <= 1e6 and 0 <= approach < 0.5):
        raise ValueError("invalid contact state")
    target = approach * normals[:, 1] - gap
    a = c + np.diag(1 / (area * foundation))
    active = target > 0
    for _ in range(24):
        f = np.zeros(len(area))
        f[active] = np.linalg.solve(a[np.ix_(active, active)], target[active])
        slack = a @ f - target
        if min(f) >= -1e-8 and min(slack) >= -1e-10 and max(abs(slack * f)) < 1e-8:
            return {
                "reaction_n": float(f @ normals[:, 1]),
                "peak_pressure_mpa": float(max(f / area)),
                "active_nodes": int(active.sum()),
                "max_lug_deflection_mm": float(abs(c @ f).max()),
            }
        active = (f > 1e-8) | (slack < -1e-10)
    raise ValueError("contact iteration did not converge")


def screen(profile, arm, torque_nm, factor):
    if not 10 < arm < 30 or not 0 < torque_nm <= 50 or not 1 <= factor <= 10:
        raise ValueError("unsupported volume case")
    target = 1000 * torque_nm * factor / arm
    meshes = []
    for n in (12, 24, 36):
        c, normals, area, mesh = compliance(profile.radius - 0.005, n)
        mesh["cases"] = {}
        for name, offset in [("centered", 0), ("opposed", 0.025)]:
            for stiffness_n in (4375, 17500):
                gaps = [profile.gap + 0.01 + sign * offset for sign in (-1, 1)]
                lo, hi = 0.0, 0.25
                for _ in range(38):
                    travel = (lo + hi) / 2
                    loads = [
                        contact(c, normals, area, travel, gap, stiffness_n)
                        for gap in gaps
                    ]
                    force = sum(v["reaction_n"] for v in loads)
                    if force > target:
                        hi = travel
                    else:
                        lo = travel
                if abs(force / target - 1) > 1e-6:
                    raise ValueError("unbalanced torque")
                mesh["cases"][f"{name}-{stiffness_n}"] = {
                    "contacts": loads,
                    "gaps_mm": gaps,
                    "travel_mm": travel,
                    "max_share": max(v["reaction_n"] for v in loads) / force,
                    "symmetric_reversal_deg": 4
                    * math.degrees(math.asin(travel / (2 * arm))),
                }
        meshes.append(mesh)
    changes = {
        k: abs(meshes[-2]["cases"][k]["travel_mm"] / v["travel_mm"] - 1)
        for k, v in meshes[-1]["cases"].items()
    }
    return {
        "scope": "Fixed-axis tangential displacement, two clamped prismatic lugs, elastic foundation. No root stress or assembly rating.",
        "modulus_mpa": 70000,
        "nu": 0.3,
        "radius_mm": profile.radius - 0.005,
        "arm_mm": arm,
        "factored_torque_nm": torque_nm * factor,
        "meshes": meshes,
        "travel_relative_change": changes,
        "travel_refined": max(changes.values()) < 0.01,
        "manufacturing_qualified": False,
        "release": "HOLD",
    }
