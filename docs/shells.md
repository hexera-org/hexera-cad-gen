# Inward shells and local wall measurements

```sh
./data-gen cad-probe examples/shell.json --sheet /tmp/shell.png
"$PYTHON" -B -m ops.shell_sweep --seed 62471
```

The [example](../examples/shell.json) opens the top of a solid, then cuts
a circular side port. At 2 mm thickness the shell removes 56 × 36 × 23 =
46,368 mm³. The rim section has area 384 mm². The subsequent radius-4 port
removes another 32π mm³. Change `wall` and `port` independently. The floor,
side, rim, passage and central clearance are checked on the finished part.

## Construction

```json
{"bounds":[0,0,0,40,30,20],"values":{"wall":2},"program":[
  {"id":"stock","op":"add","shape":["box",0,0,0,40,30,20]},
  {"id":"skin","op":"shell","shape":["walls","$wall",1]}
],"required_walls":[
  {"id":"bottom","shape":["wall",20,15,0,0,0,1,"$wall"],"tolerance_mm":0.001}
]}
```

`shell` must be the second feature, immediately after one unrepeated `add`.
It operates on that solid, not a named primitive library. A later `add` or
`cut` is allowed, followed by optional terminal finishes. The selector is
`["walls", thickness, ...openRoles]`. Use a literal, parameter or expression
for thickness. `fit` can vary slot 1 on unfinished parts. Opening roles are
zero to six distinct literal integers in increasing order, never CAD tags.
Omit roles for a sealed void. Selected faces cannot share an edge.

* Roles 0 and 1 are the start and end caps, respectively. A box starts at
  its base, a loft at the first station and a sweep at its first endpoint.
* For a convex polygon, role `2+i` corresponds to the directed edge from
  vertex `i` to the next vertex, wrapping at the end. On `box` and `rotbox`
  the side order is local −Y, +X, +Y, −X. `prism` starts at the specified
  first-vertex angle. `profile` and `profile3d` use the solved vertex order.
  Use one strictly convex loop with 3–12 vertices. For `loft`, supply two
  such sections with planar side panels. Twisted panels are rejected.
* `x`, `y`, `z`, `cylinder`, `frustum` and a solid `sweep` allow only cap
  openings. A retained sweep cap must fit entirely on its straight run.
  Already hollow inputs, branched routes, arbitrary Boolean stock, curved
  sketch loops and general freeform offsets are outside this operation.

Roles follow the authored order, **not** the nearest face after an edit.
The stock face kinds and count must remain stable across the grid. Reordering
vertices changes what a role means. Use independent gauges to constrain
world-space interfaces. A sealed core on a final part is incompatible with
the [billet milling screen](milling.md).

## Geometry and verification

The isolated worker matches source supports to actual stock faces by type,
orientation, area and centroid plus applicable curve dimensions. One path
uses a native inward OCC offset. For zero openings the kernel returns
the core, which is subtracted from the original solid. A planar-sided loft
uses actual plane faces for offsetting; an offset of a nominally planar
spline can come back from STEP as an unclassified surface. The reference
for open lofts still uses the regular ruled-patch implementation.

The reference calculation moves retained planes inward by their unit
normal distance, leaves opening planes fixed and intersects neighboring
supports at the new cap heights. It rejects ill-conditioned intersections,
violations of other half-spaces and collapsed or inverted sections. On a
cone of slope `s = Δradius / length`, the radius at a fixed station decreases
by `thickness × sqrt(1+s²)`, not just the thickness. A swept circular tool
keeps the centerline bends and shrinks the radius. Retained caps shorten
the first and last straight runs. Analytical membership and repair scoring
use stock minus the resulting core.

The shell-stage STEP is checked before counting subsequent operations.
`shell_geometry` requires a one-to-one match of every retained outer and
inner support plus a two-loop rim for each opening. The worker measures
normal separation from paired support data, checks area and volume, closed
incidence, shell count and boundary Euler characteristic `4 − 2 × openings`.
Both directional Boolean differences between the imported shell and the
other construction must be empty. Normally the export uses the native
offset and the comparison uses stock minus the calculated core. Sweeps
and sealed shells reverse these roles because the native offset can reorder
faces between builds. Both constructions are mandatory in either case.
The disposable comparison volume is checked at full precision before
reporting ten significant digits to avoid summation-order noise. No STEP
measurements, input bytes or Boolean residuals are rounded for this.
The reference and STEP import share OCC; this
is not independent-kernel qualification. The screen enforces `minimum_web_mm`
on shell-stage normal thicknesses and screens the final solid separately.
`part-shell.step` is retained when later features exist. See [history](history.md).

## Local wall requirements

`required_walls` is available for any preview or private task. Each item has
`id`, `shape:["wall", x,y,z, dx,dy,dz, thickness]` and `tolerance_mm`.
The start point must lie in the interior of one trimmed exterior or cavity
face. Supply a nonzero **inward** direction, normal to both delimiting faces.
The target and coordinates accept session expressions; tolerance is fixed,
nonnegative and must leave at least 0.001 mm of target thickness. `repeat`
works as for region gauges. Limit: 16 expanded probes, with at most 2,048
probe × face pairs. Avoid seams, tangencies, edges and crowded clearances.

The worker intersects an extended normal line with a copy of the imported
solid. Require one continuous segment, a consistent midpoint, unique end
supports with opposing normals, material inside and empty space immediately
outside both ends. The line extends 0.0001 mm past the permitted range;
numerical distance allowance is 1e-6 mm. A clipped or interrupted interval
cannot pass. A later port through the probe location therefore fails the
requirement even if the preceding shell was correct. These are **local**
measurements, not a guarantee of minimum thickness everywhere.

## Regression and context

The seeded stress command exercises rotated convex extrusions, conical
transitions, asymmetric planar lofts and bent runs. It compares 64 solids
to independent volume calculations and checks 64 over-thick controls.
These are scripted geometry tests, not autonomous design samples.

Related primary work: Fan et al., *AutoBRep: Autoregressive B-Rep Shape
Generation with Parametric Surfaces* (arXiv:2607.17093), represents native
surface types and parameters. Cheon and Lee, *Learn the Solid, Not the File*
(arXiv:2609.11573), study changes in B-rep representation that preserve
material. Here the checks use oriented supports and material differences
in addition to strict replay of Hexera's own exports. Cao et al., *Robust
and Feature-Preserving Offset Meshing* (arXiv:2412.15564), study sharp
offsets for meshes. This implementation stays in solid B-rep and uses no
mesh dataset.
