"""Original loaded parts. Grid coordinates are choices, not changes of task."""

import math
from itertools import product

from .cases import variants
from .invariants import contract
from .strict import key

SOURCE = "Original AI-authored Forge V13 fixed-task constructions"
LEVELS = (4.0, 3.0, 2.0)


def add(name, *box):
    return {"id": name, "op": "add", "shape": ["box", *box]}


def cut(name, *shape):
    return {"id": name, "op": "cut", "shape": list(shape)}


def part(name, brief, axes, force, steps, faults):
    axis = min(axes)
    feature = next(s for s in steps if "$" + axis in s["shape"])
    shape = feature["shape"].copy()
    shape[shape.index("$" + axis)] = sum(sorted(axes[axis])[:2]) / 2
    edits = [
        {
            "id": "intermediate",
            "kind": "control",
            "step": feature["id"],
            "replace": shape,
            "target": None,
        }
    ]
    for i, (step, radius_or_extent, gauge) in enumerate(faults):
        shape = next(s["shape"] for s in steps if s["id"] == step).copy()
        shape[next(j for j, x in enumerate(shape) if str(x).startswith("$"))] = (
            radius_or_extent
        )
        edits.append(
            {
                "id": f"challenge_{i}",
                "kind": "mutant",
                "step": step,
                "replace": shape,
                "target": "region:" + gauge,
            }
        )
    return {
        "family": name,
        "brief": brief,
        "parameters": axes,
        "program": steps,
        "source": SOURCE,
        "edits": edits,
    }, {
        "force": force,
        "support": "clamp x=0",
        "load": "uniform traction x=length",
        "young": 70000.0,
        "poisson": 0.33,
        "order": 1,
        "length_mm": steps[0]["shape"][4],
        "width_mm": steps[0]["shape"][5],
        "depth_mm": steps[0]["shape"][6],
    }


def designs():
    yield part(
        "sill",
        "Stiffened sill with a vertical 4 mm cable gauge and a blind recess. Retain both edge ribs, collar, floor and end pads.",
        {"bore": [2.05, 3.45, 2.75], "floor": [3, 1.8, 4.5]},
        [0, 4, -18],
        [
            add("base", 0, 0, 0, 40, 18, 6),
            add("near", 6, 0, 6, 28, 2, 3),
            add("far", 6, 16, 6, 28, 2, 3),
            cut("cable", "z", 14, 9, -1, 8, "$bore"),
            cut("tray", "box", 24, 4, "$floor", 8, 10, 6),
        ],
        [("cable", 1.8, "cable"), ("cable", 4.2, "collar")],
    )
    yield part(
        "yoke",
        "Tall perforated yoke. Maintain transverse 4.8 mm gauge, rectangular access, bearing ring and end pads.",
        {"rise": [8, 12, 5], "ream": [3.8, 2.45, 3.1]},
        [45, -12, 0],
        [
            add("upright", 0, 0, 0, 36, 10, 18),
            cut("seat", "box", 17, -1, 16, 14, 12, 3),
            cut("toe", "box", 5, -1, -1, 10, 12, 2),
            cut("access", "box", 7, -1, 3, 7, 12, "$rise"),
            cut("bearing", "y", 24, -1, 9, 12, "$ream"),
        ],
        [("bearing", 4.7, "ring"), ("access", 3.5, "access")],
    )
    yield part(
        "indexer",
        "Index tie with offset 4.5 and 3.6 mm gauges, individual support rings, diagonal keyway and intact ends.",
        {"first": [3.6, 2.3, 2.95], "second": [1.85, 2.65, 3.25]},
        [95, 0, -5],
        [
            add("strip", 0, 0, 0, 44, 20, 5),
            cut("ledge", "box", 8, 17, 3, 9, 4, 3),
            cut("land", "box", 27, -1, 3, 9, 4, 3),
            cut("key", "rotbox", 21.5, 10, -1, 4, 8, 7, 22),
            cut("pilot", "z", 12, 7, -1, 7, "$first"),
            cut("latch", "z", 31, 12, -1, 7, "$second"),
        ],
        [("pilot", 2.1, "pilot"), ("latch", 3.9, "latch_ring")],
    )
    yield part(
        "ladder",
        "Twin raised rails with two rectangular through clearances, central cross tie and full end pads.",
        {"span": [8, 11, 5], "reach": [7, 10, 4]},
        [0, 15, -12],
        [
            add("deck", 0, 0, 0, 42, 16, 6),
            add("front", 4, 0, 6, 34, 3, 3),
            add("back", 4, 13, 6, 34, 3, 3),
            cut("entry", "box", 7, 3, -1, "$span", 10, 8),
            cut("exit", "box", 24, 3, -1, "$reach", 10, 8),
        ],
        [("entry", 4, "entry"), ("exit", 3, "exit")],
    )
    yield part(
        "comb",
        "Four longitudinal blades on a solid floor. Preserve blade roots and the central air gap. Mechanical loading only.",
        {"north": [4, 2.5, 6], "south": [3, 5, 6]},
        [15, 0, -12],
        [
            add("floor", 0, 0, 0, 34, 18, 4),
            add("outer_a", 5, 1, 4, 24, 2, 6),
            add("outer_b", 5, 15, 4, 24, 2, 6),
            add("inner_a", 5, 6, 4, 24, 2, "$north"),
            add("inner_b", 5, 10, 4, 24, 2, "$south"),
        ],
        [("inner_a", 1, "root_a"), ("inner_b", 1.5, "root_b")],
    )
    yield part(
        "capsule",
        "Enclosed diagonal chamber with opposed service notches. Retain chamber skins, floor, two clearances and solid ends.",
        {"depth": [6, 10, 4], "height": [6, 8, 4]},
        [60, -9, 5],
        [
            add("block", 0, 0, 0, 38, 16, 12),
            cut("chamber", "rotbox", 12, 8, 3, 8, 6, 6, 22),
            cut("groove", "box", 18, -1, 10, 2, 18, 3),
            cut("front", "box", 21, 0, 3, 6, "$depth", 6),
            cut("back", "box", 30, 7, 2, 4, 10, "$height"),
        ],
        [("front", 3, "front"), ("back", 3, "back")],
    )


def dimensions(doc, case):
    return {
        p[1:]: actual["shape"][i]
        for template, actual in zip(doc["program"], case["steps"], strict=True)
        for i, p in enumerate(template["shape"])
        if isinstance(p, str) and p.startswith("$")
    }


def volume(family, a):
    """Closed-form stock +/- disjoint features, independent of the CSG execution."""
    match family:
        case "sill":
            return (
                40 * 18 * 6
                + 2 * 28 * 2 * 3
                - math.pi * a["bore"] ** 2 * 6
                - 80 * (6 - a["floor"])
            )
        case "yoke":
            return (
                36 * 10 * 18
                - 14 * 10 * 2
                - 10 * 10
                - 70 * a["rise"]
                - math.pi * a["ream"] ** 2 * 10
            )
        case "indexer":
            return (
                44 * 20 * 5
                - 2 * 9 * 3 * 2
                - 4 * 8 * 5
                - math.pi * (a["first"] ** 2 + a["second"] ** 2) * 5
            )
        case "ladder":
            return 42 * 16 * 6 + 2 * 34 * 3 * 3 - 60 * (a["span"] + a["reach"])
        case "comb":
            return 34 * 18 * 4 + 48 * (12 + a["north"] + a["south"])
        case "capsule":
            return (
                38 * 16 * 12 - 8 * 6 * 6 - 2 * 16 * 2 - 36 * (a["depth"] + a["height"])
            )
        case _:
            raise ValueError("missing analytical construction")


def population():
    for source, setup in designs():
        spec = contract(source)
        # Map the fixed registry order to short names for fault attribution.
        for region, name in zip(spec["regions"], GAUGES[source["family"]], strict=True):
            region["id"] = name
        doc = {**source, "spec": spec}
        cases = list(variants(doc))
        yield doc, setup, cases


GAUGES = {
    "sill": ["clamp", "load", "cable", "collar", "floor", "tray", "near", "far"],
    "yoke": ["clamp", "load", "shaft", "ring", "access", "cap"],
    "indexer": ["clamp", "load", "pilot", "latch", "pilot_ring", "latch_ring", "key"],
    "ladder": ["clamp", "load", "entry", "exit", "tie", "front", "back"],
    "comb": ["clamp", "load", "floor", "root_a", "root_b", "gap", "outer_a", "outer_b"],
    "capsule": [
        "clamp",
        "load",
        "chamber",
        "roof",
        "floor",
        "front",
        "back",
        "side_a",
        "side_b",
    ],
}


def forks(doc, cases):
    """Diamond graph: root, one-axis edits, then the same joint state by either path."""
    axes = sorted(doc["parameters"])
    grid = {
        tuple(c["values"][k] for k in axes): c
        for c in cases
        if c["kind"] in ("nominal", "probe")
    }
    start = tuple(doc["parameters"][k][0] for k in axes)
    for point, parent in grid.items():
        if all(a != b for a, b in zip(point, start, strict=True)):
            continue
        choices = [
            [v] if v != s else doc["parameters"][k]
            for k, v, s in zip(axes, point, start, strict=True)
        ]
        options = [
            grid[p]
            for p in product(*choices)
            if sum(a != b for a, b in zip(p, point, strict=True)) <= 1
        ]
        if point == start:
            options.extend(c for c in cases if c["kind"] in ("control", "mutant"))
        yield parent, sorted(options, key=lambda c: key(c["steps"]))
