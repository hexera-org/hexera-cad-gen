"""Separate, non-author gauges over replayed product geometry, in mm."""

import math
import subprocess
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import attachment, critic, history
from data_gen.isolation import ENV, kernel
from data_gen.program import identifier
from data_gen.strict import loads

EPS = 1e-5


def require(ok, label):
    if not ok:
        raise ValueError(label)


def records(root):
    report = loads(critic._artifact(root, "product.json"))
    assembly = critic._artifact(root, "assembly.step", 32 * 1024**2)
    require(
        attachment.digest(assembly) == report["assembly"]["assembly_sha256"],
        "changed product",
    )
    result = {}
    for tag, row in report["members"].items():
        identifier(tag)
        record = history.recover(root / tag / "model.step", replay=True)
        require(record["step_sha256"] == row["step_sha256"], "changed part")
        result[tag] = record["history"]
    return report, result


def cylinders(record):
    for face in record["brep"]["faces"]:
        if face["surface"] != "Cylinder":
            continue
        c = face["cylinder"]
        require(abs(c["axis"][2]) > 1 - 1e-9, "non-axial cylinder")
        yield (
            *c["axis_point_mm"][:2],
            c["diameter_mm"] / 2,
            c["inward"],
            face["occ_bounds_mm"][2],
            face["occ_bounds_mm"][5],
        )


def _curve_distance(control, center):
    # Endpoints and all stationary distances to a point on the cubic.
    a, b, c, d = np.asarray(control)[:, :2]
    coeff = np.array(
        [a - center, 3 * (b - a), 3 * (c - 2 * b + a), d - 3 * c + 3 * b - a]
    )
    poly = np.polynomial.polynomial
    roots = poly.polyroots(sum(np.convolve(col, poly.polyder(col)) for col in coeff.T))
    ts = [0.0, 1.0, *[r.real for r in roots if abs(r.imag) < 1e-7 and 0 <= r.real <= 1]]
    return float(np.linalg.norm(poly.polyval(ts, coeff), axis=0).min())


def rib(record, z):
    facts = record["measured_step"]
    require(
        math.dist(facts["bounds"], [0, -24.389121217, z, 406.4, 24.389121217, z + 4])
        < EPS,
        "rib datum",
    )
    holes = list(cylinders(record))
    require(
        7 <= len(holes) <= 11 and facts["boundary_euler"] == 2 - 2 * len(holes),
        "rib openings",
    )
    for x, y, r, inward, low, high in holes:
        require(
            inward
            and abs(y) < EPS
            and 15 <= x - r
            and x + r <= 350
            and abs(low - z) < EPS
            and abs(high - z - 4) < EPS,
            "rib through wall",
        )
    light = holes.copy()
    for x, r in ((0.28 * 406.4, 12.2), (0.68 * 406.4, 7.2)):
        matches = [h for h in holes if math.dist(h[:3], [x, 0, r]) < EPS]
        require(len(matches) == 1, "spar hole")
        light.remove(matches[0])
    area = math.pi * sum(h[2] ** 2 for h in light)
    require(area >= 2000 and all(6 <= h[2] <= 16 for h in light), "lightening area")
    curves = [
        e["cubic_controls_mm"]
        for e in record["brep"]["edges"]
        if e.get("cubic_controls_mm")
    ]
    require(len(curves) == 12, "missing airfoil trims")
    t = np.linspace(0, 1, 257)
    basis = np.stack(
        [(1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3], axis=1
    )
    points = np.vstack([basis @ np.array(p) for p in curves])
    x = np.clip(points[:, 0] / 406.4, 0, 1)
    expected = (
        406.4
        * 0.6
        * (
            0.2969 * np.sqrt(x)
            - 0.126 * x
            - 0.3516 * x * x
            + 0.2843 * x**3
            - 0.1015 * x**4
        )
    )
    error = float(np.max(np.abs(np.abs(points[:, 1]) - expected)))
    require(error < 0.005, "airfoil error")
    web = min(math.dist(a[:2], b[:2]) - a[2] - b[2] for a, b in combinations(holes, 2))
    edge = min(_curve_distance(p, h[:2]) - h[2] for p in curves for h in holes)
    require(min(web, edge) >= 4 - EPS, "short rib web")
    return {
        "lightening_area_mm2": area,
        "hole_web_mm": web,
        "edge_web_mm": edge,
        "max_sample_error_mm": error,
        "samples": len(x),
    }


def panel(root, count, span):
    report, parts = records(root)
    require(
        set(parts) == {"main_spar", "rear_spar", *(f"rib_{i}" for i in range(count))},
        "panel members",
    )
    for name, x, r, wall in (
        ("main_spar", 0.28 * 406.4, 12, 2),
        ("rear_spar", 0.68 * 406.4, 7, 1.5),
    ):
        surfaces = list(cylinders(parts[name]))
        require(len(surfaces) == 2, "spar walls")
        for a, b, radius, inside, lo, hi in surfaces:
            require(
                math.dist(
                    [a, b, radius, lo, hi], [x, 0, r - wall if inside else r, 0, span]
                )
                < EPS,
                "spar dimensions",
            )
    rows = [rib(parts[f"rib_{i}"], i * (span - 4) / (count - 1)) for i in range(count)]
    require(
        all(row["hole_web_mm"] >= 5 - EPS for row in rows), "insufficient revised web"
    )
    pairs = report["assembly"]["pairs"]
    gaps = [
        r["distance_mm"]
        for r in pairs
        if sum(name.startswith("rib_") for name in r["parts"]) == 1
    ]
    require(
        len(pairs) == math.comb(count + 2, 2)
        and len(gaps) == 2 * count
        and all(abs(g - 0.2) < EPS for g in gaps),
        "spar registration",
    )
    return {
        "ribs": count,
        "spar_interfaces": len(gaps),
        "pairs": len(pairs),
        "minimum_gap_mm": min(gaps),
        "sections": rows,
    }


def track(record, z):
    graph = record["brep"]
    candidates = [
        face
        for face in graph["faces"]
        if face["surface"] == "Plane"
        and abs(face["centroid_mm"][2] - z) < EPS
        and len(face["loops"]) == 2
        and abs(face["normal"][2]) > 1 - 1e-8
    ]
    require(len(candidates) == 1, "missing track plane")
    face = candidates[0]
    radii = []
    for loop in face["loops"]:
        require(
            len(loop) == 1 and graph["edges"][loop[0]]["curve"] == "Circle",
            "interrupted track",
        )
        radii.append(graph["edges"][loop[0]]["length_mm"] / math.tau)
    inner, outer = sorted(radii)
    require(
        abs(face["area_mm2"] - math.pi * (outer**2 - inner**2)) < EPS
        and math.hypot(*face["centroid_mm"][:2]) < EPS,
        "off-center track",
    )
    return [inner, outer]


def channels(raw, count):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "disc.step").write_bytes(raw)
        subprocess.run(
            kernel(work, "cad.channel_worker", str(count)),
            check=True,
            timeout=60,
            env=ENV,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = loads(critic._artifact(work, "channels.json"))
    rows = result["channels"]
    require(
        result["sha256"] == attachment.digest(raw)
        and len(rows) == count
        and all(abs(v - 64 * 10 * 8.98) < EPS and blocked == 0 for v, blocked in rows),
        "obstructed radial channel",
    )
    return len(rows)


def rotor(root, vanes):
    _, parts = records(root)
    (record,) = parts.values()
    facts = record["measured_step"]
    require(
        math.dist(facts["bounds"], [-156, -156, 0, 156, 156, 50]) < EPS,
        "rotor envelope",
    )
    require(math.hypot(*facts["center_mm"][:2]) < EPS, "rotor centroid")
    holes = [
        c
        for c in cylinders(record)
        if c[3] and abs(c[4] - 42) < EPS and abs(c[5] - 50) < EPS
    ]
    expected = [
        [0, 0, 32.5],
        *[
            [56 * math.cos(math.tau * i / 5), 56 * math.sin(math.tau * i / 5), 8]
            for i in range(5)
        ],
    ]
    require(
        len(holes) == 6
        and all(min(math.dist(h[:3], p) for h in holes) < EPS for p in expected),
        "bolt pattern or register",
    )
    tracks = [track(record, z) for z in (0, 25)]
    require(
        all(lo <= 104 + EPS and hi >= 154 - EPS for lo, hi in tracks),
        "pad track encroachment",
    )
    require(tracks[1][0] <= 103.5 + EPS, "insufficient pad margin")
    faces = [
        f
        for f in record["brep"]["faces"]
        if f["surface"] == "Plane"
        and abs(f["occ_bounds_mm"][2] - 8) < EPS
        and abs(f["occ_bounds_mm"][5] - 17) < EPS
    ]
    require(len(faces) == 4 * vanes, "vane count")
    for i in range(vanes):
        a = i * math.tau / vanes - math.pi
        u, v = math.cos(a), math.sin(a)
        for x, y, length in ((102, 0, 5), (154, 0, 5), (128, -2.5, 52), (128, 2.5, 52)):
            target = [u * x - v * y, v * x + u * y, 12.5]
            require(
                any(
                    math.dist(f["centroid_mm"], target) < EPS
                    and abs(f["area_mm2"] - 9 * length) < EPS
                    for f in faces
                ),
                "vane spacing",
            )
    return {
        "tracks_mm": tracks,
        "open_channels": channels(
            critic._artifact(root, f"{next(iter(parts))}/model.step"), vanes
        ),
        "vanes": vanes,
        "faces": facts["faces"],
        "mounting_holes": 5,
        "volume_mm3": facts["volume_mm3"],
    }


def master(root, span, chord, twist):
    _, parts = records(root)
    (record,) = parts.values()
    graph = record["brep"]
    require(
        graph["surface_counts"] == {"BSpline surface": 21, "Plane": 2},
        "expected three complete spans",
    )
    trims = [
        np.asarray(e["cubic_controls_mm"])
        for e in graph["edges"]
        if e.get("cubic_controls_mm")
    ]
    ts = np.linspace(0, 1, 257)
    basis = np.stack(
        [(1 - ts) ** 3, 3 * ts * (1 - ts) ** 2, 3 * ts**2 * (1 - ts), ts**3], axis=1
    )
    errors = []
    for fraction in (0, 1 / 3, 2 / 3, 1):
        z = fraction * span
        section = [p for p in trims if np.max(abs(p[:, 2] - z)) < EPS]
        # A flat trailing edge may be exported as a linear B-spline.
        section = [p for p in section if np.linalg.norm(p[0] - p[-1]) > 3]
        require(len(section) == 6, "missing curved section")
        points = np.vstack([basis @ p[:, :2] for p in section]) - [
            110 * fraction,
            42 * fraction,
        ]
        a = math.radians(twist * fraction)
        c = 406.4 + fraction * (chord - 406.4)
        x, y = (
            points @ np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
        ).T
        require(
            abs(x.min()) < EPS and abs(x.max() - c) < EPS and y.min() < 0 < y.max(),
            "incorrect wing datums",
        )
        u = np.clip(x / c, 0, 1)
        height = (
            5
            * c
            * (0.12 - 0.005 * fraction)
            * (
                0.2969 * np.sqrt(u)
                - 0.126 * u
                - 0.3516 * u**2
                + 0.2843 * u**3
                - 0.1015 * u**4
            )
        )
        error = float(abs(abs(y) - height).max())
        require(error < 0.005, "incorrect master profile")
        errors.append(error)
    return {
        "stations": 4,
        "samples": 4 * 6 * len(ts),
        "max_sample_error_mm": max(errors),
        "panels": 21,
        "volume_mm3": record["measured_step"]["volume_mm3"],
    }
