# Circular-edge machining study

**HOLD — not manufacturing instructions or a hardware rating.** These are
deterministic engineering alternatives, not new model submissions or scores.
The torque path allows take-up and uses no friction credit. The existing
`--size-lugs-25um` job still produces the earlier sharp-edge alternative.

## Offline reproduction

Use the configured Linux runtime from the checkout. `S` points to the frozen
joint-strength-v2 workspace (review, stage directories and original exports).
`W` is a new private directory outside the repository and source. No inference
or network access is needed. Keep the intermediate stock distinct from the
finished export.

```sh
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
S=/home/raymondl/Documents/hexera/benchmarks/joint-strength-v2
W=/home/raymondl/Documents/hexera/benchmarks/reproduce-machining
PYTHON=/home/raymondl/Documents/hexera/.analysis-venv/bin/python
mkdir -m 700 "$W"
stock=2a27352bdd98b489c99c98f0fdc3f57f6c08cbe6528a0cc90ad30e7286bb1d17
study=bf6849ed5e19a5fc1a02ee32a8db0892837f92d00a07b2b840ccead00d2368bb
"$PYTHON" -B -m ops.face_machining "$S" "$W/stock"
"$PYTHON" -B -m ops.face_machining "$S" "$W/stock" --replay
"$PYTHON" -B -m ops.machined_install "$W/stock" "$W/study" "$stock"
"$PYTHON" -B -m ops.machined_install "$W/stock" "$W/study" "$stock" --replay
for pass in review repeat; do
  "$PYTHON" -B -m ops.machined_review "$S" "$W/stock" "$W/study" "$study" > "$W/$pass.json"
done
cmp "$W/review.json" "$W/repeat.json"
```

Only the `study/threaded/*-installed/assembly.step` files are finished
assemblies. Each review case includes an SVG inspection sheet, metrology,
thread contact probes, socket result digest, strength and contact summaries.
The study pins the sharp stock and installation records by content. The review
reimports the final compounds in separate workers using the same OCC kernel,
not an independent CAD kernel or a physical measurement.

## Geometry and strength

For each of the existing outside diameters try 10,659 profiles: radii 3–4.8
and insets −3 to +2 mm in 0.1 mm increments, gaps 40–50 µm in 1 µm increments.
Keep the earlier loads, hole patterns, projection 3.4 mm, depth 3.8 mm,
5 µm radial error per member, 50 µm axial error per member and all
[strength and motion limits](face-tolerance.md). Rank survivors as in the
sharp search. Finish only after building and auditing the sharp stock.

* Hub: R0.15 root and 0.10 × 45° tip. Plate: R0.20 floor and 0.20 × 45° mouth.
  Assume ±0.02 mm on each finish size, ideal angles and tangent profiles.
  The maximum root fits inside the minimum entry relief; the maximum floor
  round is 0.08 mm below the longest lug at minimum bottom clearance.
* Straight overlap is 3.10 mm nominal. Credit only 3.01 mm after allowances,
  subtract the maximum mouth from the web, and keep the full cantilever arm.
  No reduction in root stress is credited for the fillet. Nominal section
  stress is not a local notch or fatigue result. The projected bearing limit
  does **not** qualify peak contact pressure.
* Check the reimported support radii, angle, full rim positions, neighbors,
  face areas, end disks and seating. Compare the projection volumes to
  revolved sections. Integrate the displaced lens through both chamfers and
  the circular root, including overlap beyond straight-wall tangency.
  Probe both directions and all four ±25 µm cardinal offsets per lug.
* Probe axial access on each bare part with a 4 mm mill shank envelope,
  12 mm reach, 0.02 mm stand-off at the straight wall and round tangent,
  and a deliberate 0.05 mm radial overcut. This checks the approach, not
  a CAM path, corner-form accuracy, holder, tool runout or workholding.
  Separately test socket cylinders against the installed members; for other
  threaded hardware require the entire infinite cylinder to miss each STEP
  bounding box. Unresolved bounds fail rather than implying clearance.

## Results at 25 µm relative position error

| Torque N·m | OD mm | Lug Ø mm | Arm mm | Gap µm | Survivors | Reversal ° | Bolt reserve µm | Tear-out MPa |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2.4 | 52 | 6.0 | 20.1 | 40 | 16 | 0.49435 | 48.6 | 20.95 |
| 5 | 56 | 6.8 | 21.7 | 40 | 268 | 0.48560 | 39.9 | 40.41 |
| 9 | 62 | 7.2 | 24.3 | 43 | 1,902 | 0.46483 | 29.3 | 51.06 |
| 14 | 66 | 8.0 | 25.0 | 46 | 553 | 0.48157 | 16.4 | 52.92 |

All 16 pairs passed the screen including 300 free-plate reversal pairs per
distinct contact model, both axial-retention assumptions and a common preload
interval across both heights. Friction-only strength windows were blocked on
24 of 32 assemblies. Minimum running gap is 5 µm. The one-lug bound in the
table is more restrictive than the sampled two-contact equilibrium.

At 26 µm only 8/16 fixed designs survive the one-lug sensitivity check,
versus 16/16 before finishing. The smallest fails reversal; the largest
fails tear-out. At 27–30 µm none survive. A fresh grid at 27 µm has
0/0/476/0 survivors in ascending load order; at 28 µm only the 9 N·m group
has any (56), and at 29–30 µm none do. These are search counts, **not**
additional STEP or equilibrium passes or a proof of impossibility.

Material and preload, process capability, local deformation, wear, fatigue,
dynamic reversal, vibration and physical validation remain unqualified.