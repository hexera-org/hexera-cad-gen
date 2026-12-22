# Editable cubic Bézier sketches

```sh
./data-gen cad-probe examples/bezier.json --sheet /tmp/bezier.png
./data-gen cad-probe examples/bezierturn.json --sheet /tmp/turned.png
"$PYTHON" -B -m ops.bezier_sweep --seed 71423
```

The [extrusion](../examples/bezier.json) uses an editable shoulder height and
handle length. Its 18 independent scalar equations include the four handles.
Nominal section area is 934 mm²; volume is 5,604 mm³. The [revolution](../examples/bezierturn.json)
changes a crown without changing either bore diameter or overall height.
These are runnable checks, not a catalog of components for the author.

## Encoding

```text
["bezier",     x,y,z,depth,                    N,u,v,code,...]
["bezier3d",   x,y,z,depth,nx,ny,nz,ux,uy,uz, N,u,v,code,...]
["bezierturn", x,y,z,360,                      N,r,h,code,...]
```

Supply one counterclockwise loop. `N` is the integer count of all points,
including handles (5–24). Start with an anchor. Integer code 1 starts a
straight segment. Code 3 starts a cubic and **must** be followed by two
code-0 points, in traversal order. The next anchor ends the segment and
starts another. Wrap to the first anchor; don't duplicate it. Use at least
three anchors and at least one cubic. For example:

```json
["bezier",0,0,0,5,6, 5,0,1, 35,0,1, 35,10,3, 25,25,0, 15,25,0, 5,10,1]
```

The upper edge traverses `(35,10)` to `(5,10)` via two handles. At half
parameter the edge reaches `(20,21.25)`, **not** the control height of 25.
Extrude along positive Z or the normalized `bezier3d` plane normal. The U
hint projects into that plane; V is normal × U. For a full turn use local
radius and height about world Z through the origin given in the header.
The entire curve must stay at least 0.001 mm off the axis. Add, cut or
gauge with these tools. For holes use separate cuts; no embedded loops,
arcs in the same sketch, partial turns, general offsets or NURBS weights.

Use literal coordinates, `$name` or session expressions. For a constrained
feature, keep the loop literal and drive constraint targets instead. Count
every point in the solver budget. `smooth(incoming,anchor,outgoing)` takes
the indices immediately before, at and after an anchor touching a cubic.
It enforces forward tangency (G1), not equal speeds. Between two cubics,
use `midpoint(anchor,incoming,outgoing)` **instead** to match first
derivatives with unit parameter intervals (C1). The arc `radius` equation
does not apply. Other rules act on the indexed points. `fit` can edit
individual free coordinates or constraint targets, not counts or codes.

## Independent final-edge requirements

Add `required_cubics` to a probe, an inspection or private task requirements.
Use four world XYZ triples in order, including the two handles:

```json
[{"id":"rim","shape":["cubic",35,10,5, 25,25,5, 15,25,5, 5,10,5],
  "minimum_radius_mm":9.99}]
```

The shape supports expressions and `repeat` (1–16 expanded targets). The
optional radius is a literal 0.001–10,000 mm, default 0.001. Each target
must match one distinct complete imported B-spline trim in either direction.
Splitting a required edge during a cut is not a match, even if all remaining
fragments have the same underlying support. A revolved section exposes its
seam at positive local X. No direction or edge number is assumed stable.

* Recover four poles from endpoint positions and derivatives scaled by the
  actual parameter span. Check positions and derivatives at 17 fractions
  against that cubic (absolute component tolerance 1e−7), then compare each
  control point to its target within 1e−6 mm. This is sampled correspondence,
  not a proof of arbitrary B-spline degree, knot structure or equivalence.
* Bound curvature over the **reconstructed** polynomial. On each interval,
  project velocity controls onto a common unit axis to bound speed below.
  Bound `|velocity × acceleration|` above by the largest cross product of
  their respective controls. Subdivide until the radius floor is established,
  a violating endpoint is found, or the work limit returns `unverified`.
  Leave clearance at the requested floor. This is a floating-point screen
  for the curve, not for the adjoining faces or a particular milling cutter.
* Standalone solids automatically check all rims or seams, face count,
  topology, volume, centroid, area and directional bounds. For composites,
  request important surviving edges explicitly. `beziers` describes each
  tool before combination. `facts` describes the imported part. The pinned
  importer calls a linear extrusion side `Unknown` and a revolved curved
  side `Surface of Revolution`. Kernel edge lengths are estimates; they
  are not used to certify a match.

## How the construction is screened

The constructor uses native OCC Bézier edges, not an interpolating spline
or a polyline. Chords and end handles must be at least 0.001 mm and one
handle must deviate at least that far from the chord line. Subdivision
certifies strictly positive projected velocity and bounds curvature on
each piece. This rejects cusps without relying on sampling. Check pairs of
pieces, including siblings from one cubic, by separating their control hulls.
Non-neighbors need 0.001 mm separation; neighbors may share only their
endpoint. Unresolved cases are rejected. These conservative tests can
reject valid curves, especially near tangency or a tight reversal.

Point classification splits at vertical extrema and inverts each monotone
interval for half-open ray parity. Chord-frame slope bounds give conservative
margins, **not** Euclidean distances. The analytical checks also probe both
sides of curve normals. Green's theorem gives section area and first moments;
revolution uses radial weighting. Polynomial extrema give directional bounds.
Gaussian quadrature with a convergence check gives perimeter and lateral
area. Reported peak curvatures use numerical stationary roots, independently
of the subdivision-based rejection tests. No claim of exact arithmetic,
exhaustive wall inspection or independent-kernel verification is made.

## Reproducing the controls

`ops.bezier_sweep` uses 48 oblique extrusions and 16 turns per seed. Each
case checks the STEP against separate integration in Bernstein form, tests
radius floors 2% below and above the estimated minimum on the imported
trim, and tries a collapsed handle, interior cusp and transverse loop.
Seeds `71423`, `25621`, `13739`, `32897` and `92821` exercise 1,920 checks
on 320 source profiles, **not** 1,920 distinct designs.

To try measured repair on the extrusion, start the example with constraint
4 set to `["v",3,14]` instead of `["v",3,22]`. Add the material gauge
`["box",36,18,1,0.5,0.5,4]` as `land` alongside the existing base and corner
gauges. In a session use `fit` with all three gauges and the variable
`{"id":"outline","constraint":4,"slot":2,"choices":[15,17,22]}`.
With `handle` in `[10,11]` and `shoulder` in `[12,13]`, the measured repair
selected 22 and passed all four settings. The original nominal shape is
recovered; that is a repair, not a new design.

## Research context

* Casey et al., *Aligning Constraint Generation with Design Intent in
  Parametric CAD*, ICCV 2025, arXiv:2504.13178: edit behavior and solver
  feedback matter beyond the initial outline.
* Rote, *Curve Intersection by the Subdivision-Supercomposition Method*,
  ACS-TR-361503-01: subdivision and geometric filtering for hard contacts.
  Here the objective is conservative rejection, not root enumeration.
* Yu, Li and Ji, *On Self-Intersections of Cubic Bézier Curves*, Mathematics
  12(6), 2024, DOI 10.3390/math12060882: algebraic alternative for a single
  cubic. Here the same separation test covers self- and inter-edge contacts.
* Gai et al., *A reliable method for finding intersections of 2D NURBS
  curves*, Results in Applied Mathematics 30, 2026, DOI
  10.1016/j.rinam.2026.100707: geometric and derivative-based tests for
  isolating intersections. This implementation does not solve general NURBS.
* Tian et al., *Improved Derivative Bound Estimations of Rational Bézier
  Curves*, Computer-Aided Design and Applications 22(1), 2025,
  DOI 10.14733/cadaps.2025.1-11: piecewise derivative bounds. The present
  screens use simpler non-rational velocity and acceleration polygons.