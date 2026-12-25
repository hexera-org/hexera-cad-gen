# Threaded flange and preload screen

**HOLD — not a tightening specification.** This offline extension to the
[installed flange](flange-service.md) tests geometry and two estimates of
slip capacity. The pressure distribution, friction and preload are not measured.

## Local use

From a configured checkout, with a new output path:

```sh
umask 077
./data-gen cad-coupling /tmp/threaded-drive examples/cross-drive.json \
  --flange examples/cross-flange.json --clamp examples/clamp-screen.json
```

Repeat with `--replay` to rebuild and compare. Open
`threaded/nominal-installed/assembly.step` and its `short-installed` counterpart,
not the smooth stacks one directory higher. The `clamp.json` beside each STEP
links the smooth joint, thread installation and master. It contains the bolt
circle `window`, uniform `face_pressure.window`, and a **bolt-circle only**
friction sweep. Both windows must be feasible, in addition to the earlier
drive, keeper, stack and access checks. A blocked design exits nonzero.

With `--repair-clamp` use a **different** output path. The command keeps
`submitted/` and records the selection in `repair.json`. Only preload failures
allow trials. From the next count through six, skip patterns that already fail
the bolt-circle estimate. Clock each remaining pattern to maximize the minimum
bolt-center distance to the transverse pin axis over integer degrees. Rebuild
both heights, retaining each `engineering-N/` result. Stop at the first paired
pass. A null selection means no passing design was found within this search.
The CLI never changes the shaft, cross-pin, keeper, loads, or assumed policy.

To exercise a blocked four-bolt submission (design 03) and a six-bolt repair:

```sh
./data-gen cad-coupling /tmp/repaired-drive examples/clamp-drive.json \
  --flange examples/clamp-flange.json --clamp examples/clamp-screen.json --repair-clamp
```

The new STEP is `engineering-6/threaded/nominal-installed/assembly.step`.

## Geometry and assumptions

The [synthetic thread construction](threads.md) here has a 20 mm screw, 4 mm
plain shank diameter, 1.95 mm crest radius, 0.30 mm depth, 0.08 mm radial
relief and nine turns at 0.7 mm pitch. The 3.2 mm nut engages 4.57 turns.
This is not an ISO M4 profile. With 0.015 mm adverse radial error per member
and 0.010 mm total axial phase mismatch the coaxial surface separation bound
is about 0.016 mm. On the reimported threaded assembly each station must have
the expected lead, flank profiles, two bearing areas and interference witnesses
for straight pull and wrong-hand motion. Socket gauges and all-pairs checks
are on the smooth stack; the threaded substitution preserves its external
envelopes and keeps the changed nut opening inside the washer bore.

For `n` stations, axial load `A` in N, service torque `T` in N m and arm `r`
in mm, take `F = factor*A/n` and `Q = factor*1000*T/(n*r)`. The example assumes
equal sharing, factor 1.5, friction 0.15, scatter ±25%, and 10% clamp loss.
The per-bolt target must satisfy both bounds:

* Lower: `(F + Q/friction) / ((1-scatter)*(1-loss))`.
* Upper: `(min(300*core_area, 100*seat_area) - F) / (1+scatter)`.

The 300 and 100 MPa limits are assumed, not material data. Use the inscribed
root section after radial and profile allowances and the smallest measured
washer interface in mm². The two bounds separately charge the entire opening
force against clamp and tensile capacity; they are not a joint stiffness model.

The first arm is half the measured bolt circle. The second assumes uniform
pressure over the contacting plate annulus minus all through holes. Divide
the integral of radius by measured contact area. Check area agreement first,
subtract each off-axis bore's radial moment by polar quadrature and require
12- and 24-point estimates to agree within 1e−7 mm. Neither arm bounds all
possible pressure fields. No physical preload, stripping, loosening, fatigue,
deformation, keeper forming, vibration or production tolerances are qualified.

## Frozen studies and separate revisions

The original 16 Astra flange choices are unchanged. Each design is tested at
nominal height and 2 mm shorter. The following use no additional inference.

* The smooth service study passed 13/16 pairs. The first threaded study
  (32 settings, 126 stations) passed 10/16 with the bolt-circle arm. At
  friction 0.08, 0.10, 0.15, 0.20 and 0.25 the counts were 4, 8, 10, 10 and 13.
* Also requiring the uniform-face estimate leaves 8/16. At 9 N m and 500 N,
  the arm falls from 23 to 20.987 mm; the four-bolt window changes from
  +137.35 to −1.66 N. Designs 02 and 14 newly fail; 06 and 10 already failed
  keeper play. This small difference is model sensitivity, not a measured slip.
* The first engineering revision rebuilt 03, 07, 11 and 15 at 14 N m and 700 N
  with six bolts at 30°. All 48 stations and 96 socket approaches cleared.
  The window narrows from +232.43 to +78.51 N under uniform pressure. Only
  03, 07 and 15 pass both heights. Design 11 still misses the keeper control.
* A separate revision uses the same six-hole fixture for 02, 06, 10, 11 and
  14. This is not a minimum-count search. For 06, 10 and 11 only, it also
  reduces pin diameter by 1 mm, requiring **new** hub and shaft cross-bores
  and a rebuilt pin and keeper. It checks contact onset with measured play
  and both load screens before rebuilding. Never substitute the smaller pin
  alone into the original assembly.
  The revised keeper overlap at the 1.15 mm wire displacement is 0.02442,
  0.03057 and 0.000736 mm³ respectively (threshold 0.0001 mm³). Design 11
  has only about 0.031 mm of travel margin. Pin stress estimates rise from
  147.1 to 218.3 MPa on 06/10 and from 154.7 to 218.9 MPa on 11 against the
  assumed 240 MPa threshold. This is a retention versus strength trade-off.

To reproduce from the private flange review directory `SOURCE`, choose three
new sibling directories outside the source campaign and checkout. Repeat each
command with `--replay` for verification. Baseline and initial repair retain
their original bolt-circle-only records; the last command records both arms.

```sh
"$PYTHON" -B -m ops.clamp_study "$SOURCE" "$SCREEN"
"$PYTHON" -B -m ops.clamp_repair "$SOURCE" "$SCREEN" "$REPAIR"
"$PYTHON" -B -m ops.clamp_revision "$SOURCE" "$SCREEN" "$REPAIR" "$REVISE"
```

Use the final `revision_id` to challenge one screened design per index at
both heights with an additional **assumed** 0.05 mm of lost motion:

```sh
"$PYTHON" -B -m ops.clamp_revision "$SOURCE" "$SCREEN" "$REPAIR" "$REVISE" --stress "$REVISION_ID"
```

This reopens the drive STEP and checks the obstruction with a 1.10 mm wire
displacement instead of 1.15 mm at the same 1.25 mm pin walk. It is a sensitivity
test, not a tolerance distribution or a change to the original acceptance gate.

All five second-round alternatives passed at both heights. Together with
eight unchanged layouts and three first-round alternatives, this gives one
nominal solution per index, **not** a 16/16 Astra score. With the additional
loss, only 12/16 pairs still obstruct the pin: all four high-load designs
(03, 07, 11, 15) have zero measured keeper overlap at both heights.

For those four misses only, an additional offline study increases the barrel
diameter in 1 mm steps within the original envelope. It chooses the earliest
predicted contact among candidates passing both static screens, then rebuilds
the whole assembly and repeats the extra-loss control. It does not widen the
flange or move the bolt circle. This changes the length of the cross-pin and
the keeper position. At 29 mm barrel diameter, predicted contact including
the extra loss is 1.224–1.230 mm and the pin stress proxy reaches 234.1 MPa;
30 mm exceeds the assumed 240 MPa limit. Small margins are not qualification.

```sh
"$PYTHON" -B -m ops.keeper_revision "$SOURCE" "$SCREEN" "$REPAIR" "$REVISE" "$BARREL"
```

Use a new sibling directory for `BARREL`. Append `--replay` to regenerate.
Consult its top-level `summary.json` for `paired`: child flange screens do
not themselves require the additional lost-motion test.