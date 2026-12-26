"""Try to disprove free fit and rigid field servicing on reimported assemblies."""

import sys
from pathlib import Path

import gmsh

from ..strict import key, loads
from . import attachment, thread_install_worker
from . import coupling_worker as cw


def bracket(evaluate, limit):
    # Report a threshold witness rather than claiming an exact first touch.
    samples = []

    def blocked(value):
        overlap = evaluate(value)
        samples.append([value, overlap])
        return overlap > 1e-6

    lo, hi = 0.0, limit
    if blocked(lo) or not blocked(hi):
        raise ValueError("unbracketed contact")
    for _ in range(10):
        mid = (lo + hi) / 2
        if blocked(mid):
            hi = mid
        else:
            lo = mid
    return {"clear_to_threshold": lo, "blocked": hi, "samples": samples}


def run(root, req):
    gmsh.initialize(["counterexample"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    occ = gmsh.model.occ
    path = root / "assembly.step"
    if attachment.digest(path.read_bytes()) != req["sha256"]:
        raise ValueError("wrong counterexample source")
    occ.importShapes(str(path), format="step")
    occ.synchronize()
    parts = thread_install_worker.match(req["signatures"])
    shaft, pin, hub, rod = [parts[k] for k in ("shaft", "pin", "hub", "keeper")]
    results = {
        "request_id": key(req),
        "step_sha256": req["sha256"],
        "threshold_mm3": 1e-6,
    }
    for name, a, b in [("input", shaft, pin), ("barrel", pin, hub)]:
        results[name] = [
            bracket(
                lambda angle, a=a, b=b, sign=sign: cw.obstacle(
                    a, b, angle=sign * angle
                ),
                1.0,
            )
            for sign in (-1, 1)
        ]
    results["rod_alone"] = (
        [
            bracket(
                lambda dy, sign=sign: cw.obstacle(rod, pin, move=[0, sign * dy, 0]),
                req["limit_mm"],
            )
            for sign in (-1, 1)
        ]
        if "clip" not in parts
        else []
    )
    if "clip" in parts:
        clip = parts["clip"]
        results["clip_exit"] = bracket(
            lambda z: cw.obstacle(clip, rod, move=[0, 0, z]), 0.38
        )
        results["withdrawal"] = [
            {
                "dz_mm": j * 0.05,
                "overlap_mm3": cw.obstacle(clip, rod, move=[0, 0, j * 0.05]),
            }
            for j in range(21)
        ]
        results["rod_left_with_clip"] = bracket(
            lambda dy: cw.obstacle(clip, pin, move=[0, -dy, 0]), 0.5
        )
        # Keep the clip out of the post-removal sample. Check the actual headed
        # keeper against both pin and barrel in addition to the original gauges.
        results["unclipped_rod"] = [
            {
                "dy_mm": -dy,
                "overlap_mm3": sum(
                    cw.obstacle(rod, body, move=[0, -dy, 0]) for body in (pin, hub)
                ),
            }
            for dy in (0, 0.5, 1, 2, 4, 6, 8, 12, 16)
        ]
    return results


if __name__ == "__main__":
    root = Path("/work")
    (root / "record.json").write_bytes(attachment.encode(run(root, loads(sys.argv[1]))))
