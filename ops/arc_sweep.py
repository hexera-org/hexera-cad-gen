"""Check tilted stadium extrusions and annular sectors against closed forms."""

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad.session import measure
from ops.sketch_sweep import cases


def check(case):
    index, part, _, center, pitch, width, depth = case
    shape = part["shape"]
    n = np.array(shape[5:8])
    hint = np.array(shape[8:11])
    u = hint - n * (n @ hint)
    u /= np.linalg.norm(u)
    r = width / 2
    # Minkowski sum of a segment and an in-plane disk, swept along n.
    half = (
        abs(u) * pitch / 2 + np.sqrt(np.maximum(0, 1 - n * n)) * r + abs(n) * depth / 2
    )
    bounds = np.r_[center - half, center + half].tolist()
    part["shape"] = [
        "arcprofile3d",
        *shape[1:11],
        4,
        -4,
        -4,
        0,
        4,
        -4,
        1,
        4,
        4,
        0,
        -4,
        4,
        1,
    ]
    part["constraints"] = [
        ["mirror_u", 0, 1, 0],
        ["du", 0, 1, "$pitch"],
        ["v", 0, "=-r"],
        ["smooth", 0, 1, 2],
        ["radius", 1, 2, "$r"],
        ["smooth", 1, 2, 3],
        ["smooth", 2, 3, 0],
    ]
    with TemporaryDirectory() as tmp:
        row = measure(
            [part],
            bounds,
            {"pitch": pitch, "r": r},
            [],
            Path(tmp),
            faces={"kind": "Cylinder"},
        )
    facts = row.get("facts") or {}
    faces = row.get("face_page", {}).get("by_surface", {}).get("Cylinder", [])
    section = width * pitch + math.pi * r * r
    perimeter = 2 * pitch + math.tau * r
    if (
        row["status"] != "pass"
        or not math.isclose(facts["volume_mm3"], section * depth, rel_tol=1e-7)
        or not math.isclose(
            facts["area_mm2"], 2 * section + depth * perimeter, rel_tol=1e-7
        )
        or math.dist(facts["center_mm"], center) > 1e-6
        or math.dist(facts["bounds"], bounds) > 1e-6
        or len(faces) != 2
        or any(
            abs(face["diameter_mm"] - width) > 1e-6 or face["inward"] for face in faces
        )
        or facts["faces"] != 6
        or facts["boundary_euler"] != 2
    ):
        return {
            "case": index,
            "status": row["status"],
            "checks": row["checks"],
            "facts": facts,
            "bounds": bounds,
        }
    return None


def sector(case):
    index, _, _, center, w, h, depth = case
    inner, outer = w, w + h
    angle = math.radians(6 + ((index * 37) % 175))
    c, s, b = math.cos(angle), math.sin(angle), math.tan(angle / 4)
    shape = [
        "arcprofile",
        *center.tolist(),
        depth,
        4,
        inner,
        0,
        0,
        outer,
        0,
        b,
        outer * c,
        outer * s,
        0,
        inner * c,
        inner * s,
        -b,
    ]
    part = {"id": "sector", "op": "add", "shape": shape}
    low = center + [min(c * outer, c * inner), 0, 0]
    high = center + [outer, outer * (s if angle < math.pi / 2 else 1), depth]
    bounds = np.r_[low, high].tolist()
    area = (outer**2 - inner**2) * angle / 2
    perimeter = (inner + outer) * angle + 2 * h
    factor = (outer**3 - inner**3) / (3 * area)
    centroid = center + [factor * s, factor * (1 - c), depth / 2]
    with TemporaryDirectory() as tmp:
        row = measure([part], bounds, {}, [], Path(tmp), arcs={})
    facts = row.get("facts") or {}
    circles = row.get("arc_page", {}).get("arcs", [])
    if (
        row["status"] != "pass"
        or len(circles) != 4
        or not np.allclose(
            sorted(a["radius_mm"] for a in circles),
            [inner, inner, outer, outer],
            atol=1e-6,
            rtol=0,
        )
        or any(abs(a["sweep_deg"] - math.degrees(angle)) > 1e-6 for a in circles)
        or not math.isclose(facts["volume_mm3"], area * depth, rel_tol=1e-7)
        or not math.isclose(
            facts["area_mm2"], 2 * area + depth * perimeter, rel_tol=1e-7
        )
        or math.dist(facts["center_mm"], centroid) > 1e-6
        or math.dist(facts["bounds"], bounds) > 1e-6
    ):
        return {
            "sector": index,
            "status": row["status"],
            "checks": row["checks"],
            "facts": facts,
            "bounds": bounds,
            "arcs": circles,
        }
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=78301)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(check, cases(args.seed)))
        rows.extend(pool.map(sector, cases(args.seed)))
    failures = [r for r in rows if r]
    print(
        json.dumps(
            {"seed": args.seed, "tested": len(rows), "unexpected": failures},
            allow_nan=False,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
