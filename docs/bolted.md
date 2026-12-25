# Through-bolt integration study

This offline extension of the [mounting study](mount-screen.md) keeps both
original cartridge member STEP files unchanged. The hardware, dimensions and
acceptance policy are synthetic engineering fixtures, not Astra outputs or
standard parts. No inference, correction, or rescoring occurs here.

## Reproduce

From a configured checkout, use the existing private mounting study, its
independently recorded `screen_id`, and a new external directory:

```sh
"$PYTHON" -B -m ops.bolted_cartridge "$MOUNTS" "$BOLTED" --expected "$SCREEN_ID"
"$PYTHON" -B -m ops.bolted_cartridge "$MOUNTS" "$BOLTED" --expected "$SCREEN_ID" --replay
```

Every passing cartridge setting is included; other settings are explicitly
skipped. The first command builds in scratch space and publishes the directory
only on complete success. Replay rebuilds the editable hardware, repeats
installation and geometry checks, and compares the hardware STEP files,
sidecars, assemblies and reports byte for byte. Retain the source campaign
and the mounting study. The output references the original parts by hash.

`summary.json` identifies each configuration and unique hardware master.
In each `joint.json`, `hardware_recipe` describes four **local** part masters,
not a positioned product. Use `product.expand` to resolve their programs and
`master_ids` to locate the corresponding `model.step` and sidecar. `placements`
maps each hardware instance to a master kind and XYZ translation in mm. The
assembly STEP includes all instances, the housing and the sleeve. Four to
seven through-bolts yield 19 to 31 solids. The regular product recipe limit
remains 24; this static integration allows at most 32 installed members.

## Stack and clearance policy

From bottom to top: hex nut, washer, 6 mm backing plate, 8 mm flange, washer,
hex head. The backing plate has the same R38 mounting circle, a bore 2 mm
larger in radius than the cartridge register and an outer radius of 46.5 mm.
Each washer is 1.6 mm thick, ID 7.2 and OD 13 mm. Both hexes are 10 mm
across flats. The nominal shank diameter is 6 mm; the nut is 5 mm thick.

The length screen tests 20, 22, 24, 26 and 28 mm under-head lengths. Require
one to three nominal 1 mm pitches of projection beyond the nut at **both**
ends of the tolerance interval. Length, plate and flange each contribute
±0.1 mm; the nut and each washer contribute ±0.05 mm. The selected 24 mm
length has 17.2 mm grip and 1.35–2.25 mm projected overhang. The shank
clearance calculation subtracts 0.05 mm hole radius error, 0.03 mm shank
radius error and 0.15 mm center displacement from 0.5 mm nominal radial gap.
These are assumptions, not manufacturing tolerances for a real fastener.

## Independent checks

* The kernel reimports the assembled STEP, identifies each member by mass
  properties, and intersects trimmed, opposing planar faces at declared Z
  planes. Only named static pairs may touch. Each needs minimum bearing area,
  zero Boolean overlap and a contact distance within the kernel tolerance.
  Undeclared pairs must be clear. Disjoint enclosing boxes eliminate redundant
  volume Booleans; actual distances are still measured. The normal product
  compiler never accepts seat declarations from submitted recipes.
* The checker measures the installed shank against the flange, backing plate,
  both washers and nut. A washer can touch the head while its bore remains
  clear. Seat contact is not a substitute for measuring radial clearance.
* Full annular stock and R7.5 axial socket corridors are gauged on both sides.
  Neighboring stations and the sleeve must lie outside the tool envelope.
  This does not simulate hand clearance, wrench swing or an installation
  sequence in a surrounding machine.

The nut bore is a **smooth clearance proxy**, 0.15 mm larger in radius than
the shank. It cannot retain the bolt. No thread geometry, engagement, torque,
preload, friction, locking, strength, fatigue or production qualification is
claimed. The earlier sleeve service test concerns the original two parts,
not a new motion verification of this entire stack.