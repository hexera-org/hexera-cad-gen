# A measured four-bar in `cad-product`

The [control drive](../examples/control-drive.json) is a **fragment**, not a
standalone product. The offline study joins the prior, unmodified Astra
bellcrank program to the [aileron fixture](../examples/aileron.json) and a
new actuator envelope, flanged spindle, offset dog, two rod pins, strap
pushrod, horn and offset dowel. The other geometry and installation are
authored engineering fixtures. No paid calls occur during this workflow.
The actuator is an ideal rotary input, not a motor simulation. The fixed
case and wing share a rigid ground frame. Mounting hardware, pin retention,
actuator internals, loads and physical transmission through clearance are
not verified. Do not use these studies for flight or production.

With the original private motion pilot directory as `CAMPAIGN`, use fresh
destinations. The drawing digest is pinned; the workflow never invents a
replacement if the submission is missing or changed.

```sh
"$PYTHON" -B -m ops.flight_control "$CAMPAIGN" "$NOMINAL"
"$PYTHON" -B -m ops.flight_control "$CAMPAIGN" "$EDITED" --alternate
"$PYTHON" -B -m ops.flight_control "$CAMPAIGN" "$LONGER_DRIVE" --extended
"$PYTHON" -B -m ops.flight_control "$CAMPAIGN" "$NOMINAL" --replay
```

The resulting `recipe.json` is self-contained. With just the recipe, use
`./data-gen cad-product NEW_DIRECTORY RECIPE.json` and optionally pass
`--dimensions CHANGES.json`. The second configuration sets
`{"horn":38,"span":300,"rod":156,"drive_x":84}`. The input remains ±25°;
the 20–25° absolute output requirement is an acceptance band, **not** the
solver input. A rod length edit must also relocate its mating axes. If
neutral does not close, Hexera rejects rather than moving a bearing for you.
The `--extended` variant changes only `drive_offset` to 34 mm and
`drive_bore` to 3.5 mm radius. This uses the second existing aileron opening
instead of the first, with a longer horn foot and a smaller dowel. It does
not improve the nominal travel ratio. A reduction in isolated angular play
does not establish an improvement in stiffness or joint life.
The independent public regression is `"$PYTHON" -B -m unittest tests.test_fourbar`.

## Supported model

* `motion.kind` is `fourbar`. Partition up to twelve named solids into
  `ground`, `driver`, `coupler`, `rocker`. Each is nonempty; each solid
  occurs exactly once. All axes are parallel to world Z. Input limits in
  degrees must straddle zero within ±90°. Every member must participate
  in a pivot or connect to one via a drive pin. Rigid groups are assumptions,
  not a fastening or degree-of-freedom analysis.
* Declare four `pivots` in that cyclic order: A joins ground to driver,
  B driver to coupler, C coupler to rocker, D rocker to ground. Each specifies
  `shaft`, `xy_mm`, `radial_gap_mm` and `bearings`, a list of triples
  `[member,z_station_mm,minimum_overlap_mm]`. Optional `drive_pins` use the
  same format within one group. Each must join two distinct bearing members
  and have its own axis. The nominal drawing datum locates candidate lands
  within 0.001 mm. Require complete cylindrical walls, coaxial rims within
  0.000001 mm, unique lands and the specified overlap and radial fit.
* Measure the axes on the **reimported compound**, matching parts by volume,
  centroid and centroidal inertia rather than entity numbering. Reject
  ambiguous matches. Recover the same interfaces at both stops. The chosen
  `output.vertex_mm` must be a unique local vertex at least 1 mm off the
  rocker axis when installed. Compare its observed angular displacement at
  each stop with the solver. This is a discrete export check.

## Continuous nominal checks

Rotate B about A. Intersect a circle of radius BC about the moved B with a
circle of radius CD about D. Preserve the signed side of BD from neutral.
The squared length BD is a shifted cosine; both endpoints and every interior
collinear driver/ground pose bound it. Enforce strict triangle inequalities
over the whole command interval. The law of cosines gives a lower bound `s`
on the absolute sine between coupler and rocker. Differentiating closure
bounds the coupler and rocker angular speeds per input radian by
`AB/(BC*s)` and `AB/(CD*s)`. Reject ambiguous output turns. Bound the
driver/coupler sine on 128 cells using each midpoint and the maximum relative
angular speed, not midpoint values alone. Require both acute transmission
angles to clear `minimum_transmission_deg` throughout. This screens toggles
and reversals; it is a conservative floating-point check, not exact arithmetic.

Every configuration has a neutral STEP and two limit STEP assemblies. All
pairs must be disjoint. Same-group separation is invariant. For each other
pair check `minimum_mm` either by fixed Z separation or an adaptive
relative-displacement bound on copies of the neutral installed solids. For
adjacent links use the tighter of summed absolute speeds and relative
rotation about the common joint. The host replays the measurements in
`paths.json`, reconstructs interval coverage, and checks endpoint gaps
against the stop builds. Incomplete coverage cannot pass. `poses` counts
pair evaluations, not unique assembly frames. Clearance is for nominal rigid
motion only. Both STEP construction and readback use OpenCASCADE.

`ops.flight_control` also records a separate `travel.json`. For this specific
open branch it bisects the rod-length residual in a ±45° output bracket at
501 input samples and checks the endpoint angles against the exported STEP.
It estimates isolated reversal travel at each offset pin: with fixed primary
axis, a freely floating pin and total radial clearance `g` in its two holes,
the peak-to-peak angle at mounting radius `r` is `4 asin(g/(2r))`. These are
conditional geometric diagnostics, not a prediction of loaded backlash.
Do not sum them as a complete system error budget.