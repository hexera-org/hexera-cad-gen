# Quasi-static four-bar load screen

This offline experiment reuses the ten [scale](scale.md) drive submissions.
It does not call a model, repair an answer, change an earlier score or qualify
a part. The primary load plan was fixed in `8e62337` before screening. It is a
retrospective test of known geometries, not a blind prediction of production yield.

## Reproduction

Use a configured checkout, the original private campaign, its independently
recorded summary digest `SCALE_ID`, and new external output directories.

```sh
"$PYTHON" -B -m ops.drive_loads "$CAMPAIGN" "$BASE" --expected "$SCALE_ID"
"$PYTHON" -B -m ops.drive_loads "$CAMPAIGN" "$FINE" --expected "$SCALE_ID" --refined
"$PYTHON" -B -m ops.drive_loads "$CAMPAIGN" "$NEAR" --expected "$SCALE_ID" --refined --near-pivot
"$PYTHON" -B -m ops.load_diagnostics "$BASE" "$FINE" "$DIAG" --base-id "$BASE_ID" --refined-id "$FINE_ID"
```

Use the `study_id` outputs from the first two commands as `BASE_ID` and
`FINE_ID`. Add `--replay` to each command with its original inputs to remeasure
the sections, recompute the results and compare stored evidence. A drive that
failed an original geometry gate cannot get structural credit. A measurement
error stops the study; it is not a structural failure. Settings without a valid
product remain in the ten-submission denominator. Results are keyed from zero.

## Input assumptions

* Apply a reversing tangential force of magnitude 25, 50, 100 or 200 N at the
  measured horn attachment, not at an arbitrary outline vertex. React it by a
  pure drive couple at A. A and D are ideal fixed pivots. Ignore gravity, friction,
  inertia, clearance take-up, out-of-plane loads and the actuation interface.
* Synthetic uniform plates: E = 70,000 MPa, normal limit 240 MPa, bearing
  limit 120 MPa, density 2.7 g/cm³. Pins: single-shear limit 150 MPa, density
  7.8 g/cm³. These are illustrative data, not values verified for a real alloy.
  Apply a 1.5 factor to demands for every acceptance check. Moving mass excludes
  all members in the ground group, including any assigned ground pins.
* The primary grid covers both stops and neutral, 101 angles for these ±25°
  drives. Measure 17 equally spaced transverse sections on each of the lever,
  rod, driven horn arm and output arm. Exclude 6 mm at each bore center. The
  refined grid uses 401 angles and 65 cuts per branch. The separate near-pivot
  sensitivity changes the exclusion to 5.5 mm. Neither grid bounds all geometry
  between cuts. The 6 mm exclusion is not a validated stress-free end zone.

## Calculations

The host binds product, member, assembly and motion hashes to the campaign,
recovers the joint centers and bearing lands from the original STEP measurements
and repeats the closure analysis. Fresh sandboxed STEP cuts provide section
centroids, area, widths and both centroidal moments. Rectangular web identities
and the earlier three midpoint measurements are cross-checks. Unsupported
multi-piece or inconsistent cuts stop the run.

For unit vector `e` from B to C, force `F` at output O and scalar planar cross
product `×`, rod tension is `((O-D) × F) / ((C-D) × e)`. The balancing torque
is `−T (B−A) × e`. A finite-difference virtual-work check compares it with
the independent derivative of output-hole position. The rod is an ideal
two-force link. The horn is screened as two branches, not as a general plate.
Combine axial and bending stress at both edges of each measured section,
including the centroid offset from the force line. The web compliance estimate
integrates `N²/(EA) + M²/(EI)` for a unit load over only the sampled spans;
it is not the total output deflection and is not an acceptance gate.

Use the smaller of the two minimum sampled rod inertias in a uniform pin-ended
Euler surrogate `π²EI/L²`, applied to compression only. Use mean single-plane
pin shear and mean projected pressure on each of the eight measured pivot
lands. The output attachment has no supplied mating pin. Ratios are linear in
the applied force. The reported threshold is the reciprocal of the highest
factored unit-load ratio, not a safe operating limit.

For the upright parallelograms only, diagnostics independently recover the
peak ratios from both stop angles. With output offset/arm length `k`, arm
forces are proportional to `k tan θ` and `k`, rod load to `k sec θ`, and
the squared reaction at D is `1 + k²(1 + tan² θ) − 2k tan θ` for unit load.
These give endpoint maxima over the stated interval for each measured cut,
not a guarantee about unsampled cuts. Near-tied critical modes are grouped.

For 100 and 200 N, solve `σ = |N|/(tw) + 6|M|/(tw²)` for width `w` at fixed
thickness `t`, centroid and load path. This is a per-cut normal stress target,
not a geometry edit. Rebuilding a design would require fresh packaging, fit,
motion and load checks. No local notch or hole stress concentration, pin bending,
tear-out, bearing contact distribution, joint compliance, fatigue, mounting
strength, retention, finite-element analysis or airworthiness assessment is included.