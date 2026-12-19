"""Compare hole suppression on a single conforming mesh of the filled body."""

import argparse
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import gmsh
import numpy as np

from designs import DESIGNS, construct, plan
from elasticity import solve
from generate import grid

from .inspect import shape_facts
from .isolation import ENV, ROOT, kernel
from .local import closest_to_axis
from .mechanics import check_solution
from .mesh import CENTROID_LIMIT, VOLUME_LIMIT, audit_arrays, tetra_boundary
from .refinement import classify
from .run import write
from .strict import key, loads

LEVELS = (3.0, 2.5, 2.0)
ACTIONS = ("keep", "suppress")
FEATURE_LIMIT = 0.01  # development screen relative to the edited feature, not the part
LOCAL_FACTOR = 0.18


def digest(*arrays):
    h = sha256()
    for a in arrays:
        h.update(str((a.dtype.str, a.shape)).encode())
        h.update(a.tobytes())
    return h.hexdigest()


def partition(d, size, *, focused=False):
    """Start with the filled body. Track the partition by OCC ancestry, not tags or centroids."""
    exact = {}
    for action in ACTIONS:
        gmsh.clear()
        gmsh.model.add(d.family)
        construct(d, action)
        exact[action] = shape_facts()
    model = gmsh.model
    occ = model.occ
    plug = (3, occ.addCylinder(d.hole_x, d.radius + d.gap, 0, 0, 0, d.depth, d.radius))
    pieces, ancestry = occ.fragment(model.getEntities(3), [plug])
    occ.synchronize()
    if (
        len(pieces) != 2
        or len(ancestry) != 2
        or set(ancestry[0]) != set(pieces)
        or len(ancestry[1]) != 1
        or not set(ancestry[1]) < set(pieces)
    ):
        raise ValueError("ambiguous relief fragment")
    insert = ancestry[1][0]
    (body,) = set(pieces) - {insert}
    if not (
        math.isclose(
            occ.getMass(*insert), math.pi * d.radius**2 * d.depth, rel_tol=1e-8
        )
        and math.isclose(occ.getMass(*body), exact["keep"]["volume_mm3"], rel_tol=1e-8)
    ):
        raise ValueError("wrong relief volume")
    setup = plan(d, "keep", size)["setup"]
    if focused:
        setup["minimum_size"] = d.radius * LOCAL_FACTOR

        def sizing(dim, tag, x, y, z, lc):
            radial = math.hypot(x - d.hole_x, y - d.radius - d.gap)
            return min(size, setup["minimum_size"] + 0.7 * abs(radial - d.radius))

        extend = gmsh.option.getNumber("Mesh.MeshSizeExtendFromBoundary")
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        model.mesh.setSizeCallback(sizing)
    try:
        _, tags, points, all_cells, surfaces = grid(setup, include_tags=True)
    finally:
        if focused:
            model.mesh.removeSizeCallback()
            gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", extend)
    order = np.argsort(tags)

    def region(tag):
        ids, nodes = model.mesh.getElementsByType(4, tag)
        indices = order[np.searchsorted(tags[order], nodes)]
        if not len(indices) or not np.array_equal(tags[indices], nodes):
            raise ValueError("invalid region references")
        return indices.reshape(-1, 4), float(
            model.mesh.getElementQualities(ids, "minSICN").min()
        )

    stock, body_min = region(body[1])
    extra, plug_min = region(insert[1])
    together = np.vstack((stock, extra))
    if len(together) != len(all_cells) or set(map(tuple, together)) != set(
        map(tuple, all_cells)
    ):
        raise ValueError("incomplete partition")
    # Exclude the internal interface from loads: only the two end planes
    # are prescribed, and the very same global triangles must exist in both.
    ends = surfaces[
        np.any(
            [
                np.all(np.isclose(points[surfaces, 0], x, rtol=0, atol=1e-8), axis=1)
                for x in (0, d.length)
            ],
            axis=0,
        )
    ]
    if not np.isin(ends, stock).all() or np.isin(ends, extra).any():
        raise ValueError("relief changes load or support")
    return (
        exact,
        points,
        stock,
        extra,
        ends,
        {"keep": body_min, "suppress": min(body_min, plug_min)},
    )


def measure(d, size, *, focused=False):
    exact, points, stock, extra, ends, quality = partition(d, size, focused=focused)
    center = np.array([d.hole_x, d.radius + d.gap, 0])
    radius, _, _ = closest_to_axis(points[stock], 2, center)
    # The relief extends through the entire local thickness. No stock in
    # these six designs crosses above or below either circular end.
    outer = float(
        np.linalg.norm((points[np.unique(extra)] - center)[:, :2], axis=1).max()
    )
    result = {
        "family": d.family,
        "size_mm": size,
        "focused": focused,
        "minimum_radius_mm": radius,
        "maximum_plug_radius_mm": outer,
        "shared_cells": len(stock),
        "added_cells": len(extra),
        "stock_sha256": digest(points, stock),
        "ends_sha256": digest(points[ends]),
        "actions": {},
    }
    for action, domain in zip(ACTIONS, (stock, np.vstack((stock, extra))), strict=True):
        # Compact away plug-only nodes without changing coordinates or connectivity.
        indices, reverse = np.unique(domain, return_inverse=True)
        xyz = points[indices]
        cells = reverse.reshape(-1, 4)
        faces = np.searchsorted(indices, ends)
        if not np.array_equal(xyz[faces], points[ends]):
            raise ValueError("changed end facets")
        skin, _ = tetra_boundary(xyz, cells, faces)
        audit = audit_arrays(xyz, cells, skin, exact[action])
        entry = {
            "audit": audit,
            "mesh_sha256": digest(xyz, cells),
            "elements": len(cells),
            "cad_mm3": exact[action]["volume_mm3"],
            "min_sicn": quality[action],
        }
        for degree in (1, 2):
            setup = {**plan(d, action, size)["setup"], "displacement_degree": degree}
            entry[f"p{degree}"] = solve(
                xyz, cells, faces, d.length, d.width * d.depth, setup
            )
        result["actions"][action] = entry
    return result


def validate_pair(result):
    keep, full = (result["actions"][k] for k in ACTIONS)
    d = next(d for d in DESIGNS if d.family == result["family"])
    if (
        type(result["focused"]) is not bool
        or type(result["added_cells"]) is not int
        or not 0
        < result["minimum_radius_mm"]
        <= result["maximum_plug_radius_mm"] + 1e-8
        or not math.isclose(
            full["cad_mm3"] - keep["cad_mm3"],
            math.pi * d.radius**2 * d.depth,
            rel_tol=1e-8,
        )
    ):
        raise ValueError("inconsistent feature evidence")
    if (
        keep["elements"] != result["shared_cells"]
        or full["elements"] != keep["elements"] + result["added_cells"]
        or not result["added_cells"] > 0
        or full["audit"]["signed_volume_mm3"] <= keep["audit"]["signed_volume_mm3"]
    ):
        raise ValueError("inconsistent shared mesh counts or mass")
    for entry in (keep, full):
        audit = entry["audit"]
        vol = abs(audit["signed_volume_mm3"] / entry["cad_mm3"] - 1)
        center = audit["centroid_error_diagonals"]
        expected = (
            "pass" if vol <= VOLUME_LIMIT and center <= CENTROID_LIMIT else "review"
        )
        if (
            not math.isclose(vol, audit["relative_volume_error"], abs_tol=1e-12)
            or not math.isfinite(center)
            or center < 0
            or audit["status"] != expected
            or audit["volume_limit"] != VOLUME_LIMIT
            or audit["centroid_limit"] != CENTROID_LIMIT
        ):
            raise ValueError("inconsistent global audit")
        for order in ("p1", "p2"):
            check_solution(
                {
                    "physics": entry[order],
                    "geometry": {"volume_mm3": entry["cad_mm3"]},
                    "mesh": {
                        "volume_mm3": entry["audit"]["signed_volume_mm3"],
                        "elements": entry["elements"],
                        "min_sicn": entry["min_sicn"],
                    },
                    "error": None,
                },
                require_moment=True,
            )
        # A conforming enrichment contains the complete P1 space. For fixed
        # force, restricting the displacement space cannot raise compliance.
        if entry["p1"]["compliance_nmm"] > entry["p2"]["compliance_nmm"] * (1 + 1e-8):
            raise ValueError("compliance decreased under nested enrichment")
    for order in ("p1", "p2"):
        if full[order]["compliance_nmm"] > keep[order]["compliance_nmm"] * (1 + 1e-8):
            raise ValueError("compliance increased after adding unloaded material")
    volume = full["audit"]["signed_volume_mm3"] - keep["audit"]["signed_volume_mm3"]
    return {
        "volume_error": abs(volume / (math.pi * d.radius**2 * d.depth) - 1),
        "radius_error": max(
            abs(result[field] / d.radius - 1)
            for field in ("minimum_radius_mm", "maximum_plug_radius_mm")
        ),
    }


def assess(rows):
    expected = [(d.family, h) for d in DESIGNS for h in LEVELS]
    if [(r["family"], r["size_mm"]) for r in rows] != expected:
        raise ValueError("missing, reordered or duplicate shared pairs")
    if len({r["focused"] for r in rows}) != 1:
        raise ValueError("mixed sizing interventions")
    reports = {}
    for d in DESIGNS:
        pairs = [r for r in rows if r["family"] == d.family]
        if any("error" in r for r in pairs):
            reports[d.family] = {"status": "not_measured"}
            continue
        feature = [validate_pair(r) for r in pairs]
        accurate = all(max(f.values()) <= FEATURE_LIMIT for f in feature)
        comparison = {}
        for order in ("p1", "p2"):
            keep, full = (
                [r["actions"][a][order]["compliance_nmm"] for r in pairs]
                for a in ACTIONS
            )
            comparison[order] = classify(keep, full)
        gap = max(
            abs(a - b)
            for a, b in zip(
                comparison["p1"]["delta"], comparison["p2"]["delta"], strict=True
            )
        )
        clean = all(
            v["audit"]["status"] == "pass" for r in pairs for v in r["actions"].values()
        )
        stable = (
            clean
            and accurate
            and all(c["status"] == "stable_screen" for c in comparison.values())
            and abs(comparison["p2"]["delta"][-1]) > gap
        )
        reports[d.family] = {
            **comparison,
            "max_order_gap": gap,
            "all_global_pass": clean,
            "feature": feature,
            "all_feature_pass": accurate,
            "status": "stable_screen" if stable else "ambiguous",
        }
    return reports


def run(root, workers, *, focused=False):
    root.mkdir(parents=True, exist_ok=False)
    jobs = [(d.family, h) for d in DESIGNS for h in LEVELS]
    manifest = {
        "cases": [plan(d, a, h) for d in DESIGNS for h in LEVELS for a in ACTIONS],
        "degrees": [1, 2],
        "geometry_order": 1,
        "focused": focused,
        "local_factor": LOCAL_FACTOR if focused else None,
        "feature_limit": FEATURE_LIMIT,
        "method": "fragment-unloaded-relief-v1",
        "source": {
            p.name: key(p.read_text())
            for p in [
                *(ROOT / "forge").glob("*.py"),
                ROOT / "elasticity.py",
                ROOT / "generate.py",
                ROOT / "designs.py",
            ]
        },
    }
    write(root / "plan.json", manifest)

    def trial(job):
        family, h = job
        work = root / f"{family}-{h}"
        work.mkdir()
        try:
            with (work / "worker.log").open("w") as log:
                subprocess.run(
                    kernel(
                        work,
                        "shared",
                        "--worker",
                        family,
                        str(h),
                        *(["--focused"] if focused else []),
                    ),
                    env=ENV,
                    check=True,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=150,
                )
            return loads((work / "result.json").read_bytes())
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return {
                "family": family,
                "size_mm": h,
                "focused": focused,
                "error": type(exc).__name__,
            }

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(trial, jobs))
    write(root / "pairs.json", rows)
    report = {
        "levels_mm": LEVELS,
        "comparisons": assess(rows),
        "plan": key(manifest),
        "pairs": key(rows),
    }
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--worker", nargs=2)
    parser.add_argument(
        "--focused", action="store_true", help="reduce target size around relief"
    )
    parser.add_argument("--workers", type=int, choices=(1, 2, 3, 4), default=2)
    args = parser.parse_args()
    if args.worker:
        family, h = args.worker
        d = next(d for d in DESIGNS if d.family == family)
        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            row = measure(d, float(h), focused=args.focused)
            validate_pair(row)
            write(Path("/work/result.json"), row)
        finally:
            gmsh.finalize()
    elif args.output:
        result = run(args.output, args.workers, focused=args.focused)
        for family, item in result["comparisons"].items():
            print(family, item["status"])
        raise SystemExit(
            int(
                any(
                    c["status"] == "not_measured"
                    for c in result["comparisons"].values()
                )
            )
        )
    else:
        parser.error("expected output directory")
