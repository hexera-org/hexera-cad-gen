"""V20: one flanged bearing carrier, rebuilding a dependency chain in stages."""

from .cases import variants
from .strict import key

MOUNTS = [(x, y) for x in (-34, 34) for y in (-28, 28)]


def circle(pitch):
    return [(pitch, 0), (0, pitch), (-pitch, 0), (0, -pitch)]


def dimensions(od):
    if type(od) is not int or not 28 <= od <= 34:
        raise ValueError("outside carrier design range")
    radius = od / 2
    seat = radius + 0.05
    pitch = round(seat + 4.95, 6)
    return {"bearing": radius, "seat": seat, "pitch": pitch, "boss": pitch + 5}


def component(role, ops, bounds, handles, gauge):
    steps = [{"id": name, "op": op, "shape": shape} for name, op, shape in ops]
    doc = {
        "family": role,
        "source": "data-gen-flange-v1",
        "brief": "Flanged carrier in assembled coordinates.",
        "parameters": {},
        "edits": [],
        "program": steps,
        "spec": {
            "bounds": bounds,
            "topology": {"handles": handles, "cavities": 0},
            "regions": [{"id": "land", "expect": "material", "shape": gauge}],
        },
    }
    (case,) = variants(doc)
    return case


def housing(seat, pitch, boss):
    ops = [
        ("flange", "add", ["box", -44, -38, 0, 88, 76, 8]),
        ("boss", "add", ["z", 0, 0, 8, 18, boss]),
    ]
    for i, x in enumerate((-38, boss - 2)):
        ops.append((f"rib_{i}", "add", ["box", x, -3, 8, 40 - boss, 6, 9]))
    for i, (x, y) in enumerate(MOUNTS):
        ops.extend(
            [
                (f"mount_{i}", "cut", ["z", x, y, -1, 10, 3]),
                (f"recess_{i}", "cut", ["z", x, y, 4, 5, 5]),
            ]
        )
    ops.extend(
        [
            ("through", "cut", ["z", 0, 0, -1, 28, 10]),
            ("seat", "cut", ["z", 0, 0, 14, 13, seat]),
            ("feed", "cut", ["y", 8, 0, 20, boss + 2, 1.5]),
        ]
    )
    for i, (x, y) in enumerate(circle(pitch)):
        ops.append((f"pilot_{i}", "cut", ["z", x, y, 16, 11, 1.6]))
    return component(
        "housing", ops, [-44, -38, 0, 44, 38, 26], 6, ["box", -42, -5, 1, 4, 10, 5]
    )


def cover(pitch, boss):
    ops = [
        ("plate", "add", ["z", 0, 0, 26, 6, boss]),
        ("opening", "cut", ["z", 0, 0, 25, 8, 10]),
    ]
    for i, (x, y) in enumerate(circle(pitch)):
        ops.extend(
            [
                (f"clearance_{i}", "cut", ["z", x, y, 25, 8, 2.1]),
                (f"head_{i}", "cut", ["z", x, y, 29, 4, 3.5]),
            ]
        )
    return component(
        "cover",
        ops,
        [-boss, -boss, 26, boss, boss, 32],
        5,
        ["box", 11, -1, 27, 2, 2, 4],
    )


def assembly(od, stage=3):
    """Stage 0 replaces only the ring; 1 recuts the seat; 2 rebuilds the carrier."""
    if type(stage) is not int or stage not in range(4):
        raise ValueError("invalid regeneration stage")
    ring, seat, body, lid = [dimensions(od if stage >= i else 28) for i in range(4)]
    r = ring["bearing"]
    return {
        "housing": housing(seat["seat"], body["pitch"], body["boss"]),
        "cover": cover(lid["pitch"], lid["boss"]),
        "bearing": component(
            "bearing",
            [("envelope", "add", ["ring_z", 0, 0, 14, 12, 8, r])],
            [-r, -r, 14, r, r, 26],
            1,
            ["box", 9, -1, 15, 3, 2, 10],
        ),
        "shaft": component(
            "shaft",
            [("journal", "add", ["z", 0, 0, -6, 44, 7.95])],
            [-7.95, -7.95, -6, 7.95, 7.95, 38],
            0,
            ["box", -1, -1, 0, 2, 2, 30],
        ),
    }


def changes(parts, previous, current):
    delta = {}
    for role, ref in current.items():
        before = parts[previous[role]]["steps"]
        after = parts[ref]["steps"]
        changed = []
        for old, new in zip(before, after, strict=True):
            if (old["id"], old["op"]) != (new["id"], new["op"]):
                raise ValueError("broken feature correspondence")
            if old["shape"] != new["shape"]:
                changed.append(new["id"])
        if changed:
            delta[role] = changed
    return delta


def plan():
    parts, states = {}, []
    for od, stage in [(28, 3), (34, 0), (34, 1), (34, 2), (34, 3)]:
        refs = {}
        for role, case in assembly(od, stage).items():
            ref = role + "_" + key(case)[:12]
            if parts.setdefault(ref, case) != case:
                raise ValueError("ambiguous part id")
            refs[role] = ref
        delta = changes(parts, states[-1]["parts"], refs) if states else {}
        states.append(
            {"od_mm": od, "stage": stage, "parts": refs, "changed_features": delta}
        )
    return {
        "lineage": "flange_v1",
        "split": "development",
        "frame": "assembled_z_mm",
        "parts": parts,
        "states": states,
        "requirements": {
            "min_web_mm": 2.5,
            "seat_gap_mm": 0.05,
            "journal_gap_mm": 0.05,
            "mount_xy_mm": [[-34, -28], [-34, 28], [34, -28], [34, 28]],
        },
    }
