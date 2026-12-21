"""V28A and V28C prismatic CAD fixtures, without service assumptions."""

import math
from itertools import product

# Length, initial dimensions and historical stock ceilings (mm).
TRANSFER = {
    "heat_bar": (90, {"width": 12, "height": 6}, {"width": 19, "height": 12}),
    "tie_tube": (140, {"wall": 2}, {"wall": 4}),
    "torsion": (180, {"radius": 5}, {"radius": 8}),
    "flexure": (
        420,
        {"web": 3, "height": 12, "flange": 18, "thickness": 3},
        {"web": 5, "height": 20, "flange": 30, "thickness": 6},
    ),
}
LEVELS = ((16, 20, 24), (20, 24, 28), (2, 3, 4))


def configurations():
    for family, (length, initial, _) in TRANSFER.items():
        yield family, (family, length, initial)
        for axis, value in initial.items():
            for percent in (10, 25, 50, 100):
                dims = {**initial, axis: value * (100 + percent) / 100}
                yield f"{family}_{axis}_{percent}", (family, length, dims)
    for family in ("i_beam", "channel", "tube"):
        for w, h, t in product(*LEVELS):
            yield (
                f"{family}_{w}_{h}_{t}",
                (family, 600, {"width": w, "height": h, "wall": t}),
            )


CONFIGS = dict(configurations())


def dimensions(name):
    family, length, d = CONFIGS[name]
    limits = TRANSFER[family][2] if family in TRANSFER else {}
    return {
        "source": "V28A" if limits else "V28C",
        "length_mm": length,
        "dimensions_mm": d.copy(),
        "stock_limits_mm": limits.copy(),
        "exceeds_stock": sorted(k for k, v in limits.items() if d[k] > v),
    }


def document(name):
    family, length, d = CONFIGS[name]
    steps, regions = [], []

    def feature(label, shape, op="add"):
        steps.append({"op": op, "id": label, "shape": shape})

    def gauge(label, shape, expect="material"):
        regions.append({"id": label, "shape": shape, "expect": expect})

    def box(y, z, width, height):
        return ["box", 0, y, z, length, width, height]

    if family in ("torsion", "tie_tube"):
        if family == "torsion":
            r = d["radius"]
            feature("shaft", ["x", 0, 0, 0, length, r])
            gauge("core", ["x", 0, 0, 0, length, r])
        else:
            r = 4 + d["wall"]
            feature("sleeve", ["ring_x", 0, 0, 0, length, 4, r])
            gauge("wall", ["ring_x", 0, 0, 0, length, 4, r])
            gauge("bore", ["x", 0, 0, 0, length, 4], "void")
        bounds = [0, -r, -r, length, r, r]
    elif family == "flexure":
        w, h, b, t = (d[k] for k in ("web", "height", "flange", "thickness"))
        feature("web", box(-w / 2, 0, w, h))
        feature("cap", box(-b / 2, h, b, t))
        gauge("stem", box(-w / 2, 0, w, h))
        gauge("flange", box(-b / 2, h, b, t))
        for label, y in (("left", -b / 2), ("right", w / 2)):
            gauge(label, box(y, 0, (b - w) / 2, h), "void")
        bounds = [0, -b / 2, 0, length, b / 2, h + t]
    else:
        w, h = d["width"], d["height"]
        bounds = [0, 0, 0, length, w, h]
        if family != "i_beam":
            feature("stock", box(0, 0, w, h))
        if family == "heat_bar":
            gauge("bar", box(0, 0, w, h))
        else:
            t = d["wall"]
            gap = h - 2 * t
            gauge("bottom", box(0, 0, w, t))
            gauge("top", box(0, h - t, w, t))
            if family == "i_beam":
                side = (w - t) / 2
                feature("web", box(side, 0, t, h))
                feature("bottom", box(0, 0, w, t))
                feature("top", box(0, h - t, w, t))
                gauge("web", box(side, t, t, gap))
                gauge("left", box(0, t, side, gap), "void")
                gauge("right", box(w - side, t, side, gap), "void")
            else:
                closed = family == "tube"
                clear = w - (2 if closed else 1) * t
                feature(
                    "opening",
                    ["box", -1, t, t, length + 2, clear + int(not closed), gap],
                    "cut",
                )
                gauge("web", box(0, t, t, gap))
                gauge("opening", box(t, t, clear, gap), "void")
                if closed:
                    gauge("return_wall", box(w - t, t, t, gap))
    return {
        "family": family,
        "source": dimensions(name)["source"],
        "brief": f"Uniform {family} section along +X, length {length} mm. Preserve all section regions end to end.",
        "spec": {
            "bounds": bounds,
            "regions": regions,
            "topology": {"handles": int(family in ("tube", "tie_tube")), "cavities": 0},
        },
        "parameters": {},
        "program": steps,
        "edits": [],
    }


def verify(name, facts):
    """Compare imported mass properties to closed-form cross-section geometry."""
    family, length, d = CONFIGS[name]
    cy = cz = 0
    if family in ("torsion", "tie_tube"):
        inner = 4 if family == "tie_tube" else 0
        outer = inner + d["wall"] if inner else d["radius"]
        area = math.pi * (outer**2 - inner**2)
        iy = math.pi * (outer**4 - inner**4) / 4
        if not math.isclose(facts["inertia_mm5"][0] / length, 2 * iy, rel_tol=1e-8):
            raise ValueError("polar section mismatch")
    elif family == "flexure":
        w, h, b, t = (d[k] for k in ("web", "height", "flange", "thickness"))
        a1, a2 = w * h, b * t
        area = a1 + a2
        cz = (a1 * h / 2 + a2 * (h + t / 2)) / area
        iy = (w * h**3 + b * t**3) / 12 + a1 * a2 / area * ((h + t) / 2) ** 2
    else:
        w, h, t = d["width"], d["height"], d.get("wall", 0)
        gap = w - (2 if family == "tube" else 1) * t if t else 0
        area = w * h - gap * (h - 2 * t)
        iy = (w * h**3 - gap * (h - 2 * t) ** 3) / 12
        cy, cz = w / 2, h / 2
        if family == "channel":
            cy = (w * w * t + t * t * (h - 2 * t) / 2) / area
    measured = facts["volume_mm3"] / length
    moment = facts["inertia_mm5"][4] / length - measured * length**2 / 12
    center = [length / 2, cy, cz]
    if (
        not math.isclose(measured, area, rel_tol=1e-8)
        or not math.isclose(moment, iy, rel_tol=1e-8)
        or any(
            abs(a - b) > 1e-6 for a, b in zip(facts["center_mm"], center, strict=True)
        )
    ):
        raise ValueError("section mismatch")
    return {"area_mm2": measured, "centroidal_iy_mm4": moment}
