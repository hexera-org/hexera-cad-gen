# Round sweeps along 3D paths

Use one `sweep` to add a constant-section bar or tube, cut a passage, specify
a material or void gauge, or bound a protected edit. No component library or
route solver is involved. Coordinates are absolute XYZ, dimensions in mm.

```sh
./data-gen cad-probe examples/sweep.json --sheet /tmp/sweep.png
"$PYTHON" -B -m ops.path_sweep --seed 62311
```

The [example](../examples/sweep.json) routes a 6 mm OD tube through two
different bend planes. Its editable first bend is independent of the inlet
and outlet coordinates. The bore radius drives the cutout and the gauge.
`sweeps` reports the calculated centerline and tool properties; `facts`
describes the measured final STEP. The nominal centerline is 87.27433 mm
long, with 30, 12 and 17 mm straight runs. A section at x=10 has area 5π mm².

## Shape array

```text
["sweep", startX,startY,startZ, outer,inner,
          cornerX,cornerY,cornerZ,bendRadius, ...,
          endX,endY,endZ]
```

Supply one to six interior waypoints with a **centerline** bend radius
after each. They are virtual intersections of the adjoining straight legs,
not points on the filleted path. Use `inner=0` for a solid. For a straight
tool use `cylinder` instead. Session dimensions accept `$name` and `=`
expressions. `fit` can vary outer radius at slot 4, inner at 5 and bend
radii at 9, 13, … before any terminal finishes. For example, a passage:

```json
{"bounds":[0,0,0,40,40,12],"values":{},"program":[
  {"op":"add","id":"stock","shape":["box",0,0,0,40,40,12]},
  {"op":"cut","id":"passage","shape":["sweep",-2,10,6,2,0,30,10,6,8,30,42,6]}
],"regions":[{"id":"path","expect":"void","shape":["sweep",-1,10,6,1.9,0,30,10,6,8,30,41,6]}]}
```

For turn angle θ in radians, trim `R tan(θ/2)` from both legs and insert a
circular arc of length `R θ`. This guarantees tangent continuity, not
curvature continuity. The cross-section is perpendicular to the tangent;
rotation around that tangent leaves the section unchanged. Consequently
there is no Frenet-frame singularity on straight legs and no implicit twist
policy for noncircular sections. These are open paths with flat end faces.

* Reject repeated points, nearly straight or reversing turns (`sin θ < 1e-6`),
  and legs consumed by neighboring bends. Straight runs, inside arc lengths,
  wall thickness, nonzero bore radius and `R − outer` must each be ≥0.001 mm.
* Build individual cylinders and partial tori. Adjacent pieces meet on their
  common disk. Check all other pairs for distance **before hollowing**,
  including the end faces. Require 0.001 mm clearance (1e-7 mm numerical
  allowance). Indeterminate distances, contact, disconnected joins and
  inconsistent volumes block release. This uses OCC distances, not a
  certified global minimum or a minimum bending radius for a material.
* With outer and inner radii `a,b` and total length `L`, the section area is
  `A = π(a²−b²)`. Expect volume `AL` and area `2A + 2π(a+b)L`. The centerline
  passes through the section centroid. Check the outer and inner tools
  individually before comparing the final section. For bounds, each disk
  contributes `a sqrt(1−(d·t)²)` beyond its center in unit direction `d`
  with tangent `t`. Include bend-interior extrema, not just the end disks.
  Independent STEP measurement supplements the distance-to-slab queries
  with stationary points computed from imported torus supports. A candidate
  must project back to the same XYZ and lie in the trimmed UV domain.

## What the STEP must show

A standalone sweep must have one shell, Euler characteristic 2 for a bar
or 0 for a tube, and one-to-one matches for every cylindrical run, toroidal
bend and end plane. Compare measured areas, centroids, orientations, trim
spans, radii and cap loop counts, plus whole-body volume, area and bounds.
Other operations can split or remove these faces; then use the general CSG
checks and require specifically the surviving bends. Analytical membership
uses trimmed sectors, not whole tori or rounded end caps. Shared internal
disks are not exterior boundaries. Probes straddle sidewalls and end faces;
the analytical test is sampled and the kernel is shared by build and import.

In a preview or private task, `required_bends` accepts 1–16 targets after
expansion. The two unit vectors are a plane normal (either sign) and the
radial **from the bend center toward the centerline at mid-turn**. They
must be perpendicular. The remaining fields are major radius, minor radius,
turn in degrees (strictly between 0 and 180), and integer 1 for a bore or 0
for an outer face. This requirement checks the STEP, not the operation name.

```json
[{"id":"inner_bend","shape":["bend","=40-bend","$bend",0,0,0,1,"=cos(45)","=-sin(45)",0,"$bend","$bore",90,1]}]
```

This selects the first inner bend in the example. Inspect `faces:{"kind":"Torus"}`
to see measured centers, axes, radii and orientation. The area centroid
is **not** on the centerline: integrating the toroidal surface element gives
radial distance `(R + r²/(2R)) sin(θ/2)/(θ/2)`. Matching the centroid rules
out another sector with identical radii and angle. A split face, ambiguous
match or reuse of the same face cannot pass. Require gauges too: intact
bend faces do not establish a clear passage through the whole part.

The [wall screen](quality.md) includes bend faces in routed designs. It
does not model stock bending, ovalization, springback, tooling or fixtures.
The random stress command tests 64 rigidly oriented routes against an
independent centerline calculation and 8,193 support stations per elbow,
plus 64 rotated end-clearance cases (overlap, touch, short gap and clear).
Seed `73249` includes a return bend for which both the OCC box and the
distance query understated a Z extremum by about 0.10 mm.
It is a regression control, not a measure of autonomous design ability.

**Known limitation:** in a protected-edit experiment on the example,
changing `bore` from 2 to 1.5 passed with swept edit windows at both bend
settings. Changing `bend` from 10 to 12 regenerated and verified both
solids, but the pairwise OCC subtraction and intersection volumes failed
the existing balance tolerance. Whole-part comparison stays unverified.
The separate [locality contract](session.md#protected-exterior-without-a-whole-part-overlap-estimate)
checked the exterior of the first bend at both bore settings and measured
zero exterior change. It does not recover the whole-part overlap.

## Research context

* Wang et al., *Computation of Rotation Minimizing Frames* (2008),
  DOI `10.1145/1330511.1330513`: double reflection addresses frame
  transport. Rotational symmetry makes that unnecessary here.
* He, Wang and Zhao, *Computer-Aided Design* 192 (2026), article 104024,
  DOI `10.1016/j.cad.2025.104024`: distinguishes local curvature problems
  from global overlaps, including endpoints, for planar spines. Our spatial
  piece-pair screen does not implement that paper's polynomial solver.
* Machchhar, *Computers & Graphics* 138 (2026), article 104651,
  DOI `10.1016/j.cag.2026.104651`: models the envelope of a moving rigid
  solid with algebraic constraints and subdivision. Here the available
  analytic faces permit direct support and topology checks instead.
* Ju et al., *Lifted Surfacing of Generalized Sweep Volumes* (2025),
  DOI `10.1145/3763360`: a more general implicit approach. This implementation
  preserves editable STEP analytic surfaces rather than reconstructing a
  sampled surface or sweeping an arbitrary deforming solid.
