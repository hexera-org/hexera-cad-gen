# What stops the shaft from turning or pulling out?

**Release: HOLD.** A screening pass is not permission to manufacture. These
tools find specific geometric defects. They do not certify that the assembly
will stay together under operating conditions.

## Try your own dimensions

Copy the [editable input](../examples/cross-drive.json), an engineering test
fixture, not a model submission. Use new output directories. Neither command
sends a model request. From the checkout:

```sh
./data-gen cad-coupling /tmp/cross-check examples/cross-drive.json
./data-gen cad-coupling /tmp/cross-check examples/cross-drive.json --replay
./data-gen cad-pin-escape /path/to/your/assembly.step
```

`cad-coupling` builds `nominal` and `short` (2 mm less height), including
the individual STEP histories, shared editable recipe, product report and
`assembly.step`. Inspect `screen.json` for both settings, controls, measured
interfaces and failure names. The command exits 0 only for two screen passes,
1 on failure. The result always carries `release: HOLD`. Use the spec as the
edit source; editing the exported neutral STEP does not update the recipe.

The input is a fixed design family. `shaft_mm` is diameter (12–18),
`bolt_circle_mm` is diameter (36–50), `torque_nm` in (0,50] and `axial_n` in
(0,2000]. All 13 `dimensions` are required; use mm except for `holes`.

| Key | Meaning and supported range |
|---|---|
| hub | Barrel OD, integer, shaft + 8 through bolt circle − 10 |
| flange, thick | Flange OD = bolt circle + 10…16; thickness 4…8 |
| holes | 3…6 equally spaced 4.5 mm through holes |
| height, end | Overall 24…42; cross-pin center 6…16 below top |
| pin | Integer cross-pin diameter 4 through half shaft diameter |
| head, cap | Head OD = pin + 3…7; thickness 2…5 |
| wire, tail | Keeper diameter 0.8, 1, 1.2 or 1.5; 3…6 from keeper center to pin end |
| radial, drill | Radial shaft and pin clearances, each 0.04, 0.05 or 0.06 |

Use half-mm increments for flange, thick, height, end, head, cap and tail.
Syntactically valid dimensions can still fail the design checks.

### Test sequence

1. Assemble the shaft through the hub along Z; insert the headed cross-pin
   from −X through both hub walls and the shaft. Pass a straight keeper
   through the pin along Y. The model shows the **final bent state**. Do not
   attempt to insert the already bent part. Service would require removing
   the sacrificial keeper, not pulling out the entire formed assembly.
2. Reopen the installed compound in an isolated worker. Match unique solids
   by volume, verify cylinder axes, normals, diameters and selected face areas,
   and compare with the expected bolt circle, shank and keeper. Verify six
   pair clearances. Through gauges with 0.01 mm extra radius span the entire
   assembly. These check straight stock paths, not tool access, the forming
   sequence or a swept model of the bent wire. The pin head stays outside
   the barrel on entry; the separate axial allowance protects the flange.
3. With the pin fixed, deliberately twist the shaft and hub separately by
   ±3° and pull each ±0.5 mm. Require Boolean interference, and zero overlap
   of the shaft and hub alone at the same perturbations. Challenge pin motion
   at 1.25 mm against the head and keeper and attempt wire removal along both
   Y directions by 0.85 pin diameters. Require ≥0.0001 mm³ intersection at
   the blocked poses. These are discrete obstruction controls, **not** a
   general proof of capture, contact pressure, durability or precise backlash.
4. The CLI also tests the keeper assuming it lags behind the pin by the
   measured radial clearance in its hole. `keeper_play` means the stop has
   not been demonstrated within the travel budget, not that the pin escapes
   completely. For hub OD D and cross-bore diameter d, the centered, straight
   wire estimate is `0.5 + (D - sqrt(D² - d²))/2` mm to the hole lip. The
   independent STEP intersection at the specified travel decides the verdict.

### Static estimates

Use a synthetic demand factor 1.5. For shaft diameter S, pin diameter p, hub
diameter D, axial force A and torque T in N mm, screen each side using
`F = 1.5 hypot(T/(0.8 S), A/2)`. With `q = p − 0.05`, estimate transverse pin
bending `32 F (D/4)/(π q³)` and shear `4 F/(π q²)`; cap the square root of
bending squared plus three times shear squared at 240 MPa. Check projected
bearing on the hub wall at 80 MPa and a gross shaft torsion estimate with a
threefold penalty at 100 MPa. Minimum wall 4, upper ligament 3.5, flange
access 2, wire ≤ p/4, radial gaps 0.01…0.09 under ±0.025 combined error,
centered lost-motion estimate ≤3.5°. Mass uses 2.7 g/cm³ for the hub and
7.8 for all other members. None are certified material properties. Equal
load sharing and lever arms are assumptions, not a contact solution.

The flange has holes, not a mating part or verified bolts. Cross-hole local
stress, edge tear-out, load sharing, off-axis contact, wire forming, fatigue,
wear, vibration, material selection, surface finish, GD&T, and physical tests
are outstanding. Do not use these estimates as torque ratings.

## Model experiment and follow-up

The architecture, CAD generator, controls and four briefs were fixed in
`24ed0f5`. Astra selected all 13 dimensions, not the architecture. Four
objectives per load: mass, play, bending reserve and compactness. One request
per candidate, no replacements. Both height settings were disclosed.

| Shaft mm | Torque N·m | Axial N | Frozen paired passes | Also pass keeper play |
|---:|---:|---:|---:|---:|
|12|2.4|200|4/4|4/4|
|14|5|350|4/4|4/4|
|16|9|500|4/4|2/4|
|18|14|700|3/4|3/4|

All 32 settings were built and replayed. Candidate 11 (zero-based) missed
the original keeper obstruction at both heights. The subsequent keeper-play
diagnostic additionally rejects 06 and 10. This is a separate 13/16 result,
not a revision of 15/16 or a blind benchmark. The CLI requires both gates.

## Check an existing assembly for unrestrained pins

`cad-pin-escape` reads an assembly STEP with 2–24 installed solids; it does
not need Hexera history or part names. For each plain cardinal-axis cylinder
with two planar caps and an intact wall, check a cylinder 0.01 mm larger in
radius extending past the assembly in both directions against every other
solid. Exit **2** identifies a free axial path. Exit **3** is inconclusive,
never a retention pass. Exit **1** indicates an error. It cannot identify
design intent, adhesive, preload or hidden restraints.

All four smooth pins were free in each of the twelve [web redesign](load-redesign.md)
settings. A separate engineering alternative uses heads at both ends on the
two simple-margin revisions at both pitches. These permanent fasteners are
shown **after** forming; they are not Astra output. Verify 0.25 mm end gaps
and 0.90 mm radial overhang at neutral and both travel limits. No forming
process, installed distortion or end-load capacity has been demonstrated.
This does not add a torque source to the linkage. The cross-drive experiment
is a separate assembly.