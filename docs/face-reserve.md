# Radius allocation and local lug compliance

**HOLD.** These are fixed-design tolerance challenges, not a claim of process
capability, an updated Astra score, a no-slip joint or a release for production.
The earlier beam screen and a more compliant local section disagree. Keep the
one-lug veto; do not take equal load sharing as a design credit.

## What changed

Starting with the pinned [machining study](face-machining.md), rebuild the
two integral lugs and both pockets at the tight and loose radial size corners.
For tight, add the error to both lug radii and subtract it from both pocket
radii; reverse for loose. Reapply the original rounds and chamfers. Keep all
nominal dimensions, ODs, torque, axial load, 1.5 load factor and limits. The
position budget is **relative**; the size budget applies to **each radius**.

For each of the 32 configurations and four corners, reimport the finished
threaded compound. Verify radii, complete lands, edge finishes, seat loss,
accessible cutters and sockets, helical contacts and axial retention. Check a
common preload interval across both heights, both size corners and both
material policies at each allocation. The stored STEP files encode the size
corners. The isolated imported lugs are separately displaced in ±X and ±Y at
zero stroke and ±0.09 mm rotation chord, not permanently moved in the files.
Compare all interference volumes against independent section integrals. These
samples do not prove arbitrary correlated 3D errors, taper or angular misalignment.

| Relative position | Radius error each | Original ±5 µm control | Beam screen | Max reversal | Min bolt reserve | Max tear-out |
|---:|---:|---:|---:|---:|---:|---:|
| 27 µm | ±4 µm | 0/16 | 16/16 | 0.49511° | 16.12 µm | 54.12 MPa |
| 30 µm | ±2 µm | 0/16 | 16/16 | 0.48646° | 18.00 µm | 54.42 MPa |

The 30 µm result benefits from tighter size control, not increased freedom
at fixed size. The original 25 µm screen is recomputed and matched before
each new analysis. Each new model checks 300 free-plate reversal pairs:
three foundation stiffnesses, five offsets per lug and both opposing size
extremes per station. The 0.5° reversal and 55 MPa tear-out limits still apply.

## Independent local sensitivity

The shaft-like cantilever model omits deformation of the surrounding flange.
As a challenge, use a 2D plane-stress diametral strip with half-width equal
to minimum lug radius plus the screened web, and clamp its back edge at the
flange thickness. Match the circular bending inertia with strip depth 3πr/8.
This does **not** also match circular shear area. Use E = 70,000 MPa and
assume ν = 0.30. Apply the one-lug force over 0.22–3.23 mm of the loaded
wall, either uniformly or increasing linearly toward the tip. Test R0.13,
R0.15 and R0.17 mm at each allocation including the 25 µm reference.

Use curved six-node triangles, six-point integration and 4, 8 and 12 segments
per fillet quadrant. Check applied force and moment, support reactions, free
residual and work. Sample von Mises stress at curved edge midpoints, not at
the clamp. Require <5% stress and <1% work-deflection change from 8 to 12
segments. All 81 distinct sections met those checks (maximum changes 1.09%
and 0.023%). This is local mesh sensitivity, not a bound on modeling error.
Tests cover a constant-strain patch, rigid rotation, dense vs layer elimination,
and proportionality under load scaling.

Replace the cantilever term with work-equivalent displacement `Fᵀu / |F|`;
do not add the beam twice. Keep the wall foundation separate. At each of
25, 27 and 30 µm only **3/16** pairs clear reversal and bolt motion across
all three rounds under uniform loading, and **0/16** with tip bias. Worst
tip-biased reversal is 0.554° at 27 µm. A negative bolt reserve is a failed
clearance bound, not evidence that a bolt has actually struck the bore.

In contrast, the free-plate solver using the largest sampled compliance per
section family and load shape stays below 0.333° with over 63 µm bolt reserve.
The result depends strongly on sharing. The `couple_scaled_mpa` diagnostic
linearly rescales a stress by the earlier beam-couple force ratio; it is not
a coupled 3D stress. In the 14 N·m family the local one-lug estimates span
roughly 399–473 MPa across allocations. Do not interpret these as yield or
fatigue predictions or compare directly to a nominal section allowable.

The strip omits actual circumferential load spreading, pocket compliance,
preload restraint, plasticity, contact redistribution and dynamic impact.
Foundation and strip compliance could overlap. Resolve those assumptions
with a 3D contact model and instrumented torque reversal tests before using
any of these figures for release.

## Reproduction

Run in the checkout with the frozen private workspace and a fresh external
directory. The local screen consumes the pinned parent independently of the
size-corner study. Both reports are needed; `paired` is the beam screen only.

```sh
set -eu
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
P=/home/raymondl/Documents/hexera/.analysis-venv/bin/python
M=/home/raymondl/Documents/hexera/benchmarks/face-machining-v1
R=/home/raymondl/Documents/hexera/benchmarks/reproduce-reserve
mkdir -m 700 "$R"
id=1a10ff3499d4466a3f8fcc43a0670b420b86b0ecc306d54072085c055eb19c90
"$P" -B -m ops.reserve_study "$M" "$R/study"
"$P" -B -m ops.reserve_study "$M" "$R/study" --replay
for pass in first repeat; do
  "$P" -B -m ops.reserve_review "$M" "$R/study" "$id" > "$R/review-$pass.json"
  "$P" -B -m ops.root_review "$M" > "$R/root-$pass.json"
done
cmp "$R/review-first.json" "$R/review-repeat.json"
cmp "$R/root-first.json" "$R/root-repeat.json"
```