"""Metered product authoring: same feature language for unrelated vehicle parts."""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from data_gen.isolation import ROOT
from data_gen.strict import key

from . import astra_pilot, grid_pilot, mount_concepts

AUTHOR = (
    'Author a complete editable CAD product in mm. JSON only {"dimensions":{"name":number,...},"parts":[{"name":"...","bounds":[xmin,ymin,zmin,xmax,ymax,zmax],"program":[{"id":"...","op":"add","shape":[...]},...],"regions":[{"id":"...","expect":"material" or "void","shape":[...]},...]},...]}. '
    'Use unique lowercase snake_case names. Each part must end as one connected solid. Optional part field count (integer or "$name") creates that many instances with zero-based variable station. '
    'Features ordered add or cut, first add. Optional feature field repeat (integer or "$name") with zero-based idx. Up to 64 expanded features per part. No redundant operations. '
    'Numbers in bounds and shapes may be literal, "$name" or formula strings like "=pitch*cos(360*idx/n)" using bare dimension names, idx or station, + - * / parentheses, sin and cos in degrees. No other math. '
    'Stock or tools: ["box",xmin,ymin,zmin,dx,dy,dz]; ["z",x,y,z,length,radius] cylinder along positive Z; ["ring_z",x,y,z,length,inner_radius,outer_radius]; '
    '["rotbox",x,y,z,width_x,width_y,depth,angle_deg] rotated about bottom face CENTER xyz, angle -180..180; ["revolve",0,0,0,360,N,r1,h1,...,rN,hN] solid of revolution about Z from CCW closed radius/height section, 3..24 points with radius>0, no duplicate endpoint or collinear turns. '
    'Also ["symmetric_foil",x,y,z,depth,chord,ratio] smooth NACA 00xx section extruded +Z, leading edge x,y, chord along X, ratio e.g. 0.12. For foil stock specify "bounds":"profile". '
    "Use at least one small internal material region gauge per component using simple box, z or ring_z wholly inside material. Exact bounds. No extra fields or explanation."
)

BRIEFS = {
    "panel": (
        "Design a wind-tunnel wing skeleton. Chord 406.4, span 812.8 along Z. Dimensions must include chord, span, ribs=9. Use exactly three part definitions: rib (count $ribs), main_spar and rear_spar. "
        "Ribs: full smooth NACA 0012 at origin XY 0,0. Each 4 mm thick, evenly spaced from first start Z=0 to last END Z=span. "
        "Use two continuous hollow tubular spars parallel Z from 0 to span at y=0, x=0.28*chord and 0.68*chord. Main OD 24 wall 2, rear OD 14 wall 1.5. "
        "Provide matching through bores in every rib with 0.20 mm RADIAL clearance. Also create 5..9 circular lightening holes R6..16 per rib on y=0, with radii following available thickness, total lightening area >=2000 mm2. "
        "Keep >=4 mm web to every other opening and to the curved contour. Keep all holes inside x=15..350. No skin. Use shared expressions for spar and rib centers. Preserve fit if span or rib count changes."
    ),
    "rotor": (
        "Design an original ventilated automotive brake disc study. One part rotor. Bounds [-156,-156,0,156,156,50]. Two machined friction cheeks Z=0..8 and 17..25 each from R100 to R156, uninterrupted annular working tracks R104..154. "
        "Connect by 24..36 straight radial cooling vanes with uniform angular pitch. Dimension vanes must be an integer used for repeat and angular pitch. Each vane length 50..53, width 4..6; center radius 128; bridge only the internal gap 8..17. Leave every channel open radially, no solid web blocking inlet at gap height. "
        "Use an integral stepped or tapered hollow bell joined to the upper cheek only. Incorporate turned transitions and outer rim edge chamfers up to 1 mm using revolved sections. "
        "Flat mounting flange Z=42..50 from R32.5 through at least R68, exact 65 mm center bore. Five through holes radius 8 on 112 mm pitch circle, first at +X. No drilling through friction tracks. "
        "Keep bell clear of center cavity R0..66 below flange. Start with upper cheek and bell, connect vanes before lower cheek. Use 360*idx/vanes-180 for rotbox orientation and location. Preserve geometry if vane count changes."
    ),
}


def jobs():
    batch = []
    for i, (name, brief) in enumerate(BRIEFS.items()):
        wire = grid_pilot._generation_body({"public": {"brief": brief}})
        wire.update(
            instructions=AUTHOR,
            max_output_tokens=4096,
            metadata={"data_gen_request": key(["vehicle/1", AUTHOR, name, brief])},
        )
        batch.append((name, i, wire))
    return batch


def plan():
    return {
        "schema": "vehicle/1",
        "wires": [key(w) for _, _, w in jobs()],
        "rule": "Build unmodified programs; require component replay, measured profiles, material, interfaces, channel and opening checks. Report nominal and changed settings separately. No retry.",
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 2,
            "tokens": 12288,
            "max_output": 4096,
            "micro_usd": 520000,
        },
    }


def run(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 52
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit external 52 cent synthetic authorization required")
    return mount_concepts._collect(root, plan(), jobs())


def answers(root):
    return dict(zip(BRIEFS, mount_concepts._restore(root, plan(), jobs()), strict=True))


def repair_plan(root):
    rotor = answers(root)["rotor"]
    if key(rotor) != "a2b9b1c38bbfda655560b99edd1009111d5dd010cf64096de0855ab385e339c1":
        raise ValueError("unreviewed rotor drawing")
    public = {
        "dimensions": rotor["dimensions"],
        "feature": rotor["parts"][0]["program"][0],
        "failure": "Measured STEP flat face at Z25 spans R105..155.3. It must include all of R104..154. Bell interferes with the innermost 1 mm of the pad sweep.",
    }
    instructions = (
        "Revise only the turned upper cheek and integral tapered bell feature. Return one JSON feature object with the same id, op and shape format. "
        "Do not change any other dimensions or features. Only change geometry within R68..106 Z23..42. Retain CCW radius/height contour, exact flange, all chamfers, vane seats, and hollow center. "
        "Leave at least 0.5 mm extra flat land radially inward of the required working track. No code or prose."
    )
    wire = grid_pilot._generation_body({"public": public})
    wire.update(
        instructions=instructions,
        max_output_tokens=2048,
        metadata={"data_gen_request": key(["rotor-repair/1", public, instructions])},
    )
    return {
        "schema": "rotor-repair/1",
        "wires": [key(wire)],
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 1,
            "tokens": 4096,
            "max_output": 2048,
            "micro_usd": 160000,
        },
    }, [("bell", 0, wire)]


def repair(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 16
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 16 cent correction consent required")
    return mount_concepts._collect(root / "bell", *repair_plan(root))


def revised(root):
    (step,) = mount_concepts._restore(root / "bell", *repair_plan(root))
    rotor = deepcopy(answers(root)["rotor"])
    program = rotor["parts"][0]["program"]
    if (
        not isinstance(step, dict)
        or set(step) != {"op", "shape", "id"}
        or step["op"] != "add"
        or step["id"] != program[0]["id"]
        or not isinstance(step["shape"], list)
        or step["shape"][:1] != ["revolve"]
    ):
        raise ValueError("out of scope repair")
    program[0] = step
    return rotor


def wing_plan(root):
    panel = answers(root)["panel"]
    if key(panel) != "59876c92a4a24fe5327277a33919cfcc039969c44011830add6453fc13ac7724":
        raise ValueError("unreviewed panel")
    feedback = {
        "dimensions": panel["dimensions"],
        "measurement": "At X223 R14 to X250 R10 there is 3 mm web. At X151 R16 to X187 R16 only 4 mm.",
    }
    correction = (
        "Return one JSON object containing only changed dimension names mapped to numeric values. Only reduce existing hole_*_radius dimensions. "
        "Maintain six lightening holes R6..16 with total area >=2000 mm2. Ensure >=5 mm web between circular openings after correction. No other changes. No explanation."
    )
    brief = {
        "brief": "Create the solid outer mold line for a swept, tapered research wing tooling master, not an extrusion. Four spanwise stations. Root chord 406.4 and ratio 0.12. Root leading edge at X0 Y0 Z0 with zero twist. Tip chord 214, ratio 0.115, leading edge X110 Y42 Z900, twist -3 degrees. Choose smooth intermediate stations. Use dimension names span, tip_chord, tip_twist, sweep and rise for driving tip and intermediate stations proportionally. Must also work with span 1100, tip chord 245, twist -2. Keep one uninterrupted solid with no cuts. Place a small test gauge near root inside section."
    }
    prompt = (
        AUTHOR
        + ' New stock ["foil_stations",z,x,y,chord,ratio,twist,...] repeating SIX items per station. Smooth cubic span interpolation. Twist degrees about each leading edge. Use bounds "profile". No annotations.'
    )
    batch = []
    for i, (data, instructions) in enumerate(((feedback, correction), (brief, prompt))):
        wire = grid_pilot._generation_body({"public": data})
        wire.update(
            instructions=instructions,
            max_output_tokens=4096,
            metadata={"data_gen_request": key(["wing/1", data, instructions])},
        )
        batch.append(("wing", i, wire))
    return {
        **plan(),
        "schema": "wing/1",
        "wires": [key(w) for _, _, w in batch],
        "rule": "Require replayable STEP, reduced hole radii only, 5 mm inter-hole webs. Separately replay four-station master at two settings.",
    }, batch


def wings(root, *, consent, cents):
    if (
        consent is not True
        or type(cents) is not int
        or cents != 52
        or root.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("explicit 52 cent wing campaign required")
    return mount_concepts._collect(root / "wings", *wing_plan(root))


def wing_drawings(root):
    patch, master = mount_concepts._restore(root / "wings", *wing_plan(root))
    panel = deepcopy(answers(root)["panel"])
    dims = panel["dimensions"]
    if not isinstance(patch, dict) or not patch:
        raise ValueError("invalid dimension patch")
    for k, x in patch.items():
        if not (
            k in dims
            and k.startswith("hole_")
            and k.endswith("_radius")
            and type(x) in (int, float)
            and 6 <= x < dims[k]
        ):
            raise ValueError("out of scope rib repair")
        dims[k] = x
    return panel, master


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--repair", action="store_true")
    stage.add_argument("--wings", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    print(
        json.dumps(
            (repair if args.repair else wings if args.wings else run)(
                args.root, consent=args.send_synthetic, cents=args.approve_cents
            )
        )
    )
