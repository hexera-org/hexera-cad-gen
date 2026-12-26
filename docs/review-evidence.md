# Reading the production review

Run `./data-gen production` on the pinned Linux runtime. Use the live `Hexera-Run`
page for drafts. `Hexera-Output` changes only after a complete reviewed package.
This can take tens of minutes on CPU. The conventional and focused controls,
reference check, evidence sessions and benchmark all use local weights. No new
model download, API credentials or paid inference are needed. A failed worker
can leave unpublished diagnostic files. Never read a partial run as approval.

## Plate inspection and recovery

`PlatePilot/pilot.json` is a development experiment on copies of the Compact
and High-load plates. It is separate from both coupon benchmarks and from the
release findings. No part in `PlatePilot` belongs in an assembly. The initial
set includes two unchanged controls, twelve single changes (including two
overcuts) and two double changes. A second set changes depth, thickness and
direction on the same bolt patterns. It tests transfer to ten new mutations,
not unrelated designs, clean negatives or physical defects. There is no new
next-token score. Do not attribute the pixel baseline to the model.

`PlatePilot/depth.json` hashes the actual nominal + candidate RGB pairs.
Four 0.035 mm webs project to the same sweep inputs as earlier 0.16 mm
webs. Only six of ten transfer inputs are new. After scoring, local YZ, XZ
and XY sections show signed differences at up to three targets selected
from the largest added/removed pieces and blocked stations. If a measured
Z extent is under one display pixel, a spare target magnifies that region.
The centroid can be in empty space; it is a view target, not a witness.
Red is added stock and cyan is missing stock. These are not encoder maps.
The read-only plate checker uses the same view planner (`detail.png` when
there is a target). Station indices in JSON evidence are zero-based except
for the checker’s `blocked_holes` list, which matches drawing numbers.

The incoming plate checker also subtracts material masks **at the same Z**
before combining any images. It samples the union of horizontal boundary
events and adds up to two residual centroid depths (17 cuts maximum).
`signed_coverage` records depths showing red additions and cyan removals
separately. Ordinary projections can hide a shallow cut behind intact stock
even while a nearby obstruction remains visible. A hit is not coverage of
every piece, and coarse rasterization is not a volume measurement. If a
signed section contradicts an otherwise unchanged comparison, the checker
returns unresolved. `unresolved_holes` also uses drawing numbers. Failed
topology and frame checks return null lists, never absence of interference.

An outline check compares first and last occupied pixels in every row and
column of the rendered plate. A mismatch withholds the visual location, not
the measured geometry discrepancy. It can indicate real edge damage as well
as misregistration. No automatic realignment is performed. Circular outlines
cannot establish clocking: the installed frame and nominal pattern are still
required. These comparisons do not support photographs.

`projected_intrusions` is a separate deterministic screen of **all** nominal
gauge discs in the incoming revision's top projection. A darkened pixel is
an interior lead only if its center is more than half a pixel diagonal inside
the gauge. Borderline changes are listed separately. `blocked_without_interior_pixels`
identifies gauge interferences that lack this visual corroboration. Null means
localization was withheld. The proposed XY point is a pixel center, not a 3D
witness. Neither a lead nor its absence substitutes for a STEP gauge.

### Separate randomized plate pilot (not part of the production score)

At `1745b5e`, the first run was invalid: a test-only fixed cutter left a
0.1554 mm floor under all seven ports in one reference. Its predictions
were frozen but the planned labels failed the gauge check. No score was
assigned. A fresh seed (1729427) used through cuts extending 1 mm beyond
both faces and checked reference gauges before inference. Six layouts with
3–8 holes varied pitch, angle, spacing, diameter and thickness. Each had a
clean copy, two single intrusions, a double intrusion and two changes away
from the ports. Predictions were saved before scoring 198 STEP gauges
(port radius minus 0.20 mm). Six shallow changes projected like unchanged
controls, leaving 30 distinct image pairs across 36 revisions.

| Screen | Locations / 24 | Wrong locations | Complete doubles / 6 |
| --- | ---: | ---: | ---: |
| Frozen encoder, one ranked hole | 18 | 6 | 0 |
| Pixel difference, one ranked hole | 18 | 0 | 0 |
| All-hole interior pixel leads | 18 | 0 | 6 |

All six incorrect encoder locations were on off-pattern changes. The
all-hole screen also nominated six boundary-only leads on the narrow
intrusions. They are not interior hits. Zero wrong leads in this small
experiment does not establish specificity. This study used synthetic
registered inputs, not photographs, and tested the ranking functions, not
the incoming checker's acceptance of arbitrary reference STEP files.

The kernel reopens each STEP, collects Z levels of horizontal planar faces
and samples one midpoint per interval (at most 15). The sweep is a union of
material masks. This exposes webs as thin as 0.035 mm in these trials. The
projection discards depth and can hide missing material. Sloped and curved
changes need not create planar events. Neither empty pixels nor a low
response prove clearance. The independent checks use a 2 mm radius solid
gauge per station and both directions of full-volume difference against the
nominal plate. These checks share the same CAD kernel, not the vision code.

An isolated offline worker sees aligned 280 px images only, nominal first.
Each `.f32` stores little-endian cosine distances in batch order (excluding
the reference), two levels (8 and 16), 20 rows and 20 columns. Ranking uses
the mean of both levels. The pixel baseline averages absolute unit-scale
RGB changes over the same 14 px patches. The raw peak is mapped to a station
only within bore radius plus half a patch diagonal. After observing two
off-station peaks, a second rule averages responses within 21 px of every
design station and ranks these means. Both original and ranked results are
reported. The floor of 1e-5 is for numerical noise, not calibrated confidence.
These design choices draw on local feature comparison (PatchCore, Roth et al.,
CVPR 2022; WinCLIP, Jeong et al., CVPR 2023) and position-aware comparison
(PaDiM, Defard et al., arXiv:2011.08785); this is not a reproduction.

The ranking methods must agree and the nominated station must interfere
with its solid gauge. Missing material vetoes any recut. Without the model
there is no edit. Each eligible copy gets one nominal cylindrical recut,
never a second. After STEP reimport the candidate must be a single intact
solid, pass every gauge and have zero measured added and removed volumes.
The original, attempts, vetoes and rejected partial repairs remain available.
These results are not machining instructions or manufacturing qualification.

## Observation versus decision

* `visual.json` preserves the full-frame paired trials, then scores a second set
  of literal shape/color questions on saved feature crops. A focused pair counts
  only when both images are right in both A/B orders. Identical crop pairs are
  counted separately in the distinct-pair denominator. This is a development
  benchmark, not a holdout. A white stripe cannot prove clearance under motion.
* `reference_check` compares one fixed image and prompt, choice, token count
  and three next-token logits (maximum absolute difference below 0.05). The
  second implementation independently evaluates patch extraction, projection,
  rotary encoding, attention, activation and text layers in NumPy. It shares
  the checkpoint, normalization constants, prompt template and ASCII tokenization
  conventions. A second comparison uses frozen external Transformers 5.24.1
  `Mistral3ForConditionalGeneration` logits on the Compact keeper crop. The
  calibration used CPU FP32 eager evaluation of the same BF16 parameters,
  `tokenizer.json` via the reference tokenizer, the checkpoint processor's
  normalization and the exact forced answer prefix. It matched all 163 input
  IDs, 100 projected image vectors (relative L2 error 1.38e-6 or less) and
  the three option logits (maximum absolute difference below 8e-6 in the
  calibration run). Production checks that exact model-input digest, token
  counts and logits within 0.005. A changed input is not a calibration match.
  This does not verify other prompts, chat formatting, arbitrary resizing or
  open generation. The external runtime is not required by the project.
* The controllers share one checkpoint. They select from bounded menus; they
  cannot run arbitrary code or approve geometry. `interfaces.json` records the
  nominal installed graph; the separate graph in `Concept` includes the clip.
  `investigations.json` stores role-local observations, unknowns, load and fit
  constraints, decision prompts, logits, requests, evidence hashes and stops.
  Prior answers are scoped to a role, not a consensus. The controller may force
  a required measurement or motion check. It records a fallback if the model
  picks C when only two tool options are available. Quantitative calls read
  evidence from the independently measured STEP, not pixel estimates. C or
  inconsistent observations cannot become a positive conclusion.
* `components.png` uses assembly identity rather than face coloring. White is
  empty on sections. Red is a raster overlap, not an interference volume. The
  raised-plate challenge preserves the old image separately. Depth is relative:
  light is nearer, dark farther. Unseen faces and limited fields remain unknown.
  The floor section uses a field four times the design tip clearance. A fresh
  concept section tests visibility without exposing the original classification.
* `challenges.json` records the separate mandatory controller checks, including
  three parallel floor sections sized from the measured clearance, tool access,
  first interference, protected-member comparisons and interrupted removal.
  The first model action is counted as quantitative only for an explicit motion
  or measurement choice, never for a fallback or a controller action.

## Model transfer

`Benchmark` contains synthetic single-solid fixtures, **never BOM entries**.
Each family includes correct, missing, blind, displaced, undersized and bridged
bores. A cylinder gauge on reimported STEP provides the label. The bore
centerline and required opening are given, so the test is not free localization.
The first four families train a ridge classifier on six fixed section features;
logistic optimization adapts that classifier, not the Ministral checkpoint.
The other four families test both heads and the existing local visual scorer.
The latter sees a section and width specification, not a filename or label.
Exact STEP duplicates and train/test raster duplicates are rejected. Frozen
fixtures are reusable regression cases, not a continuing source of unseen data.
Do not tune on their scores. An abstention earns no recall credit. A false
clear means a defective opening was classified as unobstructed. The localization
score tests whether a deterministic material-mask witness lies inside the known
injected obstruction. Neither visual model is given credit for that witness.
`Benchmark/misses.json` separately binds each Ministral false clear to the
single-bore STEP and the original benchmark digest. Candidate points are
rechecked in the solid with the same point and cube checks as the port search.
Missing or unconfirmed points do not erase the original false clear.

### Blind three-port search

`PortSearch/search.json` is a separate localization challenge, not a replacement
for the frozen bore scores. Each of three geometries includes one unobstructed
coupon and one obstruction at each of three positions. Every image stacks the
same three section planes (Y = −1, 0, +1 mm from top to bottom). An off-axis
intrusion is absent from the center section by design. The question supplies
neither the obstruction location nor gauge values. The model chooses left,
middle, right, all open, or unclear. It must agree under reversed substantive
options or abstain. A wrong location counts as detection but not localization.
Both per-order scores and the combined result are recorded. This is a fixed
synthetic three-way search, not general 3D localization.

The separate development follow-up was designed after the whole-image trial.
It locates all three mouths on the top rim of the first strip without using
the gauges, then magnifies each window horizontally by four. The same model
answers the literal bar question in both orders once per distinct tensor, not
once per occurrence. A single disputed answer or multiple positive windows
make the coupon inconclusive. All three windows must agree on absence before
the combined answer is clear. This uses the same fixture set; it is neither
an independent test nor permission to discount the original model misses.

`PortSearch/transfer.json` applies the frozen ridge and adapted weights from
the single-bore benchmark to all three passages in all three strips. Mouth
centers and half-widths are estimated at the top edge of each strip, not from
the gauge labels. Each strip is resampled into the original feature frame.
The maximum logit over the three planes determines each port's prediction;
multiple positive ports give an abstention. This is a development test on
known layouts. It does not demonstrate arbitrary bore or diameter inspection.

A separate image-only algorithm finds persistent walls and transverse bridges
without supplied bore axes. Its proposed pixels are mapped to XYZ and checked
against both the gauge envelope and the reimported solid, using point containment
and the common volume of a 0.02 mm cube. The independent cylindrical STEP gauges
determine the reference answers. Absence of a raster hit never proves clearance.
Verification regenerates the fixtures, rechecks the samples, and reconstructs
each classification batch. These coupons are not assembly parts.

## Engineering scope

* `Concept/taper.step`: once a size-only solution is ruled out, a second
  experiment line-reams copies of the hub and shaft with a common tapered pin.
  This is a three-body test only, not the installed design. Reimport tests the
  theoretical seat, signed rotation, offsets, approach and overtravel. Point
  witnesses supplement near-coincident Boolean intersections: conflicting
  results are flagged, never treated as clearance. The theoretical zero-gap
  seat violates the running-fit rule. No retainer, service mechanism or loaded
  qualification is supplied. The experiment cannot be promoted.

* `Concept/probe.json` independently checks the **shaft** of the seating
  experiment, not the hub. It matches the STEP cylinder, cone and end planes,
  transforms the stored witness back into the pin frame, and checks both
  point classifications and distances to all boundary faces. Half the smaller
  of measured and analytic margins gives a conservative interior radius in
  the ideal model. Two integrations avoid the global pin/shaft Boolean:
  subtract the bore from rotated pin chords over an XZ grid, and separately
  integrate the change in occupied angular intervals over cylindrical radius
  and height. Both use 128, 512 and 1536 samples per axis. Changes between
  the last two grids and the final cross-method difference must each be
  below 0.5% of the fine chord estimate. Flag a Boolean discrepancy over 1%,
  unstable refinement or missing interior confirmation. These are diagnostic
  screens, not certified error bounds. All original results are retained.
  The High-load +0.25° zero intersection contradicts a finite interior region;
  both idealized methods estimate roughly 2.648 mm³ for either sign. The
  kernel discrepancy itself is not repaired. Do not infer loaded response.

* `counterexamples.json`: separate signed STEP rotation probes for shaft/pin
  and pin/hub, plus physical removal samples. A bracket spans a change across
  1e-6 mm³ common volume, not exact zero contact. Do not add the spans as an
  assembly backlash rating. The fit calculation compares a necessary loose-fit
  limit with the original clearance and uncertainty minimum. Clip opening is a
  kinematic demand. The cantilever analogy does not model curved-clip yield,
  tool access, fatigue life or field installation. The revision stays separate.
* `assembly-contact.json`: reimport and tetrahedralize each unique solid;
  translate verified station exemplars. Assemble independent polynomial
  displacement fields on each body using the T4 strain energy. Solve both
  torque directions plus axial load with discrete unilateral stops, a tied
  thread approximation, prescribed initial closure and a restrained plate rim.
  Compare two basis orders and three offset/closure cases. The closure scale
  is **not** a calibrated bolt tension. Residual checks do not establish mesh
  convergence, contact coverage, stress accuracy, fatigue safety or the actual
  boundary conditions. No reduction of conservative single-lug requirements.
* `machining.json`: integrate idealized center clearing, circular tool envelopes
  and mouth chamfer over two axial step sizes; compare with orbit only. The
  simulation does not include cutting loads, fixture motion, ramps or a machine
  controller. No machine-ready code is emitted.
* `*-pmi.step` are separate experimental AP214 copies of the nominal hub and
  plate with cylinder size entities and study tolerances. The worker compares
  both Boolean differences after reimport. That checks geometry, not PMI
  interoperability or GD&T correctness. The original part files remain the BOM
  references. No datum approval, semantic certification or production drawing.

`reviews.json`, `findings.csv`, `metadata.json` and the archive manifest link
the evidence. The review package, measurements and model scores have **no
manufacturing release authority**. Human review, process validation, materials,
tooling and physical tests remain necessary.

`qualification.json` binds external evidence requests to each STEP revision and
the current findings. `qualification.csv` is a blank worksheet. Fill a separate
copy; do not alter the archived evidence. A filled worksheet is not an approval,
and it is never read back as permission to release a design.