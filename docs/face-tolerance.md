# Tolerance-sized face drive

**HOLD — engineering screen only.** This is an opt-in revision of the
[positive drive](face-drive.md), not a score change or a tightening specification.
It allows motion up to a mechanical stop and takes no friction credit for torque.

## Use

From the checkout with the configured runtime and a fresh output directory:

```sh
umask 077
./data-gen cad-coupling /tmp/drive-25 examples/strength-drive.json \
  --flange examples/strength-flange.json --clamp examples/low-friction.json \
  --strength examples/joint-adverse.json --deep-stack --extended-grip \
  --face-drive --relieved-rings --size-lugs-25um
```

Repeat with `--replay` to rebuild. The search never enlarges a local job's
specified OD. If no candidate passes the bounded grid, the command fails before
publishing a design. Inspect `summary.json` for the selection, free-plate sweep
and both settings. Under `threaded/nominal-installed` and `threaded/short-installed`,
`assembly.step` is the unloaded compound and `clamp.json` includes `combined_25um`.
The friction-only failures remain in the record. The plate drawing is in the
corresponding smooth stack directory, with the measured blind depth and diameters.

## Search and independent checks

At fixed bolt circle, hole count, plate and flange thickness, try 1,848 profiles:
eight lug radii (3–4.75 mm in 0.25 mm steps), 21 radial insets (−3 to +2 mm in
0.25 mm steps; negative moves outward) and 11 radial gaps (40–50 µm). Projection
is fixed at 3.4 mm, pocket depth at 3.8 mm. The earlier 5 µm radius error per
member and 50 µm axial errors remain. Lug angles stay midway between bolt holes.

Reject candidates that fail any previous strength, web, floor, bolt-clearance
or reversal gate at **25 µm** relative position error. Screen all three contact
stiffnesses with one lug charged the full factored torque. Among survivors,
minimize the largest normalized stress, reversal, web requirement or elastic
station travel fraction. Break ties by grid order. This is not a global optimum.

Rebuild both heights and verify the actual wall diameters, axial limits, common
seat, socket approaches and torque stops. The contact area calculation accounts
for both the enlarged annulus and the blind pockets. In addition to nominal
controls, isolate each lug from the imported STEP, apply ±25 µm X and Y offsets
separately and intersect it with the plate at zero and ±0.09 mm chord strokes.
Require zero overlap at rest and both wrong rotations to agree with analytic
circular segment volumes. These controls are sampled rigid wrong motions, not
a tolerance proof or a simulation of insertion under load.

The free-plate model uses the selected dimensions, both signs of torque and
300 paired combinations of size, stiffness and position, including independent
25 µm cardinal offsets on the two sockets. Require positive remaining station
clearance, reversal ≤0.5° and computed individual reaction no greater than the
one-lug sizing load. Peak pressure is diagnostic; the 80 MPa limit is for
projected bearing, not local peak stress.

## Offline campaign

Use the original private joint-strength v2 workspace as `SOURCE`, not a gallery
ZIP. The campaign explicitly sets each OD to its existing cap (PCD + 16 mm).
This adds 4 mm of diameter on the 36, 40 and 46 mm bolt circles and none on
the 50 mm circle. External package compatibility must be checked separately.

```sh
"$PYTHON" -B -m ops.face_drive_study "$SOURCE" "$RESULT" --relieved --tolerant
"$PYTHON" -B -m ops.face_drive_study "$SOURCE" "$RESULT" --relieved --tolerant --replay
"$PYTHON" -B -m ops.face_drive_review "$SOURCE" "$RESULT" --expected "$STUDY_ID"
```

Supply the first build's `study_id`. The build covers the combined single-lug
screen plus axial retention across both strength policies. The independent
review reopens the threaded assemblies, repeats offset controls and checks
the selected recipe against the search. Read `combined["25"]` for the final
paired decision, including the free-plate checks. Other `combined` entries
are fixed-design single-lug sensitivity checks from 15 to 40 µm, conditional
on passing the build, not additional free-plate sweeps. A failed bound means
the screen did not establish adequacy, not a measured physical failure.

The screen does not establish the manufacturing process capability, real
pressure distribution, impact on reversal, fatigue, fretting, temperature
response, burrs, fillets or cutter access. Physical validation remains open.