"""V14 original feature transfers. Fixed fixtures; no physical response labels."""

import argparse
import math
from pathlib import Path

import gmsh
import numpy as np

from .archive import archive
from .cases import variants
from .invariants import contract, qualify
from .recovery import verify_cases
from .replication import ARMS, run_cases
from .run import campaign, write
from .strict import key

LEVELS = (3.0, 2.0)
KINDS = ("prism", "sphere", "torus", "frustum")
SHIFTS = [0, -4, 4]
ANGLES = [0, -28, 42]


def step(name, op, *shape):
    return {"id": name, "op": op, "shape": list(shape)}


def recipes():
    # Coordinates are centered in X. The small, optional clocked clearance is
    # cut from the underside, clear of every moving feature and fixed land.
    yield (
        "broach",
        "Polygonal relief on a hexagonal tooling plate; keep both side lands and the central witness hole.",
        [
            step("plate", "add", "prism", 0, 0, 0, 28, 10, 6, 0),
            step("locator", "cut", "z", 0, -14, 0, 10, 3.8),
            step("feature", "cut", "prism", "$x", 7, 4, 5, 6, 5, 13),
        ],
        [0, -3, 0, 9, 3, 2],
        14,
    )
    yield (
        "dog",
        "Hex drive lug on a stepped bed; keep the side approach spaces clear and retain the raised stop.",
        [
            step("bed", "add", "box", -24, -12, 0, 48, 24, 7),
            step("stop", "add", "box", -24, -12, 7, 48, 3, 6),
            step("step", "cut", "box", -12, 9, 4, 24, 3, 3),
            step("feature", "add", "prism", "$x", 2, 7, 5, 5, 6, 7),
        ],
        [0, -2, 0, 8, 3, 2],
        15,
    )
    yield (
        "detent",
        "Spherical detent recess in the side of a slide. Preserve the two guide lands and top rail.",
        [
            step("slide", "add", "box", -23, -9, 0, 46, 18, 14),
            step("rail", "add", "box", -20, 4, 14, 40, 4, 3),
            step("keyway", "cut", "box", -18, 5, 7, 36, 4, 3),
            step("feature", "cut", "sphere", "$x", -11, 7, 5),
        ],
        [0, 1, 0, 10, 3, 2],
        14,
    )
    yield (
        "bumper",
        "Rounded contact on the side of a carriage. Preserve side clearances and rear end stops.",
        [
            step("carriage", "add", "box", -22, -10, 0, 44, 20, 12),
            step("left", "add", "box", -22, 10, 0, 4, 4, 12),
            step("right", "add", "box", 18, 10, 0, 4, 4, 12),
            step("hook", "cut", "box", -8, -10, 5, 16, 3, 7),
            step("feature", "add", "sphere", "$x", 8, 6, 5),
        ],
        [0, 0, 0, 9, 4, 2],
        13,
    )
    yield (
        "race",
        "Semicircular race on a circular flange. Preserve index holes and opposed radial lands.",
        [
            step("flange", "add", "z", 0, 0, 0, 8, 24),
            step("pin_a", "cut", "z", 0, -17, 0, 8, 3.2),
            step("pin_b", "cut", "z", 0, 17, 0, 8, 3.2),
            step("feature", "cut", "torus", "$x", 0, 8, 6, 2),
        ],
        [0, 0, 0, 8, 4, 2],
        14,
    )
    yield (
        "bead",
        "Raised annular bead between two transverse fences. Keep clamp approaches open at the sides.",
        [
            step("plate", "add", "box", -25, -14, 0, 50, 28, 5),
            step("rear", "add", "box", -19, 11, 5, 38, 3, 4),
            step("front", "add", "box", -19, -14, 5, 38, 3, 4),
            step("feature", "add", "torus", "$x", 0, 5, 5, 1.8),
        ],
        [0, 0, 0, 9, 3, 2],
        15,
    )
    yield (
        "funnel",
        "Blind tapered inlet in octagonal stock with opposed lands and a flat-bottom depth stop.",
        [
            step("stock", "add", "prism", 0, 0, 0, 23, 12, 8, 0),
            step("trough", "cut", "box", -8, -17, 8, 16, 4, 4),
            step("feature", "cut", "frustum", "$x", 1, 5, 0, 0, 7, 2, 5),
        ],
        [0, 0, 0, 10, 3, 2],
        13,
    )
    yield (
        "stud",
        "Tapered locating stud on a channel shoe. Keep tool clearances at the sides and both raised rails.",
        [
            step("web", "add", "box", -21, -11, 0, 42, 22, 6),
            step("cap_a", "add", "box", -21, 8, 6, 42, 3, 7),
            step("cap_b", "add", "box", -21, -11, 6, 42, 3, 7),
            step("feature", "add", "frustum", "$x", 0, 6, 0, 0, 6, 5, 2.5),
        ],
        [0, 0, 0, 8, 3, 2],
        13,
    )


def sources():
    for family, brief, steps, slot, offset in recipes():
        edits = [
            {
                "id": "suppress",
                "kind": "control",
                "step": "relief",
                "replace": None,
                "target": None,
            }
        ]
        for i, x in enumerate((-offset, offset)):
            shape = steps[-1]["shape"].copy()
            shape[1] = x
            edits.append(
                {
                    "id": f"blocked_{i}",
                    "kind": "mutant",
                    "step": "feature",
                    "replace": shape,
                    "target": f"region:regions_{i}",
                }
            )
        yield {
            "family": family,
            "brief": brief,
            "parameters": {"x": SHIFTS, "angle": ANGLES},
            "program": [*steps, step("relief", "cut", "rotbox", *slot, "$angle")],
            "edits": edits,
            "source": "Original AI-authored Forge V14 feature transfer",
        }


def population():
    for source in sources():
        doc = {**source, "spec": contract(source)}
        yield doc, list(variants(doc))


def edges(doc, cases):
    grid = {
        (c["values"]["x"], c["values"]["angle"]): c
        for c in cases
        if c["kind"] in ("nominal", "probe")
    }
    kind = doc["program"][-2]["shape"][0]
    for (x, angle), parent in grid.items():
        if x and angle:
            continue
        options = [("keep", parent)]
        if not x:
            options.extend(("translate", grid[v, angle]) for v in SHIFTS[1:])
        if not angle:
            options.extend(("rotate", grid[x, v]) for v in ANGLES[1:])
        if not x and not angle:
            options.extend(
                ("suppress" if c["kind"] == "control" else "translate", c)
                for c in cases
                if c["kind"] in ("control", "mutant")
            )
        for action, child in sorted(options, key=lambda a: key(a[1]["steps"])):
            yield kind, action, parent, child


def component(shape, op):
    """Exact integrals for *these* disjoint configurations, not general CSG."""
    kind, x, y, z, *dims = shape
    center = np.array([x, y, z], float)
    if kind in ("box", "rotbox"):
        v = math.prod(dims[:3])
        center += np.array(dims[:3]) / 2 if kind == "box" else [0, 0, dims[2] / 2]
    elif kind == "z":
        height, r = dims
        v = math.pi * r * r * height
        center[2] += height / 2
    elif kind == "prism":
        r, height, n, _ = dims
        v = n * r * r * math.sin(math.tau / n) * height / 2
        center[2] += height / 2
    elif kind == "sphere":
        # Side plane is 2 mm from the center. Both exposed caps face +Y.
        r = dims[0]
        h = r - 2
        v = math.pi * h * h * (r - h / 3)
        center[1] += math.pi * (r * r - 4) ** 2 / (4 * v)
    elif kind == "torus":
        major, minor = dims
        v = math.pi**2 * major * minor**2
        center[2] += (1 if op == "add" else -1) * 4 * minor / (3 * math.pi)
    elif kind == "frustum":
        _, _, h, a, b = dims
        q = a * a + a * b + b * b
        v = math.pi * h * q / 3
        center[2] += h * (a * a + 2 * a * b + 3 * b * b) / (4 * q)
    else:
        raise ValueError("unsupported mass oracle")
    return v if op == "add" else -v, center


def oracle(case):
    parts = [component(s["shape"], s["op"]) for s in case["steps"]]
    volume = math.fsum(v for v, _ in parts)
    return volume, (sum(v * p for v, p in parts) / volume).tolist()


def verify_geometry(case, geometry):
    v, center = oracle(case)
    # Off-diagonal inertia about the centroid, with the parallel-axis terms
    # for every component. Only the clocked rectangular cut has intrinsic Ixy.
    xy = v * center[0] * center[1]
    for s in case["steps"]:
        shape = s["shape"]
        mass, p = component(shape, s["op"])
        xy -= mass * p[0] * p[1]
        if shape[0] == "rotbox":
            xy -= (
                mass
                * (shape[4] ** 2 - shape[5] ** 2)
                * math.sin(2 * math.radians(shape[-1]))
                / 24
            )
    errors = {
        "volume_relative": abs(geometry["volume_mm3"] / v - 1),
        "centroid_mm": math.dist(center, geometry["center"]),
        "xy_inertia_mm5": abs(xy - geometry["inertia"][1]),
    }
    if not all(errors[k] <= limit for k, limit in LIMITS.items()):
        raise ValueError(f"analytical disagreement {case['id']}: {errors}")
    return errors


LIMITS = {"volume_relative": 1e-8, "centroid_mm": 1e-6, "xy_inertia_mm5": 0.05}
VOLUME_LIMIT = 0.01


def plan():
    pop = list(population())
    cells = [(d["program"][-2]["shape"][0], d["program"][-2]["op"]) for d, _ in pop]
    if sorted(cells) != sorted((k, op) for k in KINDS for op in ("cut", "add")):
        raise ValueError("missing or repeated feature stratum")
    return {
        "version": 14,
        "development_only": True,
        "paid_enabled": False,
        "gmsh": gmsh.__version__,
        "selection": "exhaustive fixed-task CAD and mesh; no structural labels",
        "geometry_limits": LIMITS,
        "feature_volume_relative_limit": VOLUME_LIMIT,
        "levels_mm": list(LEVELS),
        "conditions": list(ARMS.items()),
        "documents": [d for d, _ in pop],
        "cases_sha256": key([c for _, cases in pop for c in cases]),
        "edges": [
            [kind, action, p["child"], c["child"]]
            for d, cs in pop
            for kind, action, p, c in edges(d, cs)
        ],
    }


def generate(root, workers):
    frozen = plan()
    root.mkdir(parents=True, exist_ok=False)
    write(root / "coverage.json", frozen)
    docs = frozen["documents"]
    for doc in docs:
        qualify(doc)
    cases = [c for _, cs in population() for c in cs]
    print(run_cases(root / "placements", workers, cases, LEVELS)["panel"], flush=True)
    verify_cases(root / "placements", cases, LEVELS)
    for h in LEVELS:
        path = root / str(h)
        result = campaign(docs, path, workers, 60, h, True)
        print(h, result["outcomes"], archive(path, root / f"{h}.zip"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    args = parser.parse_args()
    generate(args.output, args.workers)
