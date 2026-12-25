# Flange installation and in-place socket access

**Engineering review only — HOLD.** The fitted hex screws and nuts are smooth
clearance envelopes. A screw can pull out of the modeled nut. This study
does not verify thread retention, preload, load transfer through the flange,
fatigue, materials, or suitability for production.
For a separate threaded assembly and a preload sensitivity check, see the
[clamp screen](clamp.md). The original smooth study below is unchanged.

## Build a design

With a configured checkout, run the following in the project directory. Both
inputs are editable engineering examples, not recorded model submissions.
Use a new output directory. Neither command sends an inference request.

```sh
./data-gen cad-coupling /tmp/flange-check examples/cross-drive.json --flange examples/cross-flange.json
./data-gen cad-coupling /tmp/flange-check examples/cross-drive.json --flange examples/cross-flange.json --replay
```

Open `nominal-installed/assembly.step` for the complete stack, not the
four-member intermediate `nominal/assembly.step`. The second setting is
`short-installed`, with the barrel and shaft shortened by 2 mm. Each installed
folder has `plate.svg` (nominal hole locations recovered from the assembly),
`parts.csv` (reference dimensions, **not** a procurement release) and
`joint.json` (placements, master IDs, contact areas and tool measurements).
Master IDs locate the editable local STEP and sidecar in the output root.
`summary.json` records failures and IDs. A zero exit code requires two screen
passes, not manufacturing approval. Use `--replay` to regenerate and compare.

The base input follows the [cross-drive contract](positive-drive.md). Provide
exactly these five revision fields, without changing the shaft, pin, keeper,
PCD or original loads:

* `holes`: 3–6 equally spaced 4.5 mm through holes on each part.
* `phase`: integer 0–359°, positive from +X toward +Y, viewed from +Z.
  At least the count or physical hole locations must change.
* `flange`: shared outside diameter, PCD + 12 to PCD + 16 mm.
* `thick`: 4–8 mm upper flange; `plate`: 6–10 mm mating plate. Use 0.5 mm
  steps for all three linear fields. The plate center bore is 4 mm larger
  in diameter than the shaft. This is not a locating register.

## References and assumptions

Dimensions in mm, using manufacturer catalogue identifiers:

| Reference | Modeled dimensions |
|---|---|
| [Fabory 51010.040.020 DIN 933](https://www.fabory.com/nl/zeskanttapbout-din-933-roestvaststaal-%28rvs%29-a2-70-m4x20/p/51010040020) | M4×20, 0.7 pitch, head 7 across flats × 2.8 |
| [Fabory 51080.040.001 DIN 934](https://www.fabory.com/en_NL/hexagon-nut-din-934-stainless-steel-a2-70-m4/p/51080040001) | M4, 0.7 pitch, 7 across flats × 3.2 |
| [Fabory 51420.040.001 DIN 125-1A](https://www.fabory.com/en_BE/plain-washer-din-125-1a-stainless-steel-a2-140-hv-m4/p/51420040001) | 4.3 ID × 9 OD × 0.8, two per station |
| [Stahlwille 01030007 40D](https://stahlwille.com/en_us/products/detail/887822) | 7 mm socket, 10.7 outside diameter |

The screw shank is a 4 mm cylinder and the nut bore a 4.24 mm void, **not**
the supplier's nut thread. No supplier tolerances are inferred. Projection
is 20 minus both plate thicknesses, both washers and the nut. Screen 0.7–2.1
mm at both extremes of a deliberately assumed ±0.38 mm stack (screw ±0.10,
each flange ±0.08, each washer and nut ±0.04). Check radial clearance using
0.02 hole radius error, 0.015 shank error and 0.02 eccentricity, holding
washer ID fixed. The as-supplied worst case is unknown.

The access gauge is a solid 80 mm axial cylinder, 5.35 mm radius plus 0.20
mm radial allowance, ending 0.02 mm off the outside washer face. Exclude
only the driven station's screw and nut. Reopen the installed compound and
check the gauge against every remaining part. This tests a straight path,
not socket internals, ratchet swing, hand clearance or an entire service
sequence. The original unmounted coupling lacks adjacent flange hardware,
so its initial comparison is an obstruction diagnostic, not a fastening pass.

The original four-member drive audit and the keeper-play challenge are repeated on
the revised core. The static installed check then measures shanks, through
holes, seats, projection, all solid pairs and tool paths. For a declared
seat with an inconclusive Boolean volume balance and no clash witness, the
worker requires empty full intersections in both orders and repeats both
volume balances on a padded box containing the common bounding region. This
handles a change in distant cross-bore integration after splitting a coplanar
face. The measured trimmed seat area and full-solid distance must still pass.
Undeclared interfaces do not get the seat fallback.

## Observed experiment

Sixteen live requests, one per earlier cross drive; no paid retry. Astra
selected the five revision fields, not the architecture or hardware policy.
Both settings and the original tool feedback were disclosed. Fourteen
answers selected four holes at 45°, one four at 47°, and one three at 60°.
The experiment therefore does not demonstrate diverse design architectures.

* 20 of 32 original configurations had at least one obstructed socket path.
  The obstructions were at the cross-pin; omission of the pin and keeper
  cleared the pre-installation diagnostic on every configuration.
* All 32 revised configurations built with the plate and hardware. 126 bolt
  stations, 664 installed solids, 536 intentional seats, 6,572 solid-pair
  checks, 252 clear tool approaches. The measured nominal projection was
  1.70 mm. The assumed stack gives 1.32–2.08 mm, just 0.02 mm below the cap.
* 13/16 passed all gates at both heights. The original keeper issues on
  zero-based 06, 10 and 11 remain. A clear socket does not fix a loose pin.
  The first review run stopped before installation on a missing product ID;
  its evidence was retained separately. No design was resubmitted or edited.

The original scores are unchanged. Reproduce with the private coupling
campaign, keeper study, access screen and completed flange campaign:

```sh
"$PYTHON" -B -m ops.flange_access "$C" "$M" "$ACCESS" --replay
"$PYTHON" -B -m ops.flange_review "$C" "$M" "$ACCESS" "$FLANGE" --replay
```