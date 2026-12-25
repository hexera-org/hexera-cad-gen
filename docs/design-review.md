# DR02 • coupling review candidates

**HOLD — internal checks only.** Two deterministic revisions, not new model
submissions. Do not substitute them for a released design, a torque rating or
a qualified manufacturing process. Neither a human review nor a second CAD
kernel is implied. The default coupling recipe and earlier releases of the
benchmark evidence are unchanged.

## Mechanical review

The 0.5° limit is for the flange drive, **not** the complete torque path.
At nominal dimensions, keep the pin fixed in the hub and rotate only the shaft.
The STEP probe checks ±0.30° and 0° clear and ±1° interfering. For an on-axis
shaft of diameter D, no material point moves more than D sin(0.15°) over
either 0.30° excursion. This is less than the 0.06 mm radial pin clearance
even at D = 18 mm. Thus **at least 0.60°** is geometrically possible at the
shaft/pin alone, without friction. If the half-degree limit applies end to
end, stop and redesign the input connection. Do not add unrelated worst-case
angles or count equal sharing as guaranteed.

| Case | Load inputs | Lug Ø, before → after | Arm, before → after | Pocket Ø, after |
|---|---|---|---|---|
| A | 2.4 N·m / 200 N | 6 → 6.8 mm | 20.1 → 19.7 mm | 6.880 mm |
| B | 14 N·m / 700 N | 8 → 8.6 mm | 25 → 24.5 mm | 8.692 mm |

Moving the lugs inward preserves web while enlarging them. Hold OD, shaft,
bolt pattern, plate, grip and service loads fixed. Compare the earlier ±5 µm
radius control with a **hypothetical ±2 µm per radius**, both at 25 µm relative
position. These are not drawing tolerances. For both heights rebuild nominal,
tight and loose sizes at the proposed allocation. Displace each imported lug
in four cardinal directions; position error is not baked into the delivered
geometry. Recheck the seat, helical contacts, sockets and common axial window.

Repeat the [local section screen](face-reserve.md) with both pressure shapes,
three fillet radii and three mesh levels. Reject a flange motion result if
either one-lug distribution fails at any root, even when the two-lug equilibrium
passes. These are model comparisons, not evidence of actual strength. The
control still fails both designs. B requires particular attention to local
stress, contact redistribution, the blocked friction-only window and fatigue.

## Manufacturing and assembly review

Move the keeper and its cross-drill inward 0.20 mm and retain the 3 mm tail.
The hub-to-wire stand-off parameter (0.30 instead of 0.50 mm) is not the
measured minimum distance to the curved bore lip. At B the calculated travel
including wire play and 0.05 mm additional loss drops from 1.23 to 1.03 mm,
leaving 0.22 mm to the 1.25 mm control. This is a displacement check, not
a retention force rating. Check the forming space lost by moving the keeper.

Gauge pin stem and head insertion from −X, followed by a straight blank
along Y, allowing 0.01 mm radially. Include all installed hardware, using
vertical bounding-box separation where disjoint. The finished U-shaped keeper
interferes on straight translation from either side. Review in-place forming,
springback, extraction, vibration and a possible serviceable replacement.

On each bare part, challenge an ideal Ø4 mm tool and a cylindrical Ø16 mm
holder. At 12 mm projection the holder clears, at 2 mm the control must
interfere. For a pocket radius r the finishing orbit is r − 2 mm. A flat
end would leave a center core of diameter 2 max(0, r − 4). With R0.20 corners
only 1.80 mm of cutter radius reaches the floor, leaving **Ø1.092 mm** at B
on that orbit alone. Require center clearing. A Ø4 cylinder is checked to
0.22 mm above the floor, not a simulation of entry or full-depth CAM. Review
the actual tool, holder, fixture, chip evacuation and inspection uncertainty.

## Offline reproduction

Use a private new workspace, the pinned earlier study directories, and the
configured Python from the checkout. No network or inference is needed.

```sh
set -eu
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
P=/home/raymondl/Documents/hexera/.analysis-venv/bin/python
B=/home/raymondl/Documents/hexera/benchmarks
D=$B/reproduce-dr02
mkdir -m 700 "$D"
id=338f09bad309555a96a9662dc2d34d816c45e1f12f625ea2d033f1714bc52a5a
"$P" -B -m ops.design_revision "$B/joint-strength-v2" "$B/face-machining-v1" "$D/build"
"$P" -B -m ops.design_revision "$B/joint-strength-v2" "$B/face-machining-v1" "$D/build" --replay
for pass in review replay; do
  "$P" -B -m ops.design_review "$B/face-machining-v1" "$D/build" "$id" > "$D/$pass.json"
done
cmp "$D/review.json" "$D/replay.json"
```

Only `build/threaded/nominal/*-installed/assembly.step` contains the full
nominal threaded compounds. `tight` and `loose` are deliberate size variants.
The top-level installed files are sharp construction stock. Read the proposed
and control results together, including the `process` block, prior to review.