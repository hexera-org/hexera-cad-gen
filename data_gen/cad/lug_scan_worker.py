"""Read complete meridians and probe end-mill access on the two separate members."""

import math

import gmsh

from . import bores, coupling_worker


def boundary(shape):
    return set(gmsh.model.getBoundary([shape], combined=False, oriented=False))


def scan(face):
    m = gmsh.model
    occ = m.occ
    kind = m.getType(*face)
    props = m.getEntityProperties(*face)[1]
    if abs(abs(props[5]) - 1) > 1e-9:
        raise ValueError("skew drive face")
    rims = []
    edges = boundary(face)
    for e in edges:
        adjacent = set(m.getAdjacencies(*e)[0]) - {face[1]}
        if not adjacent:
            continue
        (other,) = adjacent
        if m.getType(*e) != "Circle":
            raise ValueError("broken finish rim")
        box = m.getBoundingBox(*e)
        if box[5] - box[2] > 1e-6:
            raise ValueError("skew finish rim")
        x, y, z = occ.getCenterOfMass(*e)
        neighbor = (2, int(other))
        rims.append(
            {
                "center_mm": [x, y, z],
                "radius_mm": occ.getMass(*e) / math.tau,
                "neighbor": m.getType(*neighbor),
                "neighbor_area_mm2": occ.getMass(*neighbor),
            }
        )
    if len(edges) != 3 or len(rims) != 2:
        raise ValueError("interrupted finish")
    return {
        "type": kind,
        "rims": sorted(rims, key=lambda r: r["center_mm"][2]),
        "area_mm2": occ.getMass(*face),
        "support": props.tolist(),
        "inward": bool(bores.cylinder(face)["inward"]) if kind == "Cylinder" else None,
    }


def tool(body, land, pocket):
    """Swept shank of a 4 mm mill, 20 um stand-off, then a 50 um overcut."""
    occ = gmsh.model.occ
    lo, hi = land["rims"]
    x, y, z = lo["center_mm"]
    r = lo["radius_mm"]
    if r < 2.1:
        raise ValueError("insufficient interpolation radius")

    def probe(clearance):
        if pocket:
            # Bound the entire r-2 orbit by its outer disk, including any
            # unswept central core when the pocket exceeds 4 mm radius.
            gauge = (3, occ.addCylinder(x, y, z + 0.02, 0, 0, 12, r - clearance))
        else:
            # Axis orbits at r+2 on the underside of the bare hub.
            z0 = hi["center_mm"][2] - 0.02
            outer = (3, occ.addCylinder(x, y, z0, 0, 0, -12, r + 4))
            inner = (3, occ.addCylinder(x, y, z0, 0, 0, -12, r + clearance))
            (gauge,), _ = occ.cut([outer], [inner])
        volume = coupling_worker.overlap(gauge, body)
        occ.remove([gauge], recursive=True)
        return volume

    return {"clear_mm3": probe(0.02), "overcut_mm3": probe(-0.05)}


def inspect(parts):
    m = gmsh.model
    occ = m.occ
    result = {}
    for name, body in parts.items():
        faces = boundary(body)
        tori = [f for f in faces if m.getType(*f) == "Torus"]
        if len(tori) != 2 or len(occ.getSurfaceLoops(body[1])[0]) != 1:
            raise ValueError("expected two integral rounds")
        rows = []
        for torus in sorted(tori, key=lambda f: occ.getCenterOfMass(*f)):
            xy = occ.getCenterOfMass(*torus)[:2]
            group = {}
            for kind in ("Cylinder", "Torus", "Cone"):
                (face,) = [
                    f
                    for f in faces
                    if m.getType(*f) == kind
                    and math.dist(occ.getCenterOfMass(*f)[:2], xy) < 1e-6
                ]
                group[kind] = scan(face)
            group["mill"] = tool(body, group["Cylinder"], name == "plate")
            rows.append(group)
        result[name] = rows
    result["seated_overlap_mm3"] = [
        coupling_worker.overlap(parts[a], parts[b])
        for a, b in (("hub", "plate"), ("plate", "hub"))
    ]
    return result
