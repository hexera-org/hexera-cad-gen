# Editable products and curved station layouts

`cad-product NEW_DIRECTORY RECIPE.json` builds one configuration of an
explicitly positioned product. Supply `--dimensions CHANGES.json` for
another configuration in another directory. To re-run a configuration
without replacing it, supply the same inputs and `--replay`. No network
access or inference is needed for these commands.

For the [example](../examples/foil-stations.json), a changes file can be
`{"tip":235,"span":980,"twist":-2}`. The example is a small authored
regression fixture, not a recorded model answer.

* `dimensions` contains up to 48 literal inputs and derived values in total.
  For example, `{"bore":"=shaft+gap","shaft":5,"gap":0.2}` gives a bore
  radius of 5.2. Changing `shaft` to 6 recomputes `bore` as 6.2 everywhere,
  including bounds, gauge shapes and motion. Only literal inputs may be
  overridden. References can point forward, but cycles, unknown variables
  and invalid arithmetic fail even for unused values. The shared recipe
  retains formulas; member histories contain the resolved dimensions.
* `parts` is an
  array. A part requires `name`, `program`, `bounds` and `regions` and
  optionally `count`. At most 24 individual solids after expansion.
  Formulas use the [session expression language](session.md). `station`
  is the zero-based part index within a repeated group. `idx` remains the
  feature pattern index. Both names are reserved. Within a `$count` feature
  repeat, `360*idx/count` can compute the fraction before multiplying to
  keep the angle inside the evaluator's bounds.
* Supply exact part-local bounds or `"profile"` to use the analytic envelope
  of the first Bézier or guided skin feature. Give at least one region gauge
  per member. These are author assertions: the generic compiler does not know
  which interfaces matter. A syntactically valid edit can be ineffective or
  violate a functional brief. Check actual changes and functional interfaces
  independently, as in the vehicle study below.
* Construction accepts the regular feature language plus two compact section
  operations. `['symmetric_foil',x,y,z,depth,chord,ratio]` stands for an
  extrusion in +Z (use JSON double quotes). `foil_stations` takes two to five
  consecutive groups of `z,x,y,chord,ratio,twist_degrees`. The leading edge
  is at `(x,y,z)`. Positive twist rotates the local chord from +X toward +Y.
  Chord is 50–3000 mm, ratio 0.06–0.24, twist within ±45°. Use increasing Z.
  These operations lower to `bezier` and [guided `skin`](skin.md), not
  faceted meshes. At each prescribed section, three tangent-matched cubics
  on each side approximate the symmetric finite-trailing-edge NACA thickness
  polynomial. Handle fits are for normalized sections, not a uniform absolute
  error guarantee across sizes. The trailing edge is flat. Interpolation
  between stations is in control coordinates, not necessarily an exact NACA
  section between the supplied planes. There is no G2 or Class A claim.

The product directory retains the shared source `recipe.json`, applied edits
in `product.json`, and a plain multi-solid `assembly.step`. Each member has a
`model.step` with an embedded, replayed **expanded** history plus a JSON
sidecar. Edit the recipe for cross-part dependencies, not a tessellation or
the STEP text. The assembly export does not contain native CAD mates or the
editable source. The isolated kernel checks count, mass properties and
placement through a second STEP round trip; it checks every pair of member
files for separation and Boolean consistency. Contact, interference and
unresolved results block publication. By default this checks a static layout, not
connectivity, fasteners, tolerances, travel or strength. Replaying rebuilds
and byte-compares the recipe, manifest, assembly and member STEP/sidecar
files; intermediate worker directories are not part of this contract.

## Installed parts and motion

The [aileron](../examples/aileron.json) and [guide carriage](../examples/guide-carriage.json)
are authored regression fixtures, not model generations. The former includes
two bored lugs integral to the fixed section, a separate curved control
surface, and a headed pin with a groove. A retaining clip is **not** supplied.
The latter rotates two locally Z-oriented guide rods into the world X
direction and includes two counterbored mounting holes on the carriage.

* `installation` on a part is optional. Supply `axis`, `angle_deg` and
  `offset_mm`. Rotate about the local origin by the right-hand rule then
  translate in world axes. `station` can drive repeated placements.
  Bounds, features, and regions always stay in the local part file. Verify
  each installed STEP against independently transformed centroid and inertia,
  topology counts, area and volume before the compound export.
* Optional top-level `motion` specifies one rigid group `moving` of one or
  more expanded part names. The complement is fixed. Specify a nonzero
  world `axis`, positive `minimum_mm`, and either `kind: revolute` with a
  world `pivot_mm` and `limits_deg`, or `kind: prismatic` with `limits_mm`.
  Give `[lower,upper]` containing zero, at most 360° total rotation. Up to
  24 moving/fixed pairs. A zero stop is the neutral assembly. Nonzero stops
  in ascending order are exported as `limit-0.step`, `limit-1.step` as
  applicable. All parts must remain separate, even within a rigid group.
* `minimum_mm` applies across moving/fixed pairs, not within a group.
  Each nonzero stop is swept back to neutral, saving measurements in
  `paths.json`. The host reconstructs adaptive interval coverage from gap
  and maximum point travel. With rotations the verifier can instead rotate
  the fixed part by the opposite angle: applying the inverse motion to
  both parts preserves their distance and may reduce the radius bound.
  No approval for missing coverage or exhausted budgets. Stop fits are
  checked again using the actual world placements. Replay byte-checks
  path evidence and all limit assemblies as well as the static artifacts.
* Optional `motion.journals` lists up to eight shaft/bore requirements as
  in the examples. Names identify a fixed shaft and a bearing member;
  `station_mm` is in world coordinates. At least one bearing must move.
  Only intact cardinal-axis lands parallel to travel are supported. For
  rotation, the measured lands must be on the pivot line. For a slide,
  add the larger absolute stroke to the specified float before bounding
  engagement. Two distinct bores on a member may share a shaft, but a
  single measured bearing wall cannot satisfy two journal declarations.
  These radial and axial tolerance checks are local to the lands; they do
  not perturb the entire swept geometry.
* Optional `motion.output` identifies a moving `part` and an unambiguous
  local B-rep `vertex_mm`. Set a world `direction`, signed `displacements_mm`
  (one per nonzero stop) and absolute `tolerance_mm`. The vertex must be
  recovered on the corresponding solid in the exported neutral and limit
  assemblies. This measures actual projected travel at stops only. Prefer
  an actual corner rather than an arbitrary periodic seam.

Example: supply `{"span":300,"down":-20,"up":25,"bore":3.19,"pin":3.01,"end_gap":1.2}`
via `--dimensions` on the aileron. For the slide try
`{"length":144,"spacing":54,"stroke":34,"shaft":6.01,"bore":6.245}`.
These are prescribed motions, not a constraint solver. They do not establish
retention, drive forces, fastening, backlash, or fatigue performance.

### One-shot motion authoring study

Two synthetic briefs, two independent author calls, no corrections. Each
specified the application, fixed interfaces, movement and major dimensions.
The model supplied both complete programs including the outline, motion,
output vertex and journal definitions. No model-selected design replaced a
failed one. The millimetre values below are from the exported assemblies,
not the text of the answers.

| Study | Edit | Signed output, low / high | Pairwise poses | Clearance lower bound (rounded down) |
| --- | --- | ---: | ---: | ---: |
| Aircraft bellcrank | 55 mm reach | −21.969 / +21.125 | 34 | 0.1382 |
| Aircraft bellcrank | 62 mm reach | −24.364 / +23.519 | 34 | 0.1382 |
| Caliper guide bridge | ±7 mm slide | −7 / +7 | 260 | 0.1453 |
| Caliper guide bridge | ±10 mm slide | −10 / +10 | 260 | 0.1218 |

The bellcrank rotates ±20°. Its measured output is an exterior corner, not
the linkage hole center. The bridge study covers guide motion only: no
hydraulics, brake disc, pads or braking analysis. Both cases require
0.1 mm minimum nominal swept clearance and separate local journal checks.
The independent review checks the two functional bores and four millimetres
of surrounding radial stock, pin placement, travel, volume, and the bridge's
open service window. A separate weakened-eye diagnostic passed motion but
failed the stock gauge; it is not one of the four submissions above.

To reproduce from the private campaign directory without spending or
dispatching, pass a fresh review folder, then repeat with `--replay`:

```sh
"$PYTHON" -B -m ops.motion_replay "$CAMPAIGN" "$REVIEW"
"$PYTHON" -B -m ops.motion_replay "$CAMPAIGN" "$REVIEW" --replay
```

## Vehicle component study

Five metered author calls produced three recipes and two scoped corrections.
The briefs specified the component types, overall dimensions and major
interfaces. The model supplied the ordered programs, formulas, intermediate
stations, opening layout and internal details. This tests direct drawing
authoring, **not** unconstrained vehicle architecture invention. Separate
gauges over reimported STEP rejected both initial functional defects even
though all self-authored region checks passed.

* The rectangular wing skeleton uses the chord and span of the 16 by 32 inch
  NACA 0012 benchmark in NASA's *Aeroelasticity Benchmark Assessment*
  (NTRS 20100016316). The internal arrangement is original. The two
  aft lightening holes at X223 and X250 left 3 mm between
  them instead of 4. Reducing two hole radii raised the minimum inter-hole
  web to 5 mm. Check the curved contour by seeking stationary distances on
  reconstructed cubic trims. Repeat at seven ribs and a 695 mm span as well
  as nine ribs and 812.8 mm. The tubes have clearance, not bonded joints.
* A separate swept tooling solid uses four airfoil stations with 110 mm tip
  setback and 42 mm rise. Check the prescribed station coordinates and
  thickness samples against the polynomial after undoing local twist.
  Change span from 900 to 1100 mm, tip chord from 214 to 245 mm and tip
  twist from −3 to −2 degrees. This is **not** the skin of the rectangular
  skeleton. No aerodynamic performance or tooling allowances inferred.
* A front disc study uses the 312 × 25 mm envelope, 50 mm height and 65 mm
  centering diameter of Brembo 09.9772.11. The original bell crowded the
  working track by 1 mm. Replacing one turned feature extended the flat
  track to R103.5. Check the restricted change volume, flange openings,
  radial vane face locations and a 64 × 10 × 8.98 mm unobstructed corridor
  per passage for both 30 and 36 vanes. These gauges check geometry, not
  airflow, thermal behavior, casting draft, braking performance or fitment.

For a local copy of the private metered answers, run the following offline.
Use a new owner-only output directory (created by the first command).

```sh
"$PYTHON" -B -m ops.vehicle_replay "$CAMPAIGN" "$OUTPUT"
"$PYTHON" -B -m ops.vehicle_replay "$CAMPAIGN" "$OUTPUT" --replay
```

`wing` and `disc-original` in this review are **rejected** controls.
`frame`, `master`, `disc` and their `-alt` settings are the subsequent
studies. Model answers, ledgers and generated artifacts stay outside Git.
The separate inference entry point requires explicit stage consent and a
matching cap. There is no paid fallback during replay.