# Hexera CAD Generation

## Run the complete flange workflow

```sh
./data-gen production
```

This is the single entry point for the two current coupling designs. It builds
from checked-in dimensions, exports finished STEP, runs the engineering screens
and an offline visual reviewer. **Hexera-Run/index.html** shows the current
attempt from build start, including failed attempts. `Hexera-Run/metadata.json`
has the inputs immediately. As soon as the build completes, the live page
links both nominal STEP drafts, installation records and dimensions while
inspection continues. Final package metadata requires completed checks.
Open **Hexera-Output/index.html** for the last completed default package.
Launching from the checkout's parent uses the checkout for both shortcuts;
elsewhere they live in the invoking directory. No extraction required.

| Inside `Hexera-Output` | Contents |
| --- | --- |
| `Compact/assembly.step`, `High-load/assembly.step` | Nominal CAD in mm |
| `metadata.json` | File index, loads, units, hashes and verification cases |
| `*.step.json` beside each STEP | Assembly, part or verification metadata |
| `construction.json`, `BOM.csv`, `Placement-mm.csv`, `Plate.svg` in each design | Recipes, quantities, instance offsets and inspection drawing |
| `Verification/` in each design | Five additional size/height cases per design |
| `engineering.json`, `visual.json`, `conflicts.json` | Checks, predictions and disagreements |
| `reviews.json`, `findings.csv` | Six review records, evidence and actions |
| `investigations.json`, `interfaces.json` per design | Reviewer prompts and actions, assembly relationships and requirements |
| `assembly-contact.json`, `counterexamples.json` per design | Reduced-order 3D assembly response and before/after first-interference probes |
| `machining.json`, `hub-pmi.step`, `plate-pmi.step` per design | Geometric pocket simulation and separate dimensional study copies, not manufacturing release |
| `Benchmark/benchmark.json` | Isolated 48-fixture bore challenge; these STEP files are not parts of either design |
| `PortSearch/search.json` | Blind three-port localization, reversed choices, three section planes and independent STEP witnesses; test coupons only |
| `PlatePilot/pilot.json` | Adaptive depth sections, visual features vs. pixels and one-cut recovery trials. All copies, including rejected repairs, are quarantined. |
| `Concept/candidate.step` in each design | Unapproved alternative with a separate sidecar and section; never use the baseline BOM for it |
| `Hexera.zip`, `SHA256SUMS` | Portable package and file checksums |

The shortcut tracks the last fully reviewed default run, **not approval**.
Incomplete runs and `--output` runs don't update it. The printed `directory`
retains the build, status, ZIP and `review/` for that specific run.

No prior benchmark directories, individual stage commands, API credentials
or paid inference are needed. Each default production invocation creates a
fresh private run under `artifacts`.

### Check a portable production review

`./data-gen cad-package-check Hexera-Output/Hexera.zip` checks the current
production format without extracting files, running CAD or loading weights.
Supply `--sha256` followed by an independently received digest to also check
the ZIP identity. Without that, internal consistency does not authenticate a
sender. The checker validates payload hashes, STEP sidecars, review IDs,
plate maps, taper evidence, dashboard links, findings, the original blank
worksheet and revision-specific requests. An older or standalone pilot ZIP
is not a current production review. Exit 0 is **not** engineering approval.
Production checks the ZIP before publishing and reports `package_sha256`.

### Check an incoming plate without editing it

`./data-gen cad-plate-check Hexera-Output/Compact/plate.step incoming.step new-evidence`
compares a supplied single solid to the exact original Compact plate. Use
`Hexera-Output/High-load/plate.step` for the other pattern. Both must be in
the installed mm frame, with unchanged outer bounds. No automatic alignment.
The evidence directory must not exist. Add `--encoder` for optional local
patch heatmaps. The default needs no model. The result lists blocked holes
(1-based as on the drawing), added and removed volumes, and the path to the
full comparison. Exit 0 means no measured material change, 2 means changed,
3 means unresolved evidence, and 1 means an operation failed. Gauge contact
is unresolved even if a material change is measurable. A topology or frame
rejection records the failed check with null hole lists, not empty lists.
`missed_by` names pixel comparisons that showed no signal despite a measured
material change; inspect the signed material sections in `detail.png`.
`sweep_missing_signs` and `sections_missing_signs` separately track added
and removed stock. `depth-*.png` shows co-registered XY cuts before projection.
Detecting one change does not mean every change is visible. No status is
manufacturing approval. See [review evidence](docs/review-evidence.md).

### Production runtime

Use the pinned Linux runtime. The launcher respects `PYTHON`, otherwise tries
the checkout's `.venv`, then the workspace `.analysis-venv`, then `python3`.
The [local model](docs/engineering.md#local-vision-inference-experimental-no-api)
must already be installed in the standard Hugging Face cache or identified by
`HEXERA_VISION_SNAPSHOT`. Missing or invalid weights, failed color controls and
unavailable views produce a nonzero result, never an implicit visual pass.
The separate section challenge is a defect-recognition benchmark. Misses are
reported, not hidden by aborting delivery: exit zero means a package was created,
not that the model or the CAD passed. Three visual sessions use the same model.
The legacy paired score and the focused, order-checked score refer to different
questions about familiar images. The held-out bore experiment reports separate
scores for the same local model and two lightweight classifiers. See the
[evidence guide](docs/review-evidence.md) for limits, file layout and replay.
The ZIP includes the visual trace and measurements. A completed review is
**not manufacturing approval**. See [review scope](docs/viewport.md#production-assembly-review).

Hexera generates editable parametric parts from design goals, checks the
exported STEP geometry, and repairs manufacturing issues within limits you
set. The `data-gen` CLI preserves the editable source alongside measured
results. These checks do not certify manufacturability or physical performance;
the flange workflow includes local and whole-assembly sensitivity studies, not a
validated whole-assembly structural solution.

Use [`cad-product`](docs/products.md) to regenerate several parts from shared
dimensions and export both individual histories and a multi-solid STEP. Try
the [swept, tapered airfoil tooling master](examples/foil-stations.json):

```sh
./data-gen cad-product /tmp/wing-master examples/foil-stations.json
./data-gen cad-product /tmp/wing-master examples/foil-stations.json --replay
```

For a mechanical assembly, start with the [cross-drive check](docs/positive-drive.md).
`cad-coupling` builds an editable shaft, flanged hub, transverse pin and wire
keeper at two heights and checks their exported geometry. `cad-pin-escape`
can flag unrestrained plain cylinders in an existing STEP assembly. Neither
command authorizes fabrication.

Use `cad-coupling --flange` to add a [mating flange and service check](docs/flange-service.md).
The installed STEP includes the complete bolt stack. Each setting also has
a parts list, a measured plate drawing and socket obstruction results.
Add `--clamp examples/clamp-screen.json` to [check synthetic mating threads
and compare two friction models](docs/clamp.md). `--repair-clamp` keeps the
submission and tests larger bolt groups separately on preload failures.
Use `--strength examples/joint-strength.json` with `--clamp` for the
[thread shear, flank pressure and settlement screen](docs/joint-strength.md).
These are synthetic engineering assumptions, not hardware ratings.
For a separate [positive flange drive](docs/face-drive.md), `--face-drive`
adds two integral lugs and blind pockets. The lugs can transmit torque after
angular take-up; the friction-only no-slip result remains separate.
With relieved rings, `--size-lugs-25um` [sizes the lugs for a 25 µm position
error](docs/face-tolerance.md) without increasing the requested flange diameter.
The [machining study](docs/face-machining.md) separately sizes and finishes
the circular edges, then rechecks the threaded STEP and cutter access.
The [reserve and root study](docs/face-reserve.md) builds opposing size
corners and challenges the motion budget with a local elastic section model.
The [DR02 design review](docs/design-review.md) compares revised lug and
keeper geometry, checks installed access, and separates flange reversal
from free motion at the shaft pin. This is not an external sign-off.

For a [moving product](docs/products.md#installed-parts-and-motion), try
`./data-gen cad-product /tmp/aileron examples/aileron.json` or
`./data-gen cad-product /tmp/guide examples/guide-carriage.json`. Open the
neutral and limit STEP assemblies to inspect the same parts at each stop.

For a closed loop, see [four-bar control linkage](docs/fourbar.md). The
actuator angle drives the mechanism. Hexera recovers the link lengths from
the installed STEP, solves the pushrod and rocker poses, and checks the
resulting motion rather than prescribing the control-surface angle.

The [autonomous cassette study](docs/autodrive.md) tests complete model-authored
assemblies, a correction from measured packaging failures, independent checks
at two installation pitches and a separate tolerance study.

The [60-brief scale screen](docs/scale.md) measures first-pass yield across
six families. Each recipe also faces a withheld dimension change. Rebuilds,
parts and stop poses never count as additional submissions.

The offline [cassette load screen](docs/drive-loads.md) uses STEP web sections
and the measured pivot locations to compare bending, axial load, rod buckling,
pin shear and bearing pressure. The synthetic inputs are not service ratings.

The [load-driven redesign experiment](docs/load-redesign.md) gives Astra
measured stress feedback and asks it to reshape two failing arms. The offline
review compares material, geometry, motion, mass and load at both pitches.

The separate [mounting and service study](docs/mount-screen.md) checks
bolt circles, seats and tool access on imported STEP, then tests whether a
sleeve can actually travel into and out of its housing from either end.

The [bolted cartridge study](docs/bolted.md) adds a backing plate, hex-head
bolts, paired washers and nuts to each accepted cartridge. It verifies
intentional face contacts separately from shank clearances and interference.

The [helical engagement study](docs/threads.md) replaces those smooth proxies
with a matched pair in a separate export. It checks screw motion, straight-pull
interference and the installed bearing faces. These are synthetic threads,
not a standard fastener specification or a load rating.

See [engineering review workflows](docs/engineering.md) for vision packets,
requirements-to-measurement plans, static assembly fit, private reusable
recipes and the mechanical inspection diagnostics. Use
[`cad-assembly`](docs/engineering.md#static-assembly-checks-across-parameter-settings)
to check all pairs of co-registered component families and verify a scoped
replacement across their joint parameter grid. Add
[`--insert PART DX DY DZ`](docs/engineering.md#straight-insertion) to check
one straight insertion from a starting offset to the installed STEP pose,
or [`--rotate PART PX PY PZ AX AY AZ DEG`](docs/engineering.md#fixed-axis-rotation)
to check a signed rotation about a fixed world axis.
Use [`--journals`](docs/engineering.md#installed-journal-engagement) to check
installed shaft/bore overlap and both tight and loose radial clearance limits.
Use [`cad-cam`](docs/engineering.md#eccentric-cam-and-roller) for a full-turn
contact check of an eccentric disk and a translating roller.
[`cad-crank`](docs/engineering.md#offset-slider-crank) checks the stroke,
timing and full-cycle clearance of a slider-crank against a fixed fixture.
The [inspection probe comparison](docs/engineering.md#inspection-probe-architecture-comparison)
compares different drive mechanisms against a shared functional brief.
For a network-isolated model diagnostic on rendered CAD sheets, see
[local vision inference](docs/engineering.md#local-vision-inference-experimental-no-api).

## Generate from scratch

Start with a goal, not a component name. In `--from-goal` mode an agent writes
a functional brief with editable dimensions. A second, isolated request
writes hidden material and clearance checks **before** the designer starts
with an empty program. No reference part, feature tree, family list, or
example solution is supplied by the harness. The designer chooses how to
build the part and can inspect and repair its own STEP output.

For an existing pocket, the [redesign action](docs/session.md#automatic-pocket-redesign)
can round corners, widen a passage or shift an island based on measured
cutter reach. It compares editable alternatives against protected regions
and verifies both added and removed material in the exported solids.
Use [staged coverage](docs/milling.md#staged-cutter-coverage) to test a tool
change first and keep the original geometry if the tools meet both the
floor-coverage and projected residual-volume limits.
For [stepped pockets](docs/milling.md#stepped-pockets), check whether the
opening left by each cut clears the holder for later cuts. A restricted
mouth can be widened without changing the lower seat.
For [branching cavities](docs/milling.md#branching-cavities), compare
the cutting orders for pockets sharing a concave or curved opening. Set
`roughing_radius_mm` to compare bulk removal and finishing within each layer.
If no cutter meets the individual remnant limit, try [scoped mouth rounding](docs/session.md#branching-cavity-mouth-rounding)
with protected interfaces and explicit corner windows.
For a blocked holder, [branching cavity relief](docs/session.md#branching-cavity-holder-relief)
can widen one authorized mouth wall without moving the lower pockets.
If a seat is movable, [compare translating it with widening the opening](docs/session.md#comparing-seat-relocation-with-widening).
When neither move fits alone, [split clearance between both features](docs/session.md#split-holder-relief).
For unequal limits, [adapt the split to the permitted windows](docs/session.md#adaptive-split-holder-relief).
If the split leaves excess corner stock, [round the repaired opening](docs/session.md#adaptive-relief-with-corner-rounding) in the same revision.
For a blocked holder and excess corner stock together, [coordinate both edits](docs/session.md#coordinated-cavity-repair)
with separate removal and addition windows.

```sh
./data-gen cad-session examples/goal.txt /private/new-run --from-goal \
  --turns 10 --author local-v1 --command /usr/bin/python3 /opt/agent/adapter.py
```

Supply your own trusted offline adapter. **Offline by default.** `cad-openai`
and explicitly authorized live benchmark runs can use paid inference, as can
the opt-in [metered Astra vision](docs/engineering.md#metered-astra-vision-pilot),
[parametric CAD](docs/engineering.md#parametric-repair-and-generation-pilots),
[adjustable motor mount](docs/engineering.md#adjustable-motor-mount-pilot) and
[open concept comparison](docs/engineering.md#open-concept-comparison) pilots;
see [consent and limits](docs/session.md#paid-pilot).
`cad-session` and `cad-openai` support [goal-only generation](docs/session.md#from-a-goal-to-a-design)
or an externally specified task. For a generalization benchmark, use unseen
operator-written tasks and independent checks, not model-generated tasks.

Use `--candidates 3` to explore three independent designs for the same
frozen problem. Each starts empty, without another candidate’s program,
measurements or score. The total turn limit is shared, **not multiplied**.
Compare the results in `competition.json`. See [competing starts](docs/session.md#competing-starts)
and [quality limitations](docs/quality.md). The CLI has no component library,
family selector, or reference program fallback. The probe examples below
are tool demonstrations; they are never injected into a session.

Within a session, the author can [compare up to four full designs in parallel](docs/session.md#parallel-design-exploration)
with `explore`. Compare public requirements first, then trade off material,
construction complexity and tool access. `promote` remeasures a saved design;
only `submit` sends it for independent final checks.

## Screen tool access before release

For designs milled from a single solid billet, opt into the
[milling screen](docs/milling.md). It detects enclosed cavities and tests
specified straight cutter and holder approaches against the exported solid.
For axial bores and planar line/arc pockets, [discover targets and compare tools](docs/milling.md#discover-targets-and-compare-tools)
from the imported STEP. This is not a machining plan. Try the offline probes:

```sh
./data-gen cad-probe examples/milling-access.json
./data-gen cad-probe examples/discover-access.json
./data-gen cad-probe examples/pocket-access.json
./data-gen cad-probe examples/floor-coverage.json
./data-gen cad-probe examples/staged-coverage.json
./data-gen cad-probe examples/stepped-pocket.json
./data-gen cad-probe examples/branching-pocket.json
./data-gen cad-probe examples/roughing-pocket.json
./data-gen cad-probe examples/residual-map.json
./data-gen cad-probe examples/corrective-tooling.json
```

Use `--from-goal --billet-milling` to request this process in a generated
brief, or supply `private.billet_milling` on an external task.

## Evaluate generalization

Use [cad-benchmark](docs/benchmark.md) to freeze external requirements,
hidden parameter edits (explicit or sampled), independent calibration controls and call limits.
Each held-out attempt starts empty. Private scoring starts only after the
entire authoring phase closes. The report counts failed and unstarted slots,
separates first drafts from submissions, and screens verified designs for
duplicates. No benchmark tasks or reference designs are bundled.

## Screen across runs

`cad-corpus` indexes complete passing **sessions**, never templates or
unverified STEP files. It regenerates the private checks and compares
geometry across parameter settings. Use a new private directory:

```sh
./data-gen cad-corpus init /private/index
./data-gen cad-corpus add /private/index /private/new-run
./data-gen cad-corpus stats /private/index
./data-gen cad-corpus audit /private/index --pair-limit 8
./data-gen cad-corpus compare /private/index "$LEFT_ID" "$RIGHT_ID"
```

For a competition, add individual `candidate-N` directories. For a live run,
look under `design/`. Keep the original sessions: the index stores private
geometry and descriptors, not a portable backup. `review` flags potential
overlap or incomplete comparisons; `screened` is **not proof of novelty**.
Use [audit](docs/corpus.md#audit-corpus-diversity) to count exact sampled
grids and see which representative pairs still need review.
Use [compare](docs/corpus.md#compare-two-sampled-designs) to distinguish
a shared setting from a one-to-one match across two sampled designs.
See [cross-run retrieval and exploration](docs/corpus.md) for limits and
the optional `--explore-from` goal-planning hint.

## Recover and edit a STEP export

Every newly released STEP carries its accepted construction history and a
measured face/edge graph. A matching
`.step.json` companion is written alongside it. With the offline environment
below, try copying **just the STEP** to a new location:

```sh
mkdir -p artifacts
cp /private/new-run/model.step artifacts/copied.step
./data-gen cad-history artifacts/copied.step --replay > artifacts/history.json
./data-gen cad-history artifacts/copied.step --probe > artifacts/edit.json
./data-gen cad-probe artifacts/edit.json
```

The attachment is a data-gen extension, not a vendor-native feature tree.
Keep the companion: other tools can strip STEP comments. The accepted program
and public design intent travel with the file; review them before sharing.
See [history format and replay limits](docs/history.md).

## Compare two STEP revisions

`cad-diff` compares single solids in the same coordinate frame. It reports
added and removed volume separately, overlap and the largest residual's
location. Without a policy, a pass means the measurement succeeded, not
that the designs match. To check that a larger bore removes material only
inside a specified cylinder, try:

```sh
./data-gen cad-diff /private/original.step /private/larger.step \
  --policy '{"windows":[["z",0,0,-29,34,10]],"mode":"remove","minimum_change_mm3":1}'
```

With windows, reported residual locations refer to material **outside** them.
A failed policy or unverified comparison exits nonzero. The same rules can
protect [unrelated geometry across parameter edits](docs/session.md#check-which-material-an-edit-may-change).

## Reference-free agent sessions

`cad-session` accepts an external task, not a catalog key. An operator-supplied
offline adapter chooses the construction, measurements, edits and submission.
`cad-probe` is the standalone measurement tool. See [protocol](docs/session.md).
Neither command includes a model or contacts a provider.

After a build, an agent can [batch 2–4 independent previews](docs/session.md#parallel-previews)
in one turn. Compare public settings or try edits without changing the current
design. `repair` and `fit` also measure competing patches in parallel after
validating the incumbent. Run `"$PYTHON" -B -m ops.batch_bench` for an offline
comparison against sequential previews.

For a bored plate with editable edge fillets, try
`./data-gen cad-probe examples/finished-plate.json --sheet /tmp/plate.png`.
For sequential pocket fillets, external rounds and chamfers with a tool
clearance check, run `./data-gen cad-probe examples/sequence.json --sheet /tmp/sequence.png`.
See [edge selection and finishing](docs/session.md#edge-selection-and-finishing)
for the supported geometry, independent finish requirements and limits.

For a constrained round-ended slot, run
`./data-gen cad-probe examples/arc-slot.json --sheet /tmp/slot.png`.
The [curved sketch](docs/session.md#circular-arc-sketches) uses a driving
radius and tangent joins; separate box and cylinder gauges check the cut.

For [editable cubic Bézier profiles](docs/bezier.md), run
`./data-gen cad-probe examples/bezier.json --sheet /tmp/bezier.png`
or `./data-gen cad-probe examples/bezierturn.json --sheet /tmp/turned.png`.
The first solves tangent handles, the second revolves a curved section.
`required_cubics` checks complete STEP edges and optionally limits curvature.

For an editable 3D route with two tangent bends, run
`./data-gen cad-probe examples/sweep.json --sheet /tmp/sweep.png`.
The [round sweep](docs/sweeps.md) can add a bar or tube, cut a passage,
or define a gauge. This example checks a continuous bore and a specific
outlet bend against the reimported STEP.

For a [variable-section loft](docs/lofts.md), run
`./data-gen cad-probe examples/loft.json --sheet /tmp/loft.png`.
Edit the height or inset of the middle polygon. `required_sections` checks
the area, centroid and topology of a plane cut through the finished STEP,
without requiring the design to use any particular feature.

For a [guided curved loft](docs/skin.md), run
`./data-gen cad-probe examples/skin.json --sheet /tmp/skin.png`.
Edit the intermediate width and guide slopes independently. Check the
waist section, an intact cubic rim and the imported side panels.

For [rational profiles and ruled NURBS surfaces](docs/nurbs.md), run
`./data-gen cad-probe examples/nurbs.json --sheet /tmp/ellipse.png` or
`./data-gen cad-probe examples/nurbs-profile.json --sheet /tmp/profile.png`.
The first varies a true elliptical throat and checks side-panel radius.
The second edits a knot and a weight without moving the control polygon.

For a [shell with an editable side port](docs/shells.md), run
`./data-gen cad-probe examples/shell.json --sheet /tmp/shell.png`.
The shell operation hollows the stock inward. `required_walls` checks
specified material intervals on the final STEP, after the port is cut.

With `data-gen/features/2`, a single named cut can describe a row or bolt
circle. Change the count, pitch or hole diameter without rewriting individual
cuts. The [runnable probe](docs/session.md#session-feature-language-data-genfeatures2)
uses degree-based formulas and `repeat`, then locates a cylindrical face on
the reimported STEP by its centroid.

Sessions map expanded operations back to source features, report invalid
feature indices and let the agent restore earlier builds or edits. Submission
preserves the editable program. Only then does the evaluator rebuild the
parameter grid against private gauges; a preview pass is not acceptance.

### Constrained sketches on arbitrary planes

```sh
mkdir -p artifacts
./data-gen cad-probe examples/constrained-slot.json --sheet artifacts/window.png
"$PYTHON" -B -m ops.sketch_sweep --seed 47831
```

The example solves a rectangular window centered on a side plane. Change
`width` or `height` to resize it symmetrically without moving the center.
The solid is checked using separate material and clearance gauges. The
[constraint protocol](docs/session.md#constrained-sketches) also supports
inclined planes and full-turn radial sections. The offline sweep compares 64
randomly oriented solids with independent rotation matrices and analytic
volume, surface area, center, topology and bounding-box expectations.

### Inspect and repair a real STEP export

```sh
mkdir -p artifacts
./data-gen cad-probe examples/offset-bore.json --sheet artifacts/offset-bore.png
```

![Three measured sections of a blind, offset hole](docs/offset-bore.png)

This intentionally fails. Left to right: X, Y and Z cuts. Navy is material;
red obstructs the requested bore; cyan marks material missing from its rim.
The central section shows the blind floor. These are plane intersections
with the reimported solid, not projections of the construction tools.

In a session, `repair` compares proposed edits, while `fit` searches up to
512 combinations of dimensions or formulas. Only actual STEP measurements
can promote a shortlisted candidate; neither pixels nor sampled points can.
See [search protocol, evidence and limits](docs/session.md#measured-repair).

## Offline environment and tests

Use Linux with Python 3.11, the pinned `requirements.txt`, Gmsh runtime libraries,
Ruff, `/usr/bin/prlimit` and `/usr/bin/bwrap` with namespace isolation enabled.
Set `PYTHON` to the absolute interpreter in your environment. From the checkout:

```sh
mkdir -p artifacts
./ops/ci.sh
```

After publishing a reviewed commit, run `./ops/verify-main.sh` from a clean
checkout. It checks GitHub's HEAD and main against local HEAD, clones the
published revision, runs CI locally in that clone and checks the remote again.
It needs GitHub read access and the same absolute `PYTHON` path as CI. This is
not a server-side required status check.

Use new output directories. The offline broker’s simulator is a fixture
provider for accounting tests, not an engineering simulator. Older files
that need deleted Python recipes are covered by the [migration notes](docs/history.md#legacy-exports).
