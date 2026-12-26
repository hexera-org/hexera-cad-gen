"""Sandboxed, bounded pin and keeper concept. No modification of the input STEP."""

import sys
from pathlib import Path

import gmsh

from ..recheck import stable_step
from ..strict import key, loads
from . import attachment, product_worker, thread_install_worker


def build(root, req):
    path = root / "assembly.step"
    if attachment.digest(path.read_bytes()) != req["sha256"]:
        raise ValueError("wrong baseline")
    gmsh.initialize(["service"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(req["signatures"])
    occ.remove([parts.pop("pin"), parts.pop("keeper")], recursive=True)
    x, z = req["center_mm"]
    r = req["stem_radius_mm"]
    left = -req["hub_mm"] / 2 - 0.25
    right = x + req["tail_mm"]
    stem = (3, occ.addCylinder(left, 0, z, right - left, 0, 0, r))
    head = (
        3,
        occ.addCylinder(
            left - req["cap_mm"], 0, z, req["cap_mm"], 0, 0, req["head_mm"] / 2
        ),
    )
    (pin,), _ = occ.fuse([stem], [head])
    hole = (3, occ.addCylinder(x, -10, z, 0, 20, 0, 0.5))
    (parts["pin"],), _ = occ.cut([pin], [hole])

    def wire(y, length, radius):
        return (3, occ.addCylinder(x, y, z, 0, length, 0, radius))

    # Slide the straight headed rod from -Y. Snap-ring groove past +Y face.
    y = r + 0.2
    (parts["keeper"],), _ = occ.fuse(
        [wire(-y, 2 * y, 0.4)],
        [wire(-y - 0.5, 0.5, 0.64), wire(y, 0.45, 0.28), wire(y + 0.45, 0.4, 0.4)],
    )
    (ring,), _ = occ.cut([wire(y + 0.05, 0.35, 0.64)], [wire(y, 0.45, 0.30)])
    slot = (3, occ.addBox(x - 0.23, y, z - 1, 0.46, 0.45, 1))
    (parts["clip"],), _ = occ.cut([ring], [slot])
    occ.synchronize()
    signatures = {k: product_worker.signature([v])[0] for k, v in parts.items()}
    dest = root / "candidate.step"
    gmsh.write(str(dest))
    raw = stable_step(dest.read_bytes())
    dest.write_bytes(raw)
    return {
        "request_id": key(req),
        "sha256": attachment.digest(raw),
        "signatures": signatures,
    }


if __name__ == "__main__":
    root = Path("/work")
    (root / "candidate.json").write_bytes(
        attachment.encode(build(root, loads(sys.argv[1])))
    )
