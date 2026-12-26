# Offline STEP inspection

## Production assembly review

`./data-gen production` runs the assembly reviewer by default. The two nominal
threaded STEP compounds, not a stock model or saved gallery, supply the pixels.
The builder checks both heights and nominal/tight/loose sizes. No preexisting
benchmark evidence is needed. Visual sampling is limited to the nominal height
at nominal size. This workflow does not replace the separate part-session gate.

The offline, hash-pinned Ministral adapter uses bounded multiple-choice actions.
It receives RGB pixels and a question, not CAD files or engineering verdicts.
After red/blue controls it selects a material section from the assembly view,
answers a question on that section, selects an isolated member or a rotated
assembly view and inspects the result. The other two sections are mandatory
backstops and are interpreted separately. The section colors are by member;
small gaps can disappear in a 192-pixel raster. The model is not a free-form
CAD author. Its answers are advisory, can be wrong or unclear and never
override an engineering failure. If the model calls the formed keeper path
open and STEP interference blocks it, the report highlights the false clear
and records the correction in `conflicts.json` without rewriting the original
prediction. No external calls.

Production repeats each of the three section questions on an original and a
controlled change (omit pin, substitute straight blank, close lug gap). The
classifier sees only pixels and the question. Both labels must be correct for
credit. A failed control removes any basis for trusting this model on that
interface; even six correct pairs are not a qualification. Three separately
prompted sessions (assembly, geometry, machining) then select an isolated part
view from each interface. The controller sizes the field to the part, uses the
answer and nearby unresolved triangles to choose a close-up, axial depth
check, reverse cut or opposing
section. These two initial observations seed a second, stateful investigation
with at most five additional actions. All share the same checkpoint, not
independent model votes. Scores and inputs are in `visual.json`; subsequent
evidence requests are in `investigations.json`. See [review evidence](review-evidence.md).

The archive contains a browser report, all twelve assembly variants, one exemplar
per part type in installed coordinates, inspection sheets, BOMs, images, tool
choices, raw model scores and engineering evidence. `review_package_created`
means the workflow finished, not that every part passed. `incomplete` means a
stage failed. All outcomes retain HOLD. Worker intermediates stay in the private
run directory; share only the archive if appropriate. The archive includes
construction recipes and stock histories. These are **not** histories of the
finished solids. Threaded hardware includes synthetic thread dimensions rather
than the displaced smooth stock. Apply `Placement-mm.csv` translations directly
to the installed exemplars, without first centering them or rotating them.

### Specialist evidence and revision limits

`reviews.json` collects geometry, assembly, mechanical, manufacturing, visual
and metadata evidence. The independent pixel checks target fixed section planes
and categorical colors: pin pixels at the shaft center, keeper span relative to
wire thickness and empty rows below the lug. These are not AI results, physical
distances or proof of assembly access. Every trial must visibly change its
target. Each model input batch is checked against saved images and logits.
`findings.csv` identifies the original STEP, part, requirement and follow-up.

When STEP interference and excessive input play are confirmed, one separate
concept per nominal design is regenerated with an enlarged stem, straight headed
rod and slotted clip. Its reinspection worker reloads the whole compound, matches
unchanged solids against the original signatures, checks changed pairs, tests
retention and gauges the insertion envelopes. The clip envelope excludes the rod:
it **does not** establish elastic opening, groove strength, release force or
serviceability. The concept is not a replacement assembly or a qualified part.
The original size and motion requirements still apply. In particular, retaining
the 25 µm radial allowance leaves too much play at loose fit for a 0.5° budget.

The supplemental `local_3d` model is a sensitivity study of two clamped solid
lugs, not the whole drive. Linear tetrahedra approximate each cylindrical lug.
Condensed surface compliance couples unilateral radial springs over the 3.01 mm
land. Compare equal alignment with opposite 25 µm offsets at two foundation
stiffnesses. The axis is fixed, not free to float. Check mesh changes in travel,
not peak stress convergence. The fillet, flexible plate, shaft and friction are
not modeled in this study. No credit against the conservative one-lug veto.

Use the existing pinned interpreter and Linux sandbox. No graphics driver or API
credentials are required. Choose new output paths in a private directory.

```sh
./data-gen cad-view /private/part.step /private/sheet.png
./data-gen cad-view /private/part.step /private/detail.png --camera '{"direction":[1,-1,1],"focus_mm":[15,10,3],"zoom":3,"edges":false}'
./data-gen cad-view /private/part.step /private/full.png --camera '{"preset":"full"}'
./data-gen cad-view /private/part.step /private/compare.png --camera '{"direction":[0,0,1],"mode":"compare"}'
./data-gen cad-view /private/part.step /private/cut.png --camera '{"direction":[1,1,-1],"mode":"depth","cutaway":true,"detail":true}'
```

The first command writes a 3 by 2 contact sheet (front, right, top; isometric,
opposite azimuth, bottom). `direction` selects a single 321 pixel square;
it points **from the part towards the camera**. `focus_mm` defaults to the
bounding box midpoint. Width is 1.05 times the 3D diagonal divided by `zoom`
(0.25 to 32). The JSON report records the raw STEP and PNG digests, camera
basis (right, down, toward camera), width, focus and covered pixel counts.
Pixel coordinates relative to the panel center (160, 160) scale by
width / 321. Zero covered pixels means the panel missed the part. Camera
focus alone does not clip occluding material. With `cutaway:true` only mesh
fragments on the far side of the focus plane normal to `direction` remain.
This is an uncapped display clip, NOT a measured intersection or material
map. Confirm with STEP sections and probes. `detail:true` requests a 641-square
image (center 320, pitch width / 641) and finer curvature tessellation.
Both options require a single direction, mutually exclusive with `preset`.

`preset` selects `legacy` (default layout), `axis` (front/right/top then
left/back/bottom), `oblique` (eight diagonals from above and below) or `full`
(six sides plus the eight diagonals, two rows of seven). See `panel_order`
for row-major order. For critical reviews prefer full, not just the six sides.
`mode` selects studio shading (default), legacy lighting, grazing light from
left/right/above/below in image coordinates, `normals` (camera-facing triangle
normals in RGB), `depth` (nearer is brighter, normalized per panel) or `faces`
(categorical colors that can repeat). Compare opposite grazing lights at the
same pose with edges off for shallow features. A dark line is not proof of a cut.

`mode: "compare"` requires a direction. It reuses one projection for six
panels (left, right, normals; above, below, depth) with outlines off by default.
This counts as one pose, not a multi-view overview. Parallel recess floors can
look identical to stock even under all four lights. Compare depth as well;
its full contrast can represent a tiny change. Multiply `depth_range_px` by
`width_mm / side` for the visible mesh depth span, not a wall measurement.

For curved parts, try `"cad_normals":true` with a direction. This interpolates
CAD normals within a face for lighting only. It never averages across CAD face
boundaries or changes depth, silhouettes, outlines or coverage. Compare with
the default raw facets before interpreting a shading artifact as a defect.

## What the coverage numbers mean

`coverage` counts STEP-local faces that win the depth test. `resolved_faces`
requires at least 16 non-outline pixels with absolute view-normal cosine >=0.25
in one panel. Weak faces appeared but did not reach that threshold. Unseen
faces can be occluded, internal, out of frame or too small. Up to 512 IDs per
list are returned, with explicit truncation. `followups` suggests up to three
closeups aimed at triangles of unresolved faces. These can still be occluded;
try an opposite direction or a section. Never compare face IDs across edits.

Warnings include empty or <1% occupancy, cropped mesh, no resolved face, and
flat tone (pre-outline mean RGB range below 10 levels, normal for a flat plate).
Only flat tone alone is advisory. A cutaway, other warnings or unresolved faces
produce `incomplete`. `sampled` means only that the sampling checks passed:
one patch is not a whole face, and this does not establish defect recognition.
`omitted_hits` counts clustered or budget-limited topology hits, not defects.

Run `python -B -m ops.view_sweep /private/new-sweep /private/parts/*.step`
in the pinned environment to compare camera layouts with the same studio
lighting. Only combine results on identical STEP, triangle and face-order
digests. Unavailable or truncated cases make the command exit nonzero.

This is a software depth buffer over a Gmsh surface mesh, not a CAD drawing.
Dark outlines are estimated from depth and normal changes, not exact edges.
Parallel visible faces separated along the surface normal by over 0.01 pixel
pitch also receive an outline. This can expose an otherwise flat-looking
pocket without adding a seam to a continuous tilted plane. It cannot reveal a
hidden underside or measure the step. Compare opposite views and depth.
Fine details may be invisible; zoom alone does not refine the mesh. Inputs
over 32 MiB, more than 50,000 entities, more than 100,000 triangles or workers
exceeding 40 seconds are unsupported. If the requested fine mesh exceeds
100,000 triangles, the worker tries once at standard mesh density, retaining
641 pixels. `detail_limited` flags this downgrade and forces `incomplete`.
A failed view is never a clean result.

## Author feedback

On `cad-session` with a single supplied task, put `--visual-feedback` before
`--command`. The offline adapter can include `"camera":{}` or the options
above in a build, inspect or edit. Decode `feedback.viewport.png_hex` with
`bytes.fromhex` and provide that PNG to the local vision model, not its hex
representation as text. The turn retains `view.png` and `view.json`. If
`feedback.viewport.status` is `unavailable`, no image was obtained. Inspect
the observations, check measurements and request an edit or restore before
submitting. This protocol supplies evidence, not an automatic vision model.
No paid transfer, batch images, generated briefs or competing starts in this
mode. `visual_evidence` records the latest request's assignment, revision and
preview digests when available. Editing without a fresh view marks the evidence
`reinspection_required`. This is advisory, not approval of all parameter settings
or of the final annotated export. Existing hidden checks and release criteria are unchanged.

For an additional offline submission gate use `--require-visual-sample` (implies
`--visual-feedback`). The latest camera request must be a `sampled` multi-view
overview of the active revision at the first value of each public parameter.
Otherwise submission stops with `visual_sample_required`. Request the overview
again after a detail view or edit. A part with internal faces may never meet
this strict exterior-only policy. It cannot certify suitability for manufacturing.

## Independent offline reviewer

`cad-session TASK NEW_DIRECTORY --author NAME --reviewer ABSOLUTE_SCRIPT
--turns 8 --command ABSOLUTE_EXECUTABLE ...` enables the author camera tools
and a separate submission gate. Supply a trusted standalone Python reviewer
(up to 1 MiB) distinct from the task and author files. The script is frozen
at launch. Each call gets a new offline sandbox with the pinned runtime and
review script only, 120 seconds, and at most 4096 bytes of JSON output.
Do not store tasks or answers in shared runtimes. No network, paid dispatch,
other starts or generated briefs. Process separation does not imply different
models, and no vision model is bundled.

On `submit`, rebuild the nominal geometry with no private gauges. Send the
reviewer one JSON object via stdin: `instructions`, public `brief`, `parameters`,
`spec` (bounds and nominal values), `images`, and `can_request_view`. Images
contain `png_hex`, pose, panel order, coverage and status, not the program,
author feedback, analytic defect predictions, private checks or their results.
Decode PNG bytes and pass them as images, not text. The first image is `full`.
The reviewer can return one camera request, for example:

```json
{"camera":{"direction":[0,0,1],"mode":"compare","detail":true}}
```

The next request contains both images. A direction is mandatory for the extra
view; `extended` is not allowed. Final responses have exactly one of these forms:

```json
{"verdict":"suspected","code":"missing","image":0,"panel":"top","pixel":[160,160]}
```

```json
{"verdict":"no_issue_observed"}
```

```json
{"verdict":"unverified"}
```

Allowed codes: `missing`, `unexpected`, `misplaced`, `wrong_size`, `blocked`,
`thin`, `other`. The zero-based pixel is local to the named panel. Only a
validated suspicion and its camera frame go back to the author in `feedback.review`.
The author can measure, edit or restore an earlier revision, then submit again.
Each submission consumes one author turn. Allow up to three review rounds
(at most six additional reviewer calls). Repeated programs and identical
nominal STEP payloads cannot buy another verdict. No automatic edits.

Empty images, a downgraded detail mesh, malformed replies and adapter failures
block release. A reviewer cannot clear an incomplete overview, even with a
closeup. This deliberately excludes many internally complex designs. Review
with `cad-session` only covers nominal geometry. The resumable `cad-review`
workflow also offers [variant inspection](engineering.md#reviewing-parameter-variants).
Hidden checks still cover the entire grid in both workflows.
Each submission turn stores private `review.json`, the rebuilt preview, PNGs
and reports under `review/`. `result.json` records `reviews` separately from
author-requested `visual_evidence`. The final review must match the active
revision, images, raw STEP and the independently rebuilt nominal STEP (ignoring
only exporter time) before release. This is neither a manufacturing sign-off
nor proof that the adapter actually interpreted the pixels.

### Protect material outside a repair

For reviewed sessions add `--repair-scope /private/scope.json` before `--command`.
Use a private operator-provided edit policy separate from the task, adapters
and shared runtime. Example for removing material near a bore in a 6 mm plate:

```json
{"windows":[["box",11,6,-1,8,8,8]],"mode":"remove","minimum_change_mm3":1}
```

After a suspicion and a later accepted review, the evaluator rebuilds the
**first reviewed** program and compares it with the final STEP at every public
parameter setting. Only the evaluator sees the policy. Changes outside the
windows, wrong direction or insufficient change block release. A failed
rebuild or inconclusive comparison cannot pass. See private `repair-checks/audit.json`
for completed comparisons; the run may stop at the first failure. This is a
constraint on the net repair, not intermediate trials. A design accepted on
its first review has no repair to compare. A window does not protect anything
inside it: keep windows tight and retain independent requirements. This does
not replace `edit_scopes`, which compare parameter settings of one program.

### Shuffled visibility diagnostic

From the checkout run the pinned `python -B -m ops.visual_trials generate NEW_DIR`.
Read the public brief and studio sheet only. Record a row-major JSON list of
12 class names or `uncertain` in `first.json`. Then add the depth and underside
sheets and record `second.json`. Keep `private.json` away from reviewers and
run `python -B -m ops.visual_trials score NEW_DIR` only after both predictions
are fixed. This is a manual protocol, not access control. It repeats each of
six shallow-pocket variants twice, not 12 independent designs. It measures
visibility, not industrial defect accuracy.

### Mechanical repair diagnostic

Run `python -B -m ops.review_trials generate NEW_DIR`. Give the reviewer only
`brief.json` and the four sheets. Each row is one design; columns follow the
listed views. Keep `private.json` and the fixture code separate. Each family
contains a control and three variants of a designated machining operation.
Record four decisions per family in row order in `answers.json`, a JSON object
keyed by family. Decisions are `"keep"`, `"uncertain"` or an object such as
`{"code":"misplaced","cut":["z",17,0,-2,12,3]}`. A cut replaces the designated
operation (or adds it if missing); it is not applied on top of a defective cut.
Use literal box or Y or Z cylinder primitives in mm. Freeze the answers before
running `python -B -m ops.review_trials score NEW_DIR`.

The scorer reports diagnostic labels separately from repair success. It rebuilds
STEP solids and measures both directions of material difference from the target,
plus changes outside the fixture's allowed repair window. An exact recovery
requires zero measured symmetric difference and zero outside change. This is a
manual shuffled exercise with known editing affordances, not a held-out test of
an autonomous model. The labels and the intended programs are not independent
sources of engineering requirements.

For a separate **reviewer-only** run, use `python -B -m ops.review_trials
review NEW_DIR --reviewer ABSOLUTE_SCRIPT`. The same 16 nominal designs are
shuffled and sent individually through the sandboxed review protocol with a
full overview and at most one extra camera. The operator must keep labels
and fixture code out of the adapter and shared runtime. Predictions close
before scoring. `detected` counts suspected defective parts, `correct_code`
also requires the issue category, and `missed` counts explicit clearances of
defective parts. `abstained` and `unavailable` are separate, not successes.
`coverage_blocks` overlaps raw judgments: it counts clearances overridden by
the visual sampling policy. An unavailable review makes the command exit
nonzero. This mode scores decisions, not proposed cuts or pixel localization.
The manual scoring mode counts failed builds and indeterminate comparisons
as `unverified_repairs`, never exact recoveries.

For a scripted pixel baseline, pass the absolute path of `ops/review_control.py`
as `--reviewer`. It requests an aligned depth detail, measures background
or recessed pixel spans and compares them to four hard-coded drawing
requirements. It is specific to these fixtures and the internal PNG encoder,
not a trained model or a general reviewer. Do not use it as a release policy.

Replace `review` with `loop` for a full four-turn session per fixture. A
scripted author starts with the test design and applies a fixed correction
from the drawing **only** upon a reviewer suspicion. The reviewer sees the
new STEP again. Private material and void probes, repair windows and full
session checks apply before export. The benchmark then independently compares
each released solid with its target. `wrong_releases` distinguishes a missed
requirement from a blocked submission. The command exits nonzero unless every
control was preserved and every defect recovered. This isolates the review
trigger and repair safeguards, not a model's ability to invent corrections.

Run `python -B -m ops.review_limits NEW_DIR --reviewer ABSOLUTE_SCRIPT`
to separate small dimensional deviations from blocked passages. Optional
`--sizes 0.2 0.5 0.8 1.5` specifies the offset of the flange mounting hole,
diameter reduction on the bracket, and slot width increases on fork and
sleeve, all in mm. The test includes four controls and eight blocked cuts.
Each trial is checked against the target by STEP difference after predictions
close. These synthetic deviations are test labels, not manufacturing tolerances.

## External localization audit

```sh
./data-gen cad-defect-audit /private/dataset/answers/CAMPAIGN/manifest.json /private/new-audit
```

Use a trusted external campaign outside the checkout and shared runtimes.
Do not import its source or install its dependencies. Each fresh worker sees
only one anonymous STEP in its working directory. It ranks small entities
by characteristic length divided by the bounding diagonal and a kind-specific
threshold (1.5% for cube root of volume, 1% for square root of area, 0.4%
for edge length). Up to eight centers of mass, spaced by more than 0.4% of
the diagonal, direct inspection. These points need not lie on material.

The evaluator hashes inputs and closes `predictions.jsonl` before opening
answer files. A failed import or integrity check prevents a complete score.
`score.json` reports one-to-one maximum matching of points to labeled boxes,
not operator classification. `by_operator` is [localized, labels]. Review
`findings` and `controls_flagged` alongside recall. Controls are unique
reference files, not certified good designs. Separately, `paired_*` removes
same-kind findings within 0.00001 mm of a reference finding, assuming a shared
frame. This comparison is not blind; coincident edits could be suppressed.
Neither mode establishes manufacturing suitability or visual critic accuracy.

### Optional extended screen

Use `--extended` on `cad-defect-audit` or `"extended":true` in a camera.
The unmodified baseline stays in `findings`. `extended.review` prioritizes up to
four enclosed shell bounding-box centers per file, then the first verified
thin material interval, then baseline locations. It merges locations within
0.00001 mm so coincident evidence cannot stand for two defects. The separate
`nearby` list revisits up to four small features using half the smaller local
feature size as a spacing limit, capped at the baseline spacing. It is not
included in the primary score. `files_with_omissions` counts files with hits
outside the primary queue, including clustered hits. `review_budgets` reports
both one-to-one localization and the number of candidate points reviewed at
each per-design limit. Those limits are not universal guarantees.

The wall screen checks a single body's planar, cylindrical, toroidal and conical
supports below 0.5 mm. It tests opposing normals and intervening solid material,
not merely face separation. It stops on the first witness, not necessarily the
thinnest wall. Other supports can be skipped; check `other_faces`. Multi-solid
wall checks and kernel failures are unverified. An ambiguous shell result has
`inner_shell_count:null`, not zero. Enclosed shells may be intentional and a
box center need not lie in a void. These signals are independent of the visual
sampling status and do not replace the task-specific engineering requirements.