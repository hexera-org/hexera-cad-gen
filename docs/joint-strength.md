# Thread strength and settlement — HOLD

An offline rejection screen for the synthetic threads in the [clamp study](clamp.md).
Not a hardware specification, a tightening procedure, or a prediction of service
life. A pass means **one common target interval** exists across the modeled
load cases. It is not permission to build or operate the assembly.

## Reproduce a high-load design

Use a configured checkout, a new directory per design and owner-only permissions.
The example is an engineering revision, not an Astra submission.

```sh
umask 077
./data-gen cad-coupling /tmp/deep examples/strength-drive.json \
  --flange examples/strength-flange.json --clamp examples/clamp-screen.json \
  --strength examples/joint-strength.json --deep-stack
./data-gen cad-coupling /tmp/extended examples/strength-drive.json \
  --flange examples/strength-flange.json --clamp examples/clamp-screen.json \
  --strength examples/joint-adverse.json --deep-stack --extended-grip
```

Repeat with `--replay`. Read `summary.json` for both heights. Each
`threaded/{nominal,short}-installed/` holds `assembly.step`, `installation.json`
and `clamp.json`. Its `strength` field contains the intersection and each model.
The `sensitivity` field outside `strength` is still only the original bolt-circle
friction sweep. A blocked result returns exit 1 even on a matching replay.
Omitting `--strength` preserves the earlier clamp behavior. The original
`--repair-clamp` search cannot be combined with this screen.

| Configuration | Screw length | Nut height | Bearing pieces per screw | Plate ID |
|---|---:|---:|---|---|
| Original | 20 | 3.2 | two 0.8 washers | shaft + 4 |
| Deep | 22 | 5.2 | two 0.8 washers | shaft + 4 |
| Extended | 30 | 5.5 | two 4.8 solid spacers | 30 |

All dimensions in mm. The extended variant requires the 18 mm shaft, 50 mm
bolt circle, six holes, 66 mm flange OD and 13.5 mm combined plate thickness.
It adds 8 mm of grip relative to the deep case, changes the contact annulus
and moves **both** socket approach planes. The hub barrel is unchanged. The
larger center opening is not a locating register. External package fit,
spacer bending and plate strength are not established. All threaded parts are
custom, not ISO M4 components. Existing projection, seat, interlock, drive and
tool checks remain in force. The campaign also repeats the additional 0.05 mm
keeper lost-motion challenge; the local CLI uses its ordinary keeper gate.

## What the calculations mean

The two example policies are explicit synthetic inputs, not measured values.
Base moduli: 200 GPa bolt and bearing pieces, 70 GPa plates. Assumed bolt and
nut shear limits: 170 and 150 MPa. Projected thread flank limit: 300 MPa.
Assume 2 µm settlement and peak-to-mean thread loading of 1.5. The adverse
case uses 3 µm and 1.875 together. No load, friction or acceptance limit is
relaxed to obtain a repair.

* The installed STEP reader checks the lead and four spline quarters on each
  member at every station. Recheck the scan span, sample count, residual and
  pull/reverse witnesses. Recover grip and nut height from the matching stack.
  Refuse mixed hardware tuples. Do not infer strength from a STEP filename.
  The two new deep stacks recover lead by scalar azimuth differences along
  each sampled rail, summed in order. A vectorized angle evaluation differed
  by one floating-point unit on identical STEP bytes in an initial replay.
  No measurement rounding or replay tolerance was introduced. Original
  20 mm and cartridge pairs keep their earlier reader for historical replay.
* Reduce the screw crest radius to `R` and increase the internal crest radius
  to `r` using profile error plus 0.015 mm per member. Credit engagement `L`
  equal to nut height minus 0.04 mm height error and one pitch total end loss.
  For this trapezoidal radial wave only, the material fraction at the opposing
  crest is `f = 1/4 + (R-r)/(2*depth)`. The two idealized cylindrical stripping
  areas are `2πrfL` and `2πRfL`. The axial projection of one loaded flank per
  turn contributes `π(R²-r²)L/pitch`. Multiply each area by its assumed limit
  and divide by the peak factor. These are section proxies, not validated
  thread stripping formulas or a contact simulation.
* Add bolt compliances `length/(E*area)` for the plain shank and root section
  to the nut midpoint. For the clamped members use two bearing pieces in series
  with the plates. Model plate compression once under the smallest seat and
  once under the smallest washer/spacer land. These are two scenarios, not a
  proof that actual stiffness lies between them.
* For spring constants `kb` and `km`, the bolt takes fraction `C=kb/(kb+km)`
  of the factored per-bolt opening load `F`; the stack unloads by `(1-C)F`.
  Settlement `s` removes `s*kb*km/(kb+km)` of preload **in addition to** the
  existing fractional loss. It is not credited on the upper-load side. With
  tangential demand `Q`, friction `µ`, retained fraction `a` and scatter `b`,
  require `a*target >= (1-C)F + Q/µ + settlement_loss` and
  `(1+b)*target + C*F <= minimum_section_capacity`.
* Intersect these intervals with the original conservative root and seat
  windows for both the bolt-circle and uniform-face friction arms. A negative
  width is a rejection. Separation and settlement budgets are per scenario at
  that scenario's ceiling, not guaranteed operating values.

## Private campaign replay

Use the original flange review as `SOURCE` and the prior study workspace
containing `screen`, `revise`, `barrel` and `stress.json` as `PREVIOUS`.
Choose separate new external paths for the three builds. Supply the first run's
`study_id` as `STRENGTH_ID`. Append `--replay` to each build to regenerate
and compare. No provider calls are made.

```sh
"$PYTHON" -B -m ops.strength_study "$SOURCE" "$PREVIOUS" "$STRENGTH"
"$PYTHON" -B -m ops.grip_study "$SOURCE" "$PREVIOUS" "$STRENGTH" "$GRIP" --expected "$STRENGTH_ID"
"$PYTHON" -B -m ops.grip_study "$SOURCE" "$PREVIOUS" "$STRENGTH" "$LIGHT" --expected "$STRENGTH_ID" --light
"$PYTHON" -B -m ops.strength_review "$STRENGTH" "$GRIP" "$LIGHT" --expected "$STRENGTH_ID" "$GRIP_ID" "$LIGHT_ID"
```

The input is the previously selected **engineering** set, not 16 unmodified
model answers. Only 4/16 pairs retain a window under the new base assumptions.
The first study tries the deeper stack on each rejected pair and also enlarges
both flange faces to 66 mm on the highest load. It records isolated sensitivities
to settlement and thread-load concentration. The second study evaluates the
combined adverse case and tests the extended fixture only on high-load misses.
The `--light` run keeps the smaller flange and replaces the original shallow
nut stack on the 2.4 N m misses. Use a separate directory for each run. Pass
their recorded IDs to the final read-only review. It requires all three source
identities, checks the selected evidence, and intersects the base and adverse
windows across both heights **on the same geometry**. Its JSON goes to stdout.

The final review also reimports each threaded compound in a separate worker.
At fixed bearing planes, a relative nut rotation of `a` turns consumes at most
`4*depth*abs(a)` of radial clearance on this waveform. With nominal relief
0.08 mm and depth 0.30 mm the ideal first contact is 24° in either direction
(0.0467 mm equivalent axial travel). Allow twice the spline profile error and
another 0.001 mm radial margin on either side. After verifying the installed
surfaces, probe a point at mid-engagement on each closing flank: it must be
outside both bodies at the lower angle and inside both at the upper angle.
The lower bound uses the global profile slope, not just the point test.
This is a nominal rigid take-up bracket, **not** a tightening angle. Exported
STEP files show the clearance pose, not a deformed or preloaded assembly.

For the 14 N m example, the 22 mm screw and deeper nut alone gave a negative
72.59 N window on the 62 mm flange. Increasing OD to 66 mm gave +11.29 N.
Adding 1 µm of settlement alone changed that to −110.32 N, increasing the
peak factor alone gave −147.52 N and combining both gave −269.13 N. The
extended-grip example recovered +24.58 N under the combined assumptions.
These widths are per bolt and are not installation tolerances. They are too
sensitive to justify a release without empirical bounds on the inputs.

Real material allowables, tightening torsion, embedding and load sharing,
local yielding, plate deformation, eccentricity, fatigue, wear, vibration,
thermal effects and manufacturing variation still need independent qualification.