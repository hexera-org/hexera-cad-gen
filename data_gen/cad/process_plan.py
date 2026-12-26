"""Axisymmetric swept-stock simulation of the blind pockets, not machine code."""

import math

import numpy as np

from . import lug_finish


def swept(radius, depth, step, *, center=True):
    """Simulate a flat-bottom corner-radius tool, center plunge and orbit, then mouth bevel.

    Union of the continuous swept envelopes at each radial sample. Integrate
    residual and excess volume against the specified floor/corner profile.
    """
    if not (3 < radius < 5.6 and 3.5 < depth < 4 and step in (0.01, 0.005)):
        raise ValueError("unsupported stock simulation")
    cutter = 2.0
    orbit = radius - cutter
    fillet = lug_finish.FLOOR
    mouth = lug_finish.MOUTH
    # Integrate horizontal slices. For a complete circular pass the cutter
    # covers an annulus; an axial center pass clears the remaining disk.
    n = round(depth / step)
    z = (np.arange(n) + 0.5) * depth / n
    dz = np.maximum(0, z - depth + fillet)
    tool_radius = cutter - fillet + np.sqrt(np.maximum(0, fillet**2 - dz**2))
    target = (
        radius
        - fillet
        + np.sqrt(np.maximum(0, fillet**2 - dz**2))
        + np.maximum(0, mouth - z)
    )
    inner = np.maximum(0, orbit - tool_radius)
    outer = orbit + tool_radius
    if center:
        inner_area = np.maximum(0, inner**2 - tool_radius**2)
    else:
        inner_area = inner**2
    finished = np.maximum(outer, np.where(z < mouth, radius + mouth - z, 0))

    def volume(area):
        return float(math.pi * area.sum() * depth / n)

    uncut = volume(inner_area + np.maximum(0, target**2 - finished**2))
    excess = volume(np.maximum(0, finished**2 - target**2))
    return {
        "slices": n,
        "step_mm": depth / n,
        "remaining_mm3": uncut,
        "gouge_mm3": excess,
        "before_chamfer_mm3": volume(outer**2 - inner_area),
        "removed_mm3": volume(finished**2 - inner_area),
        "target_mm3": volume(target**2),
        "floor_core_diameter_mm": 0.0
        if center
        else 2 * max(0, orbit - (cutter - fillet)),
    }


def plan(nominal):
    proc = nominal["process"]
    measured = nominal["evidence"]["measured"]["finish"]["plate"]
    features = []
    for pocket in measured:
        rim = pocket["Cylinder"]["rims"][0]
        x, y, _ = rim["center_mm"]
        r = rim["radius_mm"]
        depth = -min(row["center_mm"][2] for row in pocket["Torus"]["rims"])
        if not math.isclose(
            r, proc["request"]["plate_radius"], abs_tol=1e-6
        ) or not math.isclose(depth, 3.8, abs_tol=1e-6):
            raise ValueError("unrecognized pocket geometry")
        coarse = swept(r, depth, 0.01)
        fine = swept(r, depth, 0.005)
        before = swept(r, depth, 0.005, center=False)
        if not (
            abs(coarse["removed_mm3"] - fine["removed_mm3"]) < 0.01
            and fine["remaining_mm3"] < 1e-7
            and fine["gouge_mm3"] < 1e-7
            and abs(
                before["floor_core_diameter_mm"]
                - proc["mill"]["outer_orbit_floor_core_diameter_mm"]
            )
            < 1e-5
        ):
            raise ValueError("stock verification failed")
        features.append(
            {
                "center_mm": [x, y],
                "pocket_radius_mm": r,
                "depth_mm": depth,
                "orbit_only": before,
                "coarse": coarse,
                "finished": fine,
                "operations": [
                    {
                        "tool": "4 mm R0.20 center cutting",
                        "motion": "axial center clearing",
                        "z_mm": -depth,
                    },
                    {
                        "motion": "radial feed then circular interpolation",
                        "orbit_radius_mm": r - 2,
                        "z_mm": -depth,
                    },
                    {"tool": "45 degree chamfer", "mouth_mm": lug_finish.MOUTH},
                ],
            }
        )
    if len(features) != 2 or not proc["mill"]["center_pass_clear"]:
        raise ValueError("missing center pass or feature")
    return {
        "scope": "Geometric swept envelopes only. No machine axes, feeds, fixture, cutting force or machine approval.",
        "setup": "+Z, plate before assembly",
        "step_sha256": proc["request"]["sha256"],
        "features": features,
        "holder_clearance_mm": proc["mill"]["minimum_holder_clearance_mm"],
        "cam_qualified": False,
        "release": "HOLD",
    }
