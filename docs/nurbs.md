# Editable rational profiles and ruled surfaces

```sh
./data-gen cad-probe examples/nurbs.json --sheet /tmp/ellipse.png
./data-gen cad-probe examples/nurbs-profile.json --sheet /tmp/profile.png
"$PYTHON" -B -m ops.nurbs_sweep --seed 81737
```

The [transition](../examples/nurbs.json) has three parallel elliptical
sections. Its nominal middle section has semiaxes 12 and 8 mm, area 96π
mm² and center (2,0,18) mm. The waist and horizontal offset are editable.
The [cubic extrusion](../examples/nurbs-profile.json) changes a knot and
a weight without moving any control points. These are examples, not
component families offered to the agent.

## Shape language

```text
["nurbs",x,y,z,nx,ny,nz,ux,uy,uz,P,N,K,
 <N-P interior knots, including repeats>,
 <N weights>,
 h0,u0,v0,...,uN-1,vN-1, ... K rows in all]
```

The [loft frame](lofts.md#shape-array) defines the origin, axis and U hint.
`P` is integer degree 2 or 3; `N` counts P+2 through 16 control points per
row, excluding the implied copy of point zero. `K` counts 1–4 rows. The
whole array must fit 86 items. Use as an add, cut or region gauge. Not
supported as shell stock or as a constraint-solver sketch.

* With one row, `h0` is extrusion depth from local height zero. With more
  rows each height is an absolute local coordinate; adjacent rows are at
  least 0.001 mm apart and increasing. The loft connects matching points
  by straight rulings. It does not interpolate longitudinal tangents like
  [skin](skin.md). Creases at stations and at repeated knots are possible.
* One knot vector and weight list apply to **every** row. Both endpoints
  are clamped, with P+1 zeros and P+1 ones supplied automatically. Provide
  at least two distinct interior knots, in nondecreasing order. No interior
  multiplicity may exceed P; distinct knots, including endpoints, must be
  separated by at least 0.0001. The seam is closed, not periodic. Do not
  repeat the initial point or weight explicitly.
* Each weight is in [0.25,4], and the largest may be at most four times
  the smallest. Scaling all weights together preserves geometry. A quadratic
  quarter ellipse uses `(a,0),(a,b),(0,b)` with weights `1,cos(45°),1`.
  The four quarters in the example share endpoints at double internal knots.
  General weights need not produce a conic. Session formulas and `fit` can
  drive weights, knot values, heights and coordinates; `fit` cannot change
  P, N or K. Changing knot multiplicities can change topology.
* Each section must travel counterclockwise once and be star-shaped about
  the mean of its extracted span endpoints. The continuous screen also
  checks intermediate sections. A common positive denominator across rows
  makes the 3D map linear in height. The angular derivative has the sign
  of the cross product of the relative homogeneous numerator and its
  derivative. Subdivision bounds that product and checks open half-planes
  and sector orientation. Ambiguous, folded or overly steep spans are
  rejected. This is conservative; not all valid NURBS are supported.

## STEP construction and inspection

Knot insertion in homogeneous coordinates gives rational Bézier spans
without fitting a polyline. Bisect every cubic span and quadratics with
N ≤ 5 once more to improve fixed-order area accuracy without shape-dependent
topology switches. OCC receives clamped rational B-spline edges and tensor
surfaces of degree (P,1). Editing and replay use the original unsplit
source; a generic STEP reader sees the individual spans.

The model integrates section areas and first moments by Green's theorem
with converged quadrature in the curve parameter. Area and first moments
vary at most quadratically and cubically along a ruling, respectively, so
Simpson's rule integrates the axial dependence. Bounds use actual endpoint
witnesses and positive-weight control hulls, with homogeneous subdivision.
Membership uses a half-open angular lookup and a rational ray crossing.
The scaled gap is not a Euclidean distance.

Standalone inspection matches trims by their endpoints, then checks nine
positions and normalized tangents per edge. Each side gets the same 5×5
position grid, nine interior normal and curvature checks and separate STEP
derivative area integration as [guided skins](skin.md). Original source
weights are not inferred from the samples. The importer and constructor
both use OCC. After Booleans, use final-part gauges and `required_sections`
rather than assuming the original patches survive.

## Minimum principal radius

`"minimum_panel_radius_mm":4` in an inspection, probe or private task asks
for a minimum absolute principal radius on every side panel of one standalone
`nurbs` solid. This literal must be 0.001–10,000 mm. The check is on the
prescribed rational geometry, **not** just the sampled STEP curvatures.
Unsupported bodies and unresolved bounds return `unverified`.

For a ruled patch S=X/W, W depends only on u. Write A=W²Sᵤ, B=WSᵥ,
C=A×B and D=C·C. These are polynomials. The second fundamental form has
zero vv component. With Q=W C·Aᵥ and
T=W²(B·B)(C·Aᵤ)−2(A·B)Q, twice the mean curvature is T/D^(3/2) and
Gaussian curvature is −Q²/D². For requested radius R, bound
`R |T| / D^(3/2) + (R Q / D)²` below one. This limits the larger absolute
principal curvature to 1/R. Use Bernstein coefficients for lower and upper
bounds, subdivide ambiguous cells and check actual corners for violations.
The implementation caps depth at 32 and total cell visits at 8,192. Leave
clearance around equality. Floating-point estimates do not constitute
formal interval arithmetic. This check cannot certify joins, global cutter
access, minimum wall thickness or a manufacturing process.

## Controls and research context

Each seed tests 64 rotated solids, 64 radius controls and 64 folded companions.
The independent evaluator uses the Cox–de Boor recurrence on the unsplit
input, not the extraction code. The quadratic cases also compare against
closed-form ellipse areas. Seeds: 81737, 42137, 42719, 16223 and 60793.

* Borden, Scott, Evans and Hughes, *Isogeometric finite element data
  structures based on Bézier extraction of NURBS*, DOI 10.1002/nme.2968:
  knot refinement and local extraction. Only geometry is used here.
* Lanlan Yan, *Evaluation Algorithms for Parametric Curves and Surfaces*,
  Mathematics 13(14), 2025, DOI 10.3390/math13142248: local rational patch
  evaluation. The implementation uses quotient derivatives, not the paper's
  general corner-cutting algorithm.
* Tian et al., *An Improvement on the Upper Bounds of the Partial Derivatives
  of NURBS Surfaces*, Mathematics 8(8), 2020, DOI 10.3390/math8081382:
  derivative bounds. The principal-radius test above specializes to ruled
  patches and is not a general NURBS derivative-bound implementation.
* Gravesen and Nørtoft, *Global Fulfilment of Curvature Constraints for
  Surfaces*, DOI 10.1016/j.cad.2021.103139: Bernstein positivity as an
  alternative to a sampling grid. Here the sign of Gaussian curvature on
  ruled patches lets us use the single radius inequality above.
* Usama et al., *NURBGen*, preprint arXiv:2511.06194: structured NURBS
  parameters for CAD authoring. No pretrained generator, examples or
  training data from that work are needed to run these controls.