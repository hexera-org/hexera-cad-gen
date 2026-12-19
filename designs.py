"""Original AI-authored constructive designs. Lengths in mm, resultant in N.

All parts preserve their two planar x-end interfaces and have a discretionary
through relief near y=0. Fixed features are not candidates for suppression.
"""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

import gmsh

SOURCE = "AI-authored from scratch: OpenAI assistant, constructive batch 1"
ACTIONS = ("keep", "shift", "suppress")
SIZES = (3.0, 2.0)


@dataclass(frozen=True)
class Design:
    family: str
    purpose: str
    length: float
    width: float
    depth: float
    hole_x: float
    radius: float
    gap: float
    shift: float
    force: tuple[float, float, float]


DESIGNS = (
    Design("strap", "Flat tension link", 40, 14, 5, 15, 2, 0.6, 3, (120, 0, 0)),
    Design("rib", "Spine-stiffened shelf arm", 48, 18, 5, 20, 1.6, 0.4, 2, (0, 0, -12)),
    Design("window", "Lightened actuator tie", 54, 20, 6, 11, 2.6, 1, 4, (200, 0, 0)),
    Design(
        "pocket", "Blind-pocket gauge carrier", 44, 22, 7, 24, 2, 0.8, 3, (0, -30, 0)
    ),
    Design("rail", "Twin flange guide beam", 52, 18, 4, 31, 1.8, 0.5, 3, (0, 0, -9)),
    Design(
        "notch", "Cable-clearance cantilever", 46, 16, 5, 29, 2.3, 0.3, 2.8, (0, 16, -8)
    ),
)


def key(value):
    return sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def plan(d, action, size):
    if action not in ACTIONS or size <= 0:
        raise ValueError("unknown action or invalid target size")
    state = asdict(d)
    force = list(state.pop("force"))
    parent = key([1, state])
    edit = {"op": action, "target": "relief", "dy": d.shift if action == "shift" else 0}
    setup = {
        "size": size,
        "algorithm3d": 1,
        "order": 1,
        "threads": 1,
        "seed": 1,
        "gmsh": gmsh.__version__,
        "young": 70000.0,
        "poisson": 0.33,
        "force": force,
        "support": "clamp x=0",
        "load": "uniform traction x=length",
    }
    return {
        "schema": 1,
        "source": SOURCE,
        "family": d.family,
        "state": state,
        "action": edit,
        "setup": setup,
        "parent": parent,
        "group": key([parent, setup]),
        "child": parent if action == "keep" else key([parent, edit]),
    }


def construct(d, action):
    """Build a single solid, returning the measured post-action facts."""
    occ = gmsh.model.occ
    length, width, depth = d.length, d.width, d.depth
    body = [(3, occ.addBox(0, 0, 0, length, width, depth))]

    def box(x, y, z, a, b, c):
        return (3, occ.addBox(x, y, z, a, b, c))

    if d.family == "rib":
        body, _ = occ.fuse(body, [box(3, 10, depth, length - 6, 3, 6)])
    elif d.family == "window":
        body, _ = occ.cut(body, [box(19, 4, -1, 24, width - 8, depth + 2)])
    elif d.family == "pocket":
        pocket = occ.addCylinder(22, 15, depth - 3, 0, 0, 4, 5)
        body, _ = occ.cut(body, [(3, pocket)])
    elif d.family == "rail":
        flanges = [box(4, y, depth, length - 8, 2, 5) for y in (8, 15)]
        body, _ = occ.fuse(body, flanges)
    elif d.family == "notch":
        notch = occ.addCylinder(16, width, -1, 0, 0, depth + 2, 6)
        body, _ = occ.cut(body, [(3, notch)])
    elif d.family != "strap":
        raise ValueError("unknown construction")
    if action not in ACTIONS:
        raise ValueError("unknown action")
    if action != "suppress":
        y = d.radius + d.gap + (d.shift if action == "shift" else 0)
        if not (
            d.radius < y < width - d.radius and d.radius < d.hole_x < length - d.radius
        ):
            raise ValueError("relief intersects perimeter")
        tool = occ.addCylinder(d.hole_x, y, -1, 0, 0, depth + 2, d.radius)
        body, _ = occ.cut(body, [(3, tool)])
    occ.synchronize()
    if len(body) != 1 or gmsh.model.getEntities(3) != body:
        raise ValueError("expected exactly one solid")
    volume = occ.getMass(*body[0])
    faces = gmsh.model.getEntities(2)
    if not volume > 0:
        raise ValueError("nonpositive volume")
    return {
        "volume_mm3": volume,
        "area_mm2": sum(occ.getMass(*f) for f in faces),
        "faces": len(faces),
    }
