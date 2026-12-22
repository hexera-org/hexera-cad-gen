"""Ask a trusted JSON adapter for a CAD program. Do not run model-written code."""

import json
import os
import subprocess
from pathlib import Path

from . import privacy
from .isolation import ENV, sandbox
from .strict import loads

PRIMITIVES = (
    'Use mm. A box is ["box",x,y,z,dx,dy,dz]. '
    'Positive-axis cylinders are ["x" or "y" or "z",x,y,z,length,radius]. '
    "Tubes use ring_x, ring_y or ring_z and end with length,inner_radius,outer_radius. "
    "For cubic Bezier outlines use [bezier,x,y,z,depth,N,u,v,code,...] or bezier3d with the profile3d plane header, or bezierturn with depth=360 and coordinates radius,height. One CCW loop, 5..24 points including handles, at least 3 anchors. Code 1 starts a line, 3 starts a cubic followed by exactly two code-0 handles; end at next anchor, wrapping. Require a cubic. "
    "For a variable polygon section use [loft,x,y,z,nx,ny,nz,ux,uy,uz,N,h0,u1,v1,...,uN,vN,h1,u1,v1,...,uN,vN,...]. Project U hint normal to axis n; V=n cross U after normalization. Use 2..5 increasing heights, same 3..12 vertices per station (integer N), max 86 array items. Match corners by index; keep all interpolated sections strictly convex CCW. "
    "For rational profiles use [nurbs,x,y,z,nx,ny,nz,ux,uy,uz,P,N,K,...] in the loft frame. Degree P=2 or 3, N<=16 controls, K=1 extrusion or 2..4 ruled stations. Append N-P sorted interior knots in (0,1), at least two distinct, multiplicity <=P, then N shared weights 0.25..4 (max/min<=4), then K rows of height and N local u,v pairs. Close implicitly by repeating first control and weight; clamped endpoints implicit. Keep all sections star-shaped CCW about mean knot points. Max 86 items. "
    "For a smooth curved loft use [skin,x,y,z,nx,ny,nz,ux,uy,uz,N,K,code1,...,codeN,h0,u1,v1,...,uN,vN,...]. Same frame; K=2..5 increasing stations sharing N=5..14 points including handles and one Bezier code list. Keep every interpolated section star-shaped CCW about its mean anchor. Cubic interpolation through stations. Optionally append up to eight groups station_index,point_index,du/dh,dv/dh to edit rail slopes (zero based). Max 86 items. "
    "For a routed round section use [sweep,x0,y0,z0,outer_radius,inner_radius,x1,y1,z1,bend_radius1,...,xEnd,yEnd,zEnd]. Inner radius zero means solid. Give 1..6 noncollinear interior waypoints with bend radii greater than outer radius; leave straight runs between tangent bends. "
    "Use [cylinder,x,y,z,dx,dy,dz,r] for an arbitrary axis vector, or frustum with two "
    "distinct positive end radii instead of r. [rotbox,cx,cy,z,w,h,depth,degrees] "
    "rotates about the base centre around Z (degrees from -180 to 180). "
    "Use [sphere,cx,cy,cz,r], [torus,cx,cy,cz,major,minor] about Z with major > minor, "
    "or [prism,cx,cy,z,circumradius,height,sides,degrees] for a regular polygon "
    "extruded along +Z (3..16 integer sides, degrees from +X to first vertex). "
    "[profile,x,y,z,height,n,u1,v1,...,un,vn] extrudes a simple CCW local XY outline "
    "along +Z. Append up to two CW interior loops, each prefixed by its integer count. "
    "3..24 vertices per loop, 24 total; close implicitly. No touching, crossings or collinear turns. "
    "For exact line/arc extrusions use arcprofile or arcprofile3d with the corresponding profile header and triples u,v,bulge per vertex. Bulge controls the edge to the next vertex: 0 line, 1 CCW semicircle, -1 CW semicircle, 0.414213562373095 CCW quarter circle. Require at least one arc; abs(bulge)<=1. "
    "[revolve,cx,cy,z,360,n,r1,h1,...,rn,hn] turns one such CCW loop in radius and "
    "local height about Z at (cx,cy); radii >= 0.001 mm. No holes or partial turns. "
    "Use every parameter by exact string reference $name. No expressions. "
)


def adapter(argv, request, timeout, *, maximum=65536, metered=False):
    privacy.check_payload(request)
    # argv comes exclusively from the operator. The response is untrusted data.
    if not argv or not Path(argv[0]).is_absolute():
        raise ValueError("absolute adapter executable required")
    files = [
        (Path(p), p) for p in argv[1:] if Path(p).is_absolute() and Path(p).is_file()
    ]
    # Linux anonymous RAM-backed file: retain the sandbox's file size limit
    # without staging untrusted model text in a filesystem temporary file.
    with os.fdopen(os.memfd_create("adapter"), "w+b") as output:
        process = subprocess.run(
            [
                *sandbox(None, files=files, output_limit=maximum + 1),
                "--",
                os.path.normpath(argv[0]),
                *argv[1:],
            ],
            env=ENV,
            check=False,
            input=json.dumps(request, allow_nan=False).encode(),
            stdout=output,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
        output.seek(0)
        raw = output.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("response exceeds 64 KiB or configured output cap")
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, "isolated adapter")
    reply = loads(raw.decode("utf-8"))
    return (reply, len(raw)) if metered else reply
