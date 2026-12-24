# Mounting interfaces and two-ended service checks

This offline study revisits the ten rotor and ten housing submissions from
the [scale screen](scale.md). It does not change those scores or call a model.
Every submission, including failures, is evaluated at the same nominal and
edited sizes and a third in-range setting. Housing stress settings use a
20 mm journal radius and seven bolts. Rotors use the first count in 36, 24,
35 not already tested on that recipe. A third setting is not a new design.

## How to reproduce

Use the private scale campaign and two **new**, external output directories.
Run from a configured checkout. Set `SCREEN_ID` to the `screen_id` printed
by the first command. Keep the original ID for verification.

```sh
"$PYTHON" -B -m ops.mount_screen "$CAMPAIGN" "$MOUNTS"
"$PYTHON" -B -m ops.mount_screen "$CAMPAIGN" "$MOUNTS" --replay
"$PYTHON" -B -m ops.cartridge_service "$MOUNTS" "$SERVICE" --expected "$SCREEN_ID"
"$PYTHON" -B -m ops.cartridge_service "$MOUNTS" "$SERVICE" --expected "$SCREEN_ID" --replay
```

The first stage validates the original response ledger and plan, then uses the
current compiler, including derived dimensions. `paired` requires two passes;
`all_three` also requires the stress setting. Replaying rebuilds and compares
products and measurements; missing builds are evaluated again in scratch space.
The second stage pins the first stage's report and checks each passing housing
setting. Skipped settings are reported separately. Its replay repeats the actual
STEP measurements and compares every saved path sample. A replay match says
that evidence was reproduced, not that every design passed.

## Interface requirements

`data_gen.cad.flange.Pattern` describes a straight Z-axis register at the
origin and a bolt circle starting at +X. The measurement worker counts inner
wires on a single planar end face before creating gauges. Every opening there
must correspond to an intact inward cylindrical wall. Both rims must match an
expected center and axial extent. Each land is consumed exactly once. Extra,
missing, interrupted or shifted fastener bores cannot replace a required one.
The matcher does not claim to detect every internal feature off that face.

* The rotor must have one part. Its literal name is reported separately and
  does not override geometry. In addition to tracks, channels and vane checks,
  require the complete R32.5–68 mounting annulus at Z42–50 excluding exactly
  five R8 bolt holes on R56, and the R66 center cavity clear below it. The
  register must have the full cylindrical land; a chamfer into it fails.
* The cartridge requires a plain sleeve, the original register, volume and fit
  requirements, 4 mm annular stock around each R3.5 fastener hole on R38, and
  an R7.5 approach from Z16 to the Z−8 seat. Only an optional complete, uniform
  interleaved circle of through reliefs R5–8 is accepted on the mounting face.
  A concentric recess on the opposite side does not count as another mounting
  hole. The journal screen uses independent ±0.015 mm shaft/bore radius errors,
  0.005 mm relative transverse offset and ±0.5 mm axial float; require at least
  32 mm engagement and radial clearance within 0.16–0.24 mm.

## Service paths

`data_gen.cad.service` derives two start offsets from measured extrema. Each
starts with 2 mm of axial space between the two bounding boxes in this study.
The existing insertion solver tests a straight, rigid translation to the
installed pose. The reverse motion is the extraction path. A path is only
clear if the host verifies continuous interval coverage, not just the stops.
The nominal clearance target is 0.135 mm, leaving 0.1 mm after subtracting a
**specified** 0.035 mm combined adverse boundary displacement. That allowance
is an assumption along the entire path, not a measurement of as-built form,
runout or assembly error. Axial float is a separate installed overlap check.
No surrounding structure, tools beyond the stated gauge, preload, retention,
force, elastic deformation, or safety qualification is implied.