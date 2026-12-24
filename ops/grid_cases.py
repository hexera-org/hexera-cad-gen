"""Synthetic two-axis CAD challenges. No filesystem or network inputs."""

from copy import deepcopy

from data_gen.strict import key


def _step(name, shape, *, add=False, repeat=None):
    step = {"id": name, "op": "add" if add else "cut", "shape": shape}
    if repeat is not None:
        step["repeat"] = repeat
    return step


def families():
    # Each mutation is a list of (feature index, shape slot, replacement).
    # A missing feature is removed, not replaced by an ineffective operation.
    yield (
        "flange",
        "Flange with a central R7 through bore. Exactly four through bolt holes of radius r on a circle of radius pitch about the origin at 0,90,180,270 degrees.",
        {"pitch": [20, 24], "r": [3, 4]},
        [-32, -32, 0, 32, 32, 10],
        [
            _step("disc", ["z", 0, 0, 0, 10, 32], add=True),
            _step("shaft", ["z", 0, 0, -1, 12, 7]),
            _step(
                "pattern",
                ["z", "=pitch*cos(90*idx)", "=pitch*sin(90*idx)", -1, 12, "$r"],
                repeat=4,
            ),
        ],
        [(2, 4, 8)],
        [(2, 2, "=20*sin(90*idx)")],
        [["box", -29, -29, -1, 58, 58, 12]],
    )
    yield (
        "slide",
        "Slide plate. A single rectangular blind pocket is centered on X=36 and Y=20. Length along X is span, width along Y is 14. Leave exactly floor mm material underneath. Preserve the end holes.",
        {"floor": [4, 7], "span": [32, 44]},
        [0, 0, 0, 72, 40, 14],
        [
            _step("plate", ["box", 0, 0, 0, 72, 40, 14], add=True),
            _step("ends", ["z", "=7+58*idx", 20, -1, 16, 3], repeat=2),
            _step(
                "pocket", ["box", "=36-span/2", 13, "$floor", "$span", 14, "=15-floor"]
            ),
        ],
        [(2, 1, "=39-span/2"), (2, 3, 2)],
        [(2, 1, 20)],
        [["box", 12, 11, -1, 54, 18, 16]],
    )
    yield (
        "fork",
        "Fork with a slot open to +X and +Z. Preserve the slot. One continuous round pin passage parallel to Y crosses BOTH cheeks. Its axis is inset mm from the right end (X=60), at Z=19. Radius is pin.",
        {"inset": [12, 18], "pin": [4, 6]},
        [0, 0, 0, 60, 34, 30],
        [
            _step("blank", ["box", 0, 0, 0, 60, 34, 30], add=True),
            _step("gap", ["box", 16, 8, 8, 45, 18, 24]),
            _step("cross", ["y", "=60-inset", -1, 19, 36, "$pin"]),
        ],
        [(2, 4, 23), (2, 3, 16)],
        [(2, 5, "=inset/3")],
        [["box", 34, -1, 8, 22, 36, 19]],
    )
    yield (
        "rail",
        "Rail with count equal rectangular through slots in one row. Each opening measures width in X and 18 in Y, centered on Y=16. Slot centers are spaced 14 mm apart; the whole pattern is symmetric about X=50. Keep the round end bores.",
        {"count": [4, 5], "width": [5, 8]},
        [0, 0, 0, 100, 32, 7],
        [
            _step("bar", ["box", 0, 0, 0, 100, 32, 7], add=True),
            _step("ends", ["z", "=7+86*idx", 16, -1, 9, 3], repeat=2),
            _step(
                "slots",
                ["box", "=50+14*(idx-(count-1)/2)-width/2", 7, -1, "$width", 18, 9],
                repeat="$count",
            ),
        ],
        [(2, None, None)],
        [(2, 1, "=29+14*idx-width/2")],
        [["box", 15, 5, -1, 75, 22, 9]],
    )
    yield (
        "socket",
        "Stepped socket. Keep the central R5 through bore. At the TOP of the block cut a concentric counterbore with radial wall clearance gap beyond the through bore (counterbore radius = 5 + gap), depth plunge measured downwards from Z=20. Preserve the two mounting holes.",
        {"gap": [4, 7], "plunge": [6, 11]},
        [0, 0, 0, 64, 36, 20],
        [
            _step("block", ["box", 0, 0, 0, 64, 36, 20], add=True),
            _step("ends", ["z", "=8+48*idx", 18, -1, 22, 3], repeat=2),
            _step("center", ["z", 32, 18, -1, 22, 5]),
            _step("seat", ["z", 32, 18, "=20-plunge", "=plunge+1", "=5+gap"]),
        ],
        [(3, 3, -1)],
        [(3, 3, "=18-gap"), (3, 4, 16)],
        [["box", 18, 4, -1, 28, 28, 22]],
    )
    yield (
        "bridge",
        "Bridge plate with two identical raised cylindrical bosses of radius 9. Their centers are on Y=21, symmetric about X=40 with center-to-center separation spacing. Each extends from the base top Z=8 to Z=22 and has a concentric vertical through bore of diameter dia through boss AND base.",
        {"dia": [8, 12], "spacing": [36, 48]},
        [0, 0, 0, 80, 42, 22],
        [
            _step("base", ["box", 0, 0, 0, 80, 42, 8], add=True),
            _step(
                "pads", ["z", "=40+(idx-0.5)*spacing", 21, 7, 15, 9], add=True, repeat=2
            ),
            _step(
                "ports", ["z", "=40+(idx-0.5)*spacing", 21, -1, 24, "=dia/2"], repeat=2
            ),
        ],
        [(1, 1, "=22+idx*spacing"), (2, 1, "=22+idx*spacing"), (2, 3, 4)],
        [
            (1, 1, "=40+(idx-0.5)*(spacing+dia-8)"),
            (2, 1, "=40+(idx-0.5)*(spacing+dia-8)"),
        ],
        [["box", 4, 10, -1, 76, 22, 24]],
    )


def cases():
    rows = []
    for (
        family,
        brief,
        params,
        bounds,
        reference,
        visible,
        latent,
        windows,
    ) in families():
        public = {"brief": brief, "parameters": params, "bounds": bounds}
        for kind, changes in (
            ("control", []),
            ("visible", visible),
            ("latent", latent),
        ):
            draft = deepcopy(reference)
            for step, slot, value in changes:
                if slot is None:
                    del draft[step]
                else:
                    draft[step]["shape"][slot] = value
            rows.append(
                {
                    "family": family,
                    "kind": kind,
                    "public": public,
                    "draft": draft,
                    "reference": reference,
                    "scope": {"windows": windows},
                }
            )
    return sorted(rows, key=lambda row: key(["grid-v1", row["draft"]]))


def gauges(family):
    """Independent functional witnesses in addition to the full solid comparison."""

    def probe(name, expect, shape, repeat=None):
        result = {"id": name, "expect": expect, "shape": shape}
        if repeat is not None:
            result["repeat"] = repeat
        return result

    return {
        "flange": [
            probe(
                "bolt",
                "void",
                ["z", "=pitch*cos(idx*90)", "=pitch*sin(idx*90)", 0, 10, "$r"],
                4,
            ),
            probe("hub", "material", ["ring_z", 0, 0, 0, 10, 8, 15]),
        ],
        "slide": [
            probe(
                "slot",
                "void",
                ["box", "=36-span/2", 13, "$floor", "$span", 14, "=14-floor"],
            ),
            probe("floorstock", "material", ["box", 13, 12, 0, 46, 16, "$floor"]),
        ],
        "fork": [
            probe("passage", "void", ["y", "=60-inset", 0, 19, 34, "$pin"]),
            probe("heel", "material", ["box", 0, 0, 0, 15, 34, 30]),
        ],
        "rail": [
            probe(
                "vent",
                "void",
                ["box", "=50-7*(count-1)+14*idx-width/2", 7, 0, "$width", 18, 7],
                "$count",
            ),
            probe("edge", "material", ["box", 0, 0, 0, 100, 5, 7]),
        ],
        "socket": [
            probe("seat", "void", ["z", 32, 18, "=20-plunge", "$plunge", "=gap+5"]),
            probe("shoulder", "material", ["ring_z", 32, 18, 0, "=20-plunge", 6, 9]),
        ],
        "bridge": [
            probe(
                "bore",
                "void",
                ["z", "=40-spacing/2+idx*spacing", 21, 0, 22, "=dia/2"],
                2,
            ),
            probe(
                "boss",
                "material",
                ["ring_z", "=40-spacing/2+idx*spacing", 21, 0, 22, "=dia/2", 9],
                2,
            ),
        ],
    }[family]


# Generation gets a complete brief, but no example program, draft, image,
# verdict or reference. The additional axis levels never go over the wire.
GENERATION = {
    "flange": (
        "Start from a solid circular disc R32 centered on (0,0), from Z=0 to 10.",
        {"pitch": 22, "r": 3.5},
    ),
    "slide": (
        "Start from a full rectangular block. The two vertical R3 through holes are centered at (7,20) and (65,20).",
        {"floor": 5, "span": 38},
    ),
    "fork": (
        "Start from a full rectangular block. The slot occupies X=16 to the right end, Y=8 to 26, Z=8 to the top.",
        {"inset": 15, "pin": 5},
    ),
    "rail": (
        "Start from a full rectangular block. The vertical end holes are R3 through at (7,16) and (93,16).",
        {"count": 3, "width": 6},
    ),
    "socket": (
        "Start from a full rectangular block. The vertical bore axis is (32,18); the mounting holes are vertical R3 through at (8,18) and (56,18).",
        {"gap": 6, "plunge": 8},
    ),
    "bridge": (
        "Start from a rectangular base occupying the full XY envelope, from Z=0 to 8.",
        {"dia": 10, "spacing": 42},
    ),
}


def generation():
    rows = []
    for r in cases():
        if r["kind"] != "control":
            continue
        extra, hidden = GENERATION[r["family"]]
        public = {**r["public"], "brief": extra + " " + r["public"]["brief"]}
        rows.append(
            {
                "public": public,
                "reference": r["reference"],
                "family": r["family"],
                "hidden": hidden,
            }
        )
    return rows
