"""Whole assembly reduced 3D contact sensitivity, never a design rating."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, thread
from data_gen.cad.assembly_volume_worker import basis
from data_gen.strict import key

from .production_metadata import placements, write
from .vehicle_checks import require


def mesh(folder, case, signatures):
    request = {
        "parts": {
            part: {"sha256": v["sha256"], "signature": signatures[part]}
            for part, v in case["members"].items()
        }
    }
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for part in request["parts"]:
            name = part + ".step"
            (work / name).write_bytes(critic._artifact(folder, name))
        result = thread._worker(
            work, "cad.assembly_volume_worker", request, "volume.json"
        )
    require(
        result["components"].keys() == request["parts"].keys(), "missing assembly mesh"
    )
    return result


def equilibrium(k, rows, gaps, weights, force, unilateral):
    """Convex small-displacement energy. Positive relative approach loads a stop."""

    def state(x):
        dx = rows @ x - gaps
        active = (dx > 0) | ~unilateral
        contacts = weights * dx * active
        elastic = k @ x
        energy = 0.5 * (x @ elastic + contacts @ dx) - force @ x
        return energy, elastic + rows.T @ contacts - force, active, contacts

    x = np.zeros(len(force))
    for iteration in range(80):
        energy, residual, active, contacts = state(x)
        error = float(np.max(abs(residual))) / max(1.0, float(np.max(abs(force))))
        if error < 1e-6:
            return x, contacts, iteration, error
        subset = rows[active]
        h = k + subset.T @ (weights[active, None] * subset)
        delta = np.linalg.solve(h, residual)
        descent = delta @ residual
        for i in range(50):
            alpha = 0.5**i
            trial = x - alpha * delta
            if state(trial)[0] <= energy - 1e-4 * alpha * descent + 1e-10:
                x = trial
                break
        else:
            raise ValueError("assembly contact line search failed")
    raise ValueError("assembly contact failed to converge")


def solve(solids, sig, dims, hardware, load, preload, order, sign, offset=0.0):
    # Each component has a separate displacement field. Repeated station
    # hardware is translated, not re-meshed; orientation is checked in placements.
    p = placements(sig)
    n = 30 if order == 2 else 60
    size = len(sig) * n
    k = np.zeros((size, size))
    force = np.zeros(size)
    blocks = {}
    for i, (name, instance) in enumerate(p.items()):
        solid = solids[instance["file"][:-5]]
        sl = slice(i * n, (i + 1) * n)
        blocks[name] = (
            sl,
            np.array(solid["center"]) + instance["translation_mm"],
            np.array(solid["scale"]),
        )
        modulus = 70000 if name in ("plate", "hub") else 200000
        k[sl, sl] = np.array(solid["unit_stiffness"])[:n, :n] * modulus
    k = (k + k.T) / 2
    # A weak reference removes free rigid modes (notably loose retainers).
    # Report the parasitic generalized force and reject substantial reliance.
    regularizer = 0.001
    k.flat[:: size + 1] += regularizer
    rows = []
    labels = []
    gaps = []
    weights = []
    one_sided = []

    def sample(name, point, direction):
        sl, center, scale = blocks[name]
        v = np.zeros(size)
        v[sl] = np.outer(
            basis(((np.asarray(point) - center) / scale)[None, :], order)[0], direction
        ).ravel()
        return v

    def link(a, b, point, direction, kind, gap=0.0, spring=1e5, bilateral=False):
        row = sample(a, point, direction)
        if b:
            row -= sample(b, point, direction)
        rows.append(row)
        labels.append(kind)
        gaps.append(gap)
        weights.append(spring)
        one_sided.append(not bilateral)

    x, y, z = np.eye(3)
    shaft, torque, axial, pcd = load
    r = shaft / 2
    h = dims["height"] - dims["end"]
    pin = dims["pin"] / 2
    arm = pcd / 2 - dims["lug_inset"]
    base = dims["thick"]
    plate = hardware["plate"]
    washer = hardware["washer"]
    count = dims["holes"]

    def radial(angle):
        return np.array([math.cos(angle), math.sin(angle), 0.0])

    rotation = np.zeros(size)
    for j in range(12):
        a = j * math.tau / 12
        u = radial(a)
        v = np.cross(z, u)
        point = 0.8 * r * u - 20 * z
        rotation += sample("shaft", point, v) / (12 * 0.8 * r)
        force -= sample("shaft", point, z) * axial / 12
        for axis in (x, y, z):
            link(
                "plate",
                None,
                (hardware["plate_outer"] - 1.2) * u - plate * z,
                axis,
                "support",
                spring=1e6,
                bilateral=True,
            )
        for zz in (2, h - 2 * pin):
            link("shaft", "hub", r * u + zz * z, u, "pilot", dims["radial"])
    force += rotation * sign * torque * 1000
    for side in (-1, 1):
        for part, xx in [("shaft", 0.72 * r), ("hub", (dims["hub"] / 2 + r) / 2)]:
            for j in range(8):
                normal = y * math.cos(j * math.pi / 4) + z * math.sin(j * math.pi / 4)
                link(
                    "pin",
                    part,
                    [side * xx, 0, h] + pin * normal,
                    normal,
                    "pin-" + part,
                    dims["drill"],
                    5e4,
                )
        for zz in (-0.5, -1.7, -3.0):
            for j in range(12):
                u = radial(j * math.tau / 12)
                link(
                    "hub",
                    "plate",
                    [side * arm, 0, zz] + u * dims["lug_radius"],
                    u,
                    "lug" + str(side),
                    dims["lug_gap"] + offset * u[1],
                    1.5e4,
                )
    # Retention: radial keeper clearance and unilateral axial escape stops.
    keep_x = dims["hub"] / 2 + dims["wire"] / 2 + 0.3
    for side in (-1, 1):
        for normal in (x, -x, z, -z):
            link(
                "keeper",
                "pin",
                [keep_x, side * 0.6 * pin, h],
                normal,
                "keeper-hole",
                0.1,
            )
        link(
            "keeper",
            "pin",
            [keep_x, side * (pin + 1), h],
            -side * y,
            "formed-stop",
            0.6,
        )
    link("keeper", "hub", [keep_x, 0, h], -x, "keeper-stop", 0.3)
    link("pin", "hub", [-dims["hub"] / 2, 0, h], x, "head-stop", 0.25)
    for j in range(count):
        a = math.radians(dims["phase"]) + math.tau * j / count
        station = pcd / 2 * radial(a)
        bolt, upper, lower, nut = (
            f"{t}_{j}" for t in ("bolt", "upper", "lower", "nut")
        )
        for angle in range(4):
            u = radial(angle * math.pi / 2)
            for first, second, zz in [
                (bolt, upper, base + washer),
                (upper, "hub", base),
                ("plate", lower, -plate),
                (lower, nut, -plate - washer),
            ]:
                link(first, second, station + u * 3 + z * zz, -z, "bearing", spring=2e5)
            point = station + u * 1.7 - z * (plate + washer + hardware["nut"] / 2)
            # Initial thread closure, not a prescribed or measured bolt force.
            for axis in (x, y, z):
                vertical = axis is z
                link(
                    bolt,
                    nut,
                    point,
                    axis,
                    "thread-z" if vertical else "thread-side",
                    -preload / 4e5 if vertical else 0,
                    1e5,
                    True,
                )
            for part, zz, gap in [
                ("hub", base / 2, 0.25),
                ("plate", -plate / 2, 0.25),
                (upper, base + washer / 2, 0.2),
                (lower, -plate - washer / 2, 0.2),
            ]:
                link(bolt, part, station + 2 * u + zz * z, u, "shank-" + part, gap)
        for da in (-0.28, 0.28):
            link("hub", "plate", pcd / 2 * radial(a + da), -z, "seat", spring=5e5)
    rows = np.stack(rows)
    displacement, reaction, iterations, error = equilibrium(
        k, rows, np.array(gaps), np.array(weights), force, np.array(one_sided)
    )
    rotation_deg = math.degrees(rotation @ displacement)
    groups = {}
    for name, value in zip(labels, reaction, strict=True):
        group = groups.setdefault(
            name, {"active": 0, "sum_abs_n": 0.0, "peak_abs_n": 0.0}
        )
        group["active"] += int(abs(value) > 1e-6)
        group["sum_abs_n"] += float(abs(value))
        group["peak_abs_n"] = max(group["peak_abs_n"], float(abs(value)))
    regularization = float(np.linalg.norm(displacement) * regularizer)
    require(
        math.isfinite(rotation_deg)
        and sign * rotation_deg > 0
        and regularization < 0.1
        and np.isfinite(reaction).all(),
        "unresolved drive load path",
    )
    require(
        groups["pin-shaft"]["active"]
        and groups["pin-hub"]["active"]
        and groups["seat"]["active"]
        and groups["thread-z"]["active"]
        and (groups["lug1"]["active"] or groups["lug-1"]["active"]),
        "open drive load path",
    )
    return {
        "iteration_count": iterations,
        "relative_residual": error,
        "regularization_norm_n": regularization,
        "rotation_deg": rotation_deg,
        "groups": groups,
        "dof": size,
        "contact_rows": len(rows),
        "instance_centroid_displacement_mm": {
            name: displacement[sl][:3].tolist() for name, (sl, _, _) in blocks.items()
        },
    }


def screen(folder, case, nominal, info):
    signatures = nominal["process"]["request"]["signatures"]
    source = nominal["process"]["request"]["sha256"]
    require(
        source
        == case["sha256"]
        == attachment.digest(critic._artifact(folder, "assembly.step", 32 * 1024**2)),
        "wrong structural source",
    )
    data = mesh(folder, case, signatures)
    return analyze(folder, nominal, info, data)


def analyze(folder, nominal, info, data):
    signatures = nominal["process"]["request"]["signatures"]
    solids = data["components"]
    low = max(v["minimum_target_per_bolt_n"] for v in nominal["retention"])
    high = min(v["maximum_target_per_bolt_n"] for v in nominal["retention"])
    require(0 < low < high, "no preload range")
    rows = {}
    for order in (2, 3):
        for name, offset, preload in [
            ("centered", 0, (low + high) / 2),
            ("offset-low", 0.025, low),
            ("offset-high", 0.025, high),
        ]:
            trials = [
                solve(
                    solids,
                    signatures,
                    info["dimensions"],
                    info["hardware"],
                    info["load"],
                    preload,
                    order,
                    sign,
                    offset,
                )
                for sign in (-1, 1)
            ]
            reversal = trials[1]["rotation_deg"] - trials[0]["rotation_deg"]
            rows[f"{name}-{order}"] = {
                "order": order,
                "offset_mm": offset,
                "closure_scale_n": preload,
                "directions": trials,
                "reversal_deg": reversal,
                "exceeds_limit": reversal > 0.5,
            }
    changes = {
        name: abs(
            rows[name + "-2"]["reversal_deg"] / rows[name + "-3"]["reversal_deg"] - 1
        )
        for name in ("centered", "offset-low", "offset-high")
    }
    result = {
        "schema": "hexera/assembly-contact/1",
        "release": "HOLD",
        "manufacturing_qualified": False,
        "step_sha256": nominal["process"]["request"]["sha256"],
        "instances": len(signatures),
        "mesh_id": key(data),
        "exemplars": {
            k: {n: x for n, x in v.items() if n != "unit_stiffness"}
            for k, v in solids.items()
        },
        "order_relative_change": changes,
        "cases": rows,
        "scope": "Whole installed baseline. T4 energy reduced to degree 2/3 modes per solid. Discrete frictionless penalty stops, tied thread samples with imposed closure, supported outer plate rim. E=70/200 GPa, nu=0.30. No stress rating, verified preload, friction, fatigue, nonlinear material or convergence claim.",
    }
    write(folder / "assembly-contact.json", result)
    return result
