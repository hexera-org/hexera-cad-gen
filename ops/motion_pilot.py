"""Two independent synthetic mechanism requests. No follow-ups or fallback designs."""

import argparse
import json
from pathlib import Path

from data_gen.isolation import ROOT
from data_gen.strict import key

from . import astra_pilot, grid_pilot, mount_concepts

AUTHOR = (
    'Author a complete editable moving CAD assembly. JSON ONLY {"dimensions":{"name":number,...},"parts":[{"name":"...","bounds":[xmin,ymin,zmin,xmax,ymax,zmax],"program":[{"id":"...","op":"add","shape":[...]},...],"regions":[{"id":"...","expect":"material","shape":[...]}]},...],"motion":{...}}. '
    "Unique lowercase snake_case identifiers. All coordinates in world mm at neutral. Bounds must match exact final extents. No touching or overlap between parts. One connected solid per part. Use small material gauges wholly inside finished material, at least one per part. "
    'First add then ordered add/cut operations, no redundant operations. Numbers in shapes, bounds, motion fields may use "$name" or "=2*name+1" formulas with bare dimension names, + - * / and sin,cos in degrees. Dimensions map to literal numbers only. '
    'Shapes ["box",xmin,ymin,zmin,dx,dy,dz], ["z",x,y,z,length,radius] cylinder along positive Z, ["ring_z",x,y,z,length,inner_radius,outer_radius], ["profile",x,y,z,depth,N,u1,v1,...,uN,vN] positive Z extrusion of an implicitly closed CCW polygon relative to x,y; N=3..24; no duplicate or collinear turns. '
    'Motion: {"kind":"revolute","moving":["arm"],"pivot_mm":[0,0,0],"axis":[0,0,1],"limits_deg":[-20,20],"minimum_mm":0.1,"journals":[...],"output":{"part":"arm","vertex_mm":[x,y,z],"direction":[0,1,0],"displacements_mm":[negative_limit_displacement,positive_limit_displacement],"tolerance_mm":0.001}}. '
    "For prismatic omit pivot_mm entirely, replace limits_deg with limits_mm and change kind, moving, output part and direction. Output measures signed change from neutral at each limit, select a REAL sharp outer polygon or box corner, not a circle or bore. "
    'Each journal: {"shaft":"pin","bearing":"arm","axis":"z","station_mm":[0,0,0],"radial_gap_mm":[0.12,0.28],"datum_tolerance_mm":0.001,"minimum_engagement_mm":8,"shaft_radius_error_mm":0.02,"bore_radius_error_mm":0.02,"relative_offset_mm":0.02,"axial_float_mm":0.25}. Set names, station at bore center mid thickness, and minimum engagement as requested. All other tolerances as shown. No other fields, no prose.'
)

BRIEFS = {
    "bellcrank": (
        "Design a lightweight aircraft control bellcrank and fixed pin, exactly two parts arm and pin. +Z axis at origin, rotation -20 to +20 degrees, clearance 0.1. Pin is R4 from Z=-9 to +9. Arm thickness 10 centered on Z=0 with through pivot R4.2, minimum engagement 9.5. "
        "Provide two through linkage holes R3 at X=reach,Y=0 and X=0,Y=36. Define dimension reach=55; also regenerate at reach=62. Keep at least 4 mm of material radially around each linkage opening. "
        "Choose an efficient nonrectangular arm outline with relieved corners or tapered arms, not a full triangle or rectangle. Total arm volume under 30000 mm3. Keep whole arm inside X=-15..reach+12 and Y=-15..48. "
        "Output a sharp corner on the long arm near the positive X end, Y direction displacement at each limit must exceed 18 mm in absolute value. Derive signed displacement from vertex X,Y and rotation, also after changing reach. Do not model linkage rods."
    ),
    "caliper": (
        "Create an automotive floating brake caliper guide bridge and two fixed guide pins. No hydraulic components, pads or rotor geometry. Three parts: moving bridge, fixed lower_pin and upper_pin. All axes parallel Z. Pins R5, from Z=-30 through +30 at X=0, Y=-40 and +40 respectively. "
        "Use a single moving part of thickness 16 centered at Z=0 with through bores R5.2 over pins. Each journal minimum engagement 15.5. Prismatic along +Z, minimum clearance 0.1. Define dimension travel=7, use limits -travel,+travel. Also regenerate at travel=10. Output a sharp exterior corner along Z. "
        "Provide two through R3.5 mounting holes on X=32 at Y=+/-29 with at least 4 mm radial material around each. Leave the entire region X>=18, Y=-16..16 clear for a service window open to positive X (through full thickness). Design shaped ears or clipped corners, not just a rectangular plate. "
        "All bridge stock inside X=-14..46,Y=-54..54. Minimize moving volume under 70000 mm3. Pick your own outline and internal reliefs. Keep both pins separate."
    ),
}

SETTINGS = {"bellcrank": ("reach", 55, 62), "caliper": ("travel", 7, 10)}


def jobs():
    result = []
    for i, (name, brief) in enumerate(BRIEFS.items()):
        wire = grid_pilot._generation_body({"public": {"brief": brief}})
        wire.update(
            instructions=AUTHOR,
            max_output_tokens=4096,
            metadata={"data_gen_request": key(["motion/1", name, brief, AUTHOR])},
        )
        result.append((name, i, wire))
    return result


def plan():
    return {
        "schema": "motion/1",
        "wires": [key(w) for _, _, w in jobs()],
        "settings": SETTINGS,
        "rule": "One unmodified answer per brief; no retries. Independently require installed pin and bore locations, journal tolerance and engagement, functional holes with 4 mm annular stock, envelope, volume, service window where specified, signed output, full clearance and replay. Record rejection at either setting. No ranking across applications.",
        "limits": {
            **astra_pilot.LIMITS,
            "calls": 2,
            "max_output": 4096,
            "tokens": 12288,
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
        raise ValueError("explicit external 52 cent consent required")
    return mount_concepts._collect(root, plan(), jobs())


def answers(root):
    return dict(zip(BRIEFS, mount_concepts._restore(root, plan(), jobs()), strict=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.root, consent=args.send_synthetic, cents=args.approve_cents)
        )
    )
