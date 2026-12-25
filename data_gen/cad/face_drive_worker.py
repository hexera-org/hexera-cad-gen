"""Rigid wrong-motion controls on the reimported threaded flange assembly."""

import math
import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, coupling_worker, journal_worker, product_worker


def displaced(lugs, plate, radius, offset=0.025):
    """Offset each isolated imported projection at four cardinal position errors."""
    occ = gmsh.model.occ
    results = []
    for lug in lugs:
        x, y, _ = occ.getCenterOfMass(*lug)
        for dx, dy in ((offset, 0), (-offset, 0), (0, offset), (0, -offset)):
            samples = []
            for stroke in (-0.09, 0, 0.09):
                angle = 2 * math.asin(stroke / (2 * radius))
                copy = occ.copy([lug])
                if stroke:
                    occ.rotate(copy, 0, 0, 0, 0, 0, 1, angle)
                occ.translate(copy, dx, dy, 0)
                volume = coupling_worker.overlap(copy[0], plate)
                occ.remove(copy, recursive=True)
                samples.append(volume)
            results.append(
                {"center_mm": [x, y], "offset_mm": [dx, dy], "overlap_mm3": samples}
            )
    return results


def measure(root, request):
    path = root / "assembly.step"
    if attachment.digest(path.read_bytes()) != request["sha256"]:
        raise ValueError("changed face drive")
    gmsh.initialize(["face-drive"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    m = gmsh.model
    occ = m.occ
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    bodies = m.getEntities(3)
    if len(bodies) != request["solids"]:
        raise ValueError("incomplete threaded stack")
    selected = {
        k: product_worker.identify(bodies, s) for k, s in request["signatures"].items()
    }
    hub, plate = selected["hub"], selected["plate"]
    walls = {k: journal_worker.walls(v) for k, v in selected.items()}
    seat = product_worker.seat_area(plate, hub, 0)
    extra = {}
    if request.get("finished"):
        from . import lug_scan_worker

        extra["finish"] = lug_scan_worker.inspect(selected)
    # Remove the material below the seating plane on a copy, not on the
    # installed hub. Isolate each original protrusion for a per-lug witness.
    slab = (3, occ.addBox(-50, -50, -10, 100, 100, 10))
    bare, _ = occ.cut(occ.copy([hub]), occ.copy([slab]))
    lugs, _ = occ.intersect(occ.copy([hub]), [slab])
    if len(bare) != 1 or len(lugs) != 2:
        raise ValueError("expected two integral projections")
    lugs.sort(key=lambda b: occ.getCenterOfMass(*b))

    def rotate(body, angle):
        return coupling_worker.obstacle(body, plate, angle=angle)

    controls = {}
    for sign in (-1, 1):
        early, late = [
            sign * math.degrees(2 * math.asin(d / (2 * request["radius_mm"])))
            for d in (0.02, 0.09)
        ]
        controls[str(sign)] = {
            "clear_deg": early,
            "stop_deg": late,
            "clear_mm3": rotate(hub, early),
            "locked_mm3": rotate(hub, late),
            "bare_mm3": rotate(bare[0], late),
            "individual_mm3": [rotate(b, late) for b in lugs],
        }
    return {
        "request_id": key(request),
        "walls": walls,
        "seat_mm2": seat,
        "removed_mm3": math.fsum(occ.getMass(*b) for b in lugs),
        "controls": controls,
        **extra,
        **(
            {
                "displaced": displaced(
                    lugs,
                    plate,
                    request["radius_mm"],
                    request.get("offset_um", 25) / 1000,
                )
            }
            if request.get("offset_controls")
            else {}
        ),
    }


if __name__ == "__main__":
    folder = Path("/work")
    (folder / "face.json").write_bytes(
        attachment.encode(measure(folder, loads(sys.argv[1])))
    )
