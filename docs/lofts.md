# Ruled polygon lofts

For curved sections and smooth longitudinal guides, use [skin](skin.md)
instead. `loft` remains polygonal and piecewise ruled.

`loft` connects two to five parallel polygon sections. Each vertex has a
specified partner at the next height. The section may translate, change
aspect ratio, skew or twist. Use the same array as an additive feature,
subtractive tool, region gauge or literal edit window.

```sh
./data-gen cad-probe examples/loft.json --sheet /tmp/loft.png
"$PYTHON" -B -m ops.loft_sweep --seed 52813
```

The [example](../examples/loft.json) keeps its end profiles fixed and edits
the intermediate height and inset. At nominal dimensions the three section
areas are 1,280, 720 and 414 mm², and the two span volumes are 20,720 and
15,120 mm³. `lofts` describes tools before combination; `facts` describes
the imported result. To inspect the side faces use `faces:{"kind":"BSpline surface"}`.

## Shape array

```text
["loft", x,y,z, nx,ny,nz, ux,uy,uz, N,
 h0, u1,v1, ..., uN,vN,
 h1, u1,v1, ..., uN,vN, ...]
```

The origin is `(x,y,z)`. Normalize N-axis `(nx,ny,nz)` and project the
U hint `(ux,uy,uz)` into its normal plane, then normalize; V = axis × U.
Each world point is origin + h·axis + u·U + v·V. Heights are absolute local
coordinates, increasing by at least 0.001 mm. `N` is the integer vertex
count (3–12), identical at every station. Keep the entire array within 86
items. Close implicitly, counterclockwise as viewed from the positive axis.
Use literals, `$name` or session expressions. No sketch solver is involved.
On unfinished parts `fit` can vary individual slots; the first height is
slot 11 and subsequent stations begin `1+2N` slots apart.

Each section must remain strictly convex, **including between stations**.
The orientation of one moving edge against another moving vertex is a
quadratic in interpolation fraction. Check both endpoints and any interior
minimum against 0.001 mm times the larger end edge length. This conservative
clearance rule can reject valid near-degenerate inputs. For instance, scaling
a loop by −3 around its center preserves endpoint winding, but all rails
meet a quarter of the way along the span. Checking the midpoint alone misses
this. Changing a loop's starting vertex intentionally changes correspondence.

## Construction and checks

* Construct each ruled panel as a bilinear Bézier surface from the two
  specified edge pairs. Sew with flat caps into one shell. There is no
  automatic corner reordering, triangulation or smoothing across stations.
* Evaluate membership by intersecting the interpolated section's directed
  edge half-planes and the two end limits. Internal stations are not caps.
  This is a membership predicate, not a Euclidean signed distance field.
* Section area is quadratic and its first moments are at most cubic along
  a span. Simpson integration yields volume and centroid. Bounds come from
  station vertices because bilinear patches lie in their corners' convex
  hull. Panel area uses tensor Gauss quadrature with a convergence check.
* For a standalone loft, match every imported vertex to a station corner,
  require two caps and one face per panel, and check each area, cap direction,
  corner set, a 5×5 surface grid and five interior trim points per panel.
  Compare volume, centroid, bounds, total area and shell topology as well.
  A subsequent Boolean may split or remove panels. In that case the full
  correspondence check applies only to standalone solids; use gauges and
  independent section requirements on the final material.
* The [wall screen](quality.md) includes imported spline faces for lofted
  parts. It is sampled, as are surface and membership probes. The kernel is
  shared between construction and STEP import. No arbitrary guide curves,
  curved profiles, branching, dissimilar vertex counts, concavities or
  embedded holes are supported by this primitive. Use a cut for a passage.

## Plane-section requirements for any design

`required_sections` accepts 1–8 objects after repetition in a preview or
private task. Unlike `sections`, it evaluates measured faces, not pixels.
This example checks a transverse annulus and two longitudinal strips:

```json
{"bounds":[-5,-5,0,5,5,10],"values":{},"program":[
  {"id":"tube","op":"add","shape":["ring_z",0,0,0,10,2,5]}
],"required_sections":[
  {"id":"bore","shape":["station",0,0,5,0,0,1,65.97344572538566,1,1],"area_tolerance_mm2":0.001,"center_tolerance_mm":0.001},
  {"id":"rails","shape":["station",0,0,5,0,1,0,60,2,0],"area_tolerance_mm2":0.001,"center_tolerance_mm":0.001}
]}
```

The shape fields are `station`, desired centroid XYZ, nonzero plane normal
XYZ, total material area in mm², face count (1–32) and total interior wire
count (0–64). The plane passes through the desired centroid. Area follows
the ordinary scalar limit of 10,000. Tolerances are fixed nonnegative
numbers; area tolerance must be less than the target. Numerical allowances
are 1e-7 mm² and 1e-6 mm. The area-weighted centroid must also be on the
plane. `components` counts separate intersection faces; avoid tangent or
coplanar cuts and ambiguous contacts. A matching centroid and area do not
uniquely specify a shape. Keep material and void requirements as well.

## Validation and context

`ops.loft_sweep` compares 64 seeded rotations and shape changes against
two-point Gauss integration of triangle fans, then challenges each valid
case with an interior collapse. These are kernel regression controls, not
evidence of autonomous performance. Related primary work:

* *SfmCAD* (CVPR 2024), section 4, equation 6: interpolation between two
  sketches for reconstruction. Here the inputs are explicit ordered vertices.
* Karadeniz et al., *MiCADangelo* (arXiv:2510.23429): multiplane sections for
  reconstruction. Here sections test finished solids, not input scans.
* Pyatov et al., *CADFS* (arXiv:2605.01925): broader feature vocabularies in
  executable CAD histories. No dataset, trained model or reference geometry
  from that work is used by this implementation.