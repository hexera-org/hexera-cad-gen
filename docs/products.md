# Editable products and curved station layouts

`cad-product NEW_DIRECTORY RECIPE.json` builds one configuration of an
explicitly positioned product. Supply `--dimensions CHANGES.json` for
another configuration in another directory. To re-run a configuration
without replacing it, supply the same inputs and `--replay`. No network
access or inference is needed for these commands.

For the [example](../examples/foil-stations.json), a changes file can be
`{"tip":235,"span":980,"twist":-2}`. The example is a small authored
regression fixture, not a recorded model answer.

* `dimensions` is a dictionary of up to 48 scalar inputs. `parts` is an
  array. A part requires `name`, `program`, `bounds` and `regions` and
  optionally `count`. At most 24 individual solids after expansion.
  Formulas use the [session expression language](session.md). `station`
  is the zero-based part index within a repeated group. `idx` remains the
  feature pattern index. Both names are reserved. Within a `$count` feature
  repeat, `360*idx/count` can compute the fraction before multiplying to
  keep the angle inside the evaluator's bounds.
* Supply exact world bounds or `"profile"` to use the analytic envelope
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
unresolved results block publication. This checks a static layout, not
connectivity, fasteners, tolerances, travel or strength. Replaying rebuilds
and byte-compares the recipe, manifest, assembly and member STEP/sidecar
files; intermediate worker directories are not part of this contract.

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