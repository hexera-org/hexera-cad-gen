# Positive torque transfer through the flange

**HOLD — engineering alternatives only.** The [threaded joint](joint-strength.md)
can lose its frictional no-slip window with a small change in friction. This
alternative allows limited relative motion before transmitting torque through
two opposed round projections integral to the hub. The plate has two blind
pockets. There are no loose drive pins. This is **not** a no-slip result.

## Reproduce

From a configured checkout, with a new output directory:

```sh
umask 077
./data-gen cad-coupling /tmp/face-drive examples/strength-drive.json \
  --flange examples/strength-flange.json --clamp examples/low-friction.json \
  --strength examples/joint-adverse.json --deep-stack --extended-grip \
  --face-drive --relieved-rings
```

Repeat with `--replay`. Open `threaded/nominal-installed/assembly.step`
or `threaded/short-installed/assembly.step`. Read the adjacent `clamp.json`:

* `strength`, `window`, `face_pressure` and `friction_only_failures` describe
  the **friction-only** route. Both blind holes are subtracted from both the
  contact area and radial moment. Neither pocket counts as a bolt station.
* `face_drive` contains the positive-stop check, loads and axial retention.
  It takes **no** friction credit for torque. The example friction of 0.08
  affects the no-slip comparison, not lug capacity. A positive-drive pass
  cannot override an earlier drive, keeper, installation or tool failure.
* The top-level CLI `status` also requires a common axial window at both
  heights. With `--relieved-rings` it additionally checks three contact
  stiffness scenarios. Without this option the CLI tests only the rigid
  design. `plate.svg` in each smooth installed folder marks the pockets in
  amber. The bearing-ring change is shown in `parts.csv`.

The options require `--strength` and `--clamp`. The revised rings also
require `--deep-stack`. The four- or six-hole pattern must pass the normal
clocked-flange contract. These checks do not run inference or change earlier
campaign scores.

## Geometry and independent controls

On the hub underside, two Ø8 × 3 mm bosses lie halfway between adjacent
bolts, 180° apart. The sockets are Ø8.08 × 3.4 mm deep from the plate top.
The original trial puts the centers 1.5 mm inside the bolt circle radius.
The second trial moves them outward 0.5 mm on the 36 mm PCD only and replaces
the 4.3 ID washers/spacers with custom 4.4 ID rings of unchanged OD and height.
The head and nut bearing areas are remeasured; these are not catalog parts.

The four-part drive is recompiled and rechecked at both heights, including
the earlier extra 0.05 mm of keeper lost motion. The source shaft, pin and
keeper must remain unchanged in the campaign. Recheck all smooth installed
pairs and tool paths, substitute the matching synthetic helix and check the
threads and bearing faces. The threaded compound is reopened in a separate
worker. Identify the hub and plate by their mass properties, recover the full
cylindrical walls with both rims and normals and remeasure the common seat.

Rotate an imported hub copy about Z in both directions relative to the plate.
At 0.02 mm chord movement of the lug centers there must be no interference.
At 0.09 mm both projections must penetrate. The volume for each isolated lug
must agree with an independent circular-segment calculation and the sum with
the full hub obstruction. Removing the two projections from a copy must remove
the obstruction. These are controlled wrong motions, not operating deflections
or a Boolean sweep of the entire threaded hardware.

## Screening assumptions

* Assume 0.005 mm radius error on each feature, 0.015 mm relative position
  error and 0.05 mm axial error each. Radial clearance spans 0.015–0.065 mm;
  minimum bottom clearance is 0.30 mm. If the chord at radius `R` is `g`,
  the full reversal angle is `4 asin(g/(2R))`. Limit this flange contribution
  to 0.5°. This excludes the shaft pin's own lost motion.
* Charge one lug the entire factored torque, derating its lever arm for the
  offset and oblique contact normal. Use tip bending, mean transverse shear,
  projected bearing and two-plane ligament tear-out proxies. Synthetic limits:
  100 MPa equivalent root stress, 80 MPa projected bearing, 55 MPa ligament
  shear. Require 2.5 mm web after a 0.06 mm allowance, 2 mm pocket floor and
  0.02 mm remaining shank margin for fixed-axis rotation.
* With in-plane translation `t`, the opposed lug displacement vectors are
  `t+q` and `t-q`. If both lengths are at most `g`, `|t|²+|q|² ≤ g²`.
  Thus station motion is at most `g sqrt(1+(B/R)²)` for bolt radius `B`.
  Require positive clearance against the previous stack allowance. This
  assumes initially centered hardware within the stack error budget.
* The screws still hold the joint closed. Preserve the prior strength upper
  bound and require the retained preload to cover settlement and **twice**
  the full factored opening force per bolt. The second copy is a synthetic
  residual-compression requirement, not a prying model. The campaign
  intersects this interval across both heights and both material policies.

## Compliance and motion sensitivity

Approximate local wall pressure by `k max(0, d cos(theta) - gap)` over an
engagement of 2.95 mm. For center displacement `d` greater than the gap,
the integrated resultant is `k r h (d a - gap sin(a))`, with lug radius `r`,
engagement `h` and `a = acos(gap/d)`. Invert by bisection. Add a tip-deflection
estimate `F L³/(3 E I)` for the lug, assuming 70 GPa and a circular section.
Use three **assumed** foundation stiffnesses (4,375, 8,750, 17,500 MPa/mm),
not measured material properties. Repeat the floating clearance and reversal
checks. A negative clearance bound means clearance was not proven, not that
a physical collision was observed.

A second model lets the plate translate freely under pure torque. Balance
opposing contact forces and moments, solving rotation, translation and the
two unilateral spring reactions. At each stiffness sample five location
errors per socket (center and four cardinal offsets) and both opposed size
corners independently at each station: 300 paired reversals per layout.
Report the worst samples; this is not exhaustive tolerancing. Local peak
pressure is a diagnostic, **not** the projected-bearing limit or a validated
contact allowable. Neither model covers actual elastic contact, root fillets,
edge loading, impact, fatigue, fretting, combined lateral loads, manufacturing
variation or measured preload. Sharp internal corners and pocket bottoms
remain idealized. Production release requires physical qualification.

## Frozen offline comparison

`SOURCE` is the private joint-strength v2 workspace, not its inspection ZIP.
Use new external sibling directories. Append `--replay` to each build, and
use each printed `study_id` with the corresponding read-only review.

```sh
"$PYTHON" -B -m ops.face_drive_study "$SOURCE" "$FIRST"
"$PYTHON" -B -m ops.face_drive_study "$SOURCE" "$SECOND" --relieved
"$PYTHON" -B -m ops.face_drive_review "$SOURCE" "$FIRST" --expected "$FIRST_ID"
"$PYTHON" -B -m ops.face_drive_review "$SOURCE" "$SECOND" --expected "$SECOND_ID"
```

The review's `original` and `revised` groups are friction-only comparisons.
`rigid` counts positive-stop passes. `elastic` adds each wall stiffness to
the rigid test; `fit` varies the relative position error separately. All
groups count designs passing at **both** heights.