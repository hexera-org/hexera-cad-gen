# Engineering review tools

Use the pinned interpreter and a private output directory, outside shared
runtimes. The tools are offline except for explicitly authorized paid pilots.
None certifies manufacturing, structural
strength, tolerances under load or real-world motion.

## Measurement planning

```sh
./data-gen cad-plan examples/measure-plate.json --program examples/measure-program.json --task-out /private/planned.json
```

Provide public `brief`, `bounds` (min XYZ followed by max XYZ) and `parameters`.
The planner compiles explicit sentences in mm independently of any program.
This is controlled English, not an unrestricted prose interpreter. Separate
sentences by period, newline or semicolon. The following are supported:

* `Plate 30 x 20 x 6 mm` checks the supplied envelope dimensions, not stock fill.
* `Through bore diameter $diameter mm along Z at (15,10) with center tolerance 0.02 mm and diameter tolerance 0.04 mm`.
  Use a literal or parameter for diameter, and the two coordinates in XYZ order
  skipping the bore axis. Enumerate all through bores on each tested axis. Both
  rim positions, wall geometry, diameter, opening count and a guaranteed clear
  core are checked. All driving dimensions must be exercised.
* `Keep a clear passage diameter 3 mm from (15,10,6) to (15,10,0)` checks an
  axial cylinder of empty space, not flow or connectivity beyond that segment.
* `Keep material box 5 x 20 x 6 mm at (0,0,0)` and `Keep clearance box 1 x 1 x 1 mm at (15,10,0)` use minimum-corner XYZ and positive lengths.
* `Minimum web 1 mm` tightens the existing [wall screen](quality.md).
* `Minimum section area 90 mm2 at X=15 mm` measures net material area on
  that plane. Area is summed across islands; this is not a load-path proof.
* `Mill from zmax to (15,10,0) with cutter radius 1.5 mm, stickout 8 mm, holder radius 5 mm, clearance 0.25 mm` requests a [billet access check](milling.md).

Unrecognized clauses or missing material/void requirements yield `incomplete`,
with no task export. Invalid dimensions or conflicting envelope declarations
are errors. A complete plan is a draft specification, not a passing design.
Optional `--program` checks a feature array at every declared setting; inspect
each setting's `attention` and numeric `checks`. A complete task can be written
even for a failing program, for use in a new session. Review it before use.

For free-form phrasing, `--planner ABSOLUTE_SCRIPT` invokes a trusted separate
offline Python adapter with the public clauses only, using the same sandbox
as the reviewer. Return `{"clauses":[["normalized sentence"],[]]}` with one
list per clause and empty lists for ambiguous requirements. The translated
proposal is checked against the grammar, bounds and grid. It remains
`requires_review` even if all syntax checks pass: no automatic proof that
meaning or units survived paraphrasing. Check the source-to-sentence mapping
before compiling approved wording. No `--task-out` or `--program` in this mode.

## Private recipes

```sh
./data-gen cad-recipe init /private/recipes
./data-gen cad-recipe save /private/recipes /private/session --allow-source
./data-gen cad-recipe list /private/recipes
./data-gen cad-recipe reuse /private/recipes "$RECIPE_ID" /private/new-task.json /private/new-run
```

This is **not** the geometry corpus. Saving requires permission to retain
editable source and replays the original passing session. Files are content
addressed, versioned and exclusive (directory 0700, records 0600), not
encrypted or signed. Do not share stores between untrusted users. A scoped
repair also records the first program, changed positions, removed IDs and
audit identity. Private gauges and model transcripts are not copied. Treat
all feature names and source as sensitive. Reuse starts a fresh deterministic
session on a task with matching envelope and parameter names, including new
values. It does not inherit approvals, call an author or bypass private checks.

## Fit and section comparisons

```sh
./data-gen cad-fit /private/shaft.step /private/nut.step --minimum-mm 0.1
./data-gen cad-section-diff /private/reference.step /private/part.step /private/sections.png
```

Use co-registered STEP files in a shared physical frame. `cad-fit` checks
one solid per file. It measures minimum distance, intersection and both
residuals. `contact_or_unresolved`, `insufficient_clearance`, `interference`
and `unverified` are not clear. On Boolean failure a local cube verified
inside both parts can demonstrate interference, **not** total volume.
A smooth pin can clear a nut without engaging any threads.

`cad-section-diff` compares material at up to three centers chosen from
differences in the extended inspection queues, then envelope samples. Columns
are cuts normal to X, Y, Z. Navy is common material, white is empty, red is
added and cyan removed. Each section uses 192 square samples displayed at 2x.
No marked pixels is inconclusive, not equivalence. Use `cad-diff` for actual
volume. Small-entity crops use the local characteristic length. On an open
raster contour, retry once with both models shifted by the same quarter-pixel
offset in all three coordinates; the report records the actual plane centers.
These tools do not infer intended changes or register arbitrary frames.

### Static assembly checks across parameter settings

Use `cad-assembly` with **two to four passing component sessions** in a
common mm coordinate system. Supply the `session` directory of a completed
`cad-review`, not its parent or just the nominal STEP. Example:

```sh
./data-gen cad-assembly /private/baseline \
  --part housing /private/housing/session --part insert /private/insert/session \
  --minimum-mm 0.3 --section 22 10 10 34
```

The operator keeps the inputs and output private. Each session must pass
corpus replay, including the hidden engineering checks. Equal parameter names
link components: the nominal value and set of values must match exactly
(including JSON number representation). Other axes vary independently. Fixed
components participate at every setting. Components and axes are ordered by
name, with nominal first and the remaining axis values sorted. The limit is
64 combined settings and 192 pair checks per assembly version. No sampling.

The command writes `audit.json` in a new, owner-only directory. `original`
contains every unordered pair at each setting, with the actual STEP digests,
distance and overlap evidence. A global minimum applies to all pairs. Only
`clear` exits zero. Interference or insufficient clearance rejects the fit;
contact or an inconclusive measurement prevents clearance. Invalid inputs or
worker errors can stop the command without producing an audit.

Optionally supply up to three `--section X Y Z WIDTH` requests in mm. Each
pair gets a PNG: one row per center, columns normal to X, Y and Z. Navy is
the first named part in that row's `parts` list, cyan the second, red their
shared pixels. White is empty. These slices can miss clashes. The fit decision
uses the solids, not pixel counts. Do not share private sections with an
external reviewer without separate authorization.

To check a proposed correction, repeat the baseline command with a **new**
output directory and add `--replace insert /private/corrected/session
--repair-scope /private/scope.json`. The selected part must have a confirmed
fit failure. Its replacement must pass a separate session on the same task
without dropping prior visual or variant review requirements. The
[repair scope](viewport.md#protect-material-outside-a-repair) limits net
changes at each local parameter setting. `changes` records the comparisons;
`revised` records all pairs again, including the unchanged components. Clear
pair distances cannot override a failed scope. The command neither edits
source sessions nor exports or promotes an assembly automatically.

To verify an existing audit, repeat its command and directory with `--replay`.
This reruns the component, fit and optional locality checks and compares the
audit and requested PNGs. Keep the returned `audit_id` separately if you need
to identify a specific run. This is a static separation test, not proof of
engagement, intended positioning, sealing, collision-free motion, tolerances
under load or manufacturing qualification.

### Installed journal engagement

On `cad-assembly`, `--journals /private/journals.json` adds checks for one
to six named shaft/bearing pairs (one contract per unordered pair). Example:

```json
[
  {"shaft":"pin", "bearing":"sleeve", "axis":"z",
   "station_mm":[15,10,3], "datum_tolerance_mm":0.2,
   "radial_gap_mm":[0.25,0.55], "minimum_engagement_mm":5.8,
   "shaft_radius_error_mm":0.04, "bore_radius_error_mm":0.03,
   "relative_offset_mm":0.06, "axial_float_mm":1.2}
]
```

The station is a world-space point on the desired journal axis. Its axial
coordinate must lie strictly inside both measured walls. Each centerline must
be within the datum tolerance of the station in the transverse plane. Only
complete cylindrical walls along X, Y or Z with two intact circular rims at
planar ends are recognized. The isolated worker checks each body's faces,
surface normals, rims and areas. Missing, interrupted, ambiguous or unsupported
walls cannot establish engagement. A shoulder is not part of the adjacent land.

For every installed configuration, the host compares **radial**, not diametral,
clearance with both limits. For shaft radius `s` and bore radius `b`, the gap
is bounded by `b - s ± E`. `E` adds measured eccentricity, both independent
radius errors and a bound on additional relative transverse displacement
(magnitude, not per coordinate). Axial overlap must remain adequate at both
extremes of the signed relative float. The limits are inclusive with a
0.000001 mm numerical comparison tolerance. The audit retains `static_status`,
the journal measurements and any separate path verdict. A clear path does not
override an `engagement_failure`. Replay uses the same contract and recomputes
the evidence from STEP. Scoped replacements must satisfy the same checks.

These are local installed clearance-fit constraints. The full-body static and
motion checks remain nominal: no swept tolerance stack for other surfaces,
assembly preload, contact, lubrication, wear, load or bearing life is inferred.

### Stepped spindle experiment

`ops.journal_pilot` asks for an editable spindle from a synthetic brief, not a
choice between candidate dimensions. It tests X, Y and Z installations with a
fixed head and two different plain bearings. In a new external directory,
the **paid** `canary` and `finish` stages each require `--send-synthetic
--approve-cents 47` and share one 47-cent cap. Check the canary receipt before
continuing. No retries. Only public briefs are sent; the third radius for
each bearing is withheld. The offline `score` stage evaluates the Cartesian
product of both sets of three radii. `replay` rebuilds STEP models, installed
interfaces and insertion evidence from the frozen predictions:

```sh
python -B -m ops.journal_pilot score /private/journal
python -B -m ops.journal_pilot replay /private/journal
```

The fixture generates the two sleeves, not the spindle. Scoring checks full
engagement under axial float, upper and lower radial gap under the specified
error stack, nominal insertion, and the installed profile (head and core
material, complete lands, shoulder location, face count and turned volume).
Gap centering is a design preference; acceptance uses the declared limits.
An extra split or blended face can fail this intentionally narrow benchmark.

### Straight insertion

Add `--insert PART DX DY DZ` once to `cad-assembly`. The supplied STEP
poses are the destination. The named part starts at the given **offset**
in world mm, not at an absolute coordinate. For example:

```sh
./data-gen cad-assembly /private/path-check \
  --part housing /private/housing/session --part cartridge /private/cartridge/session \
  --insert cartridge 0 -50 0 --minimum-mm 0.3 --section 22 -17 10 24
```

This moves the cartridge 50 mm in positive Y. Other parts remain installed.
At every parameter setting, each pair involving the moving part must clear
the entire translation. All static checks still apply. Without either motion flag
the command only tests the installed poses. The same insertion applies to
both versions when checking a scoped replacement.

The worker tests endpoint fits and subdivides uncertain intervals. For a
rigid translation of length `L` between measured gaps `a` and `b`, separation
can decrease by at most the distance traveled from either end. The interval
lower bound is `min(a, b, (a + b - L) / 2)` minus a 0.00001 mm numerical
guard. This must meet the requested minimum and exceed the 0.000001 mm
contact threshold. Suspect poses get full static fit checks, including
Boolean overlap. Before accepting a clear path, the host also merges the
safe travel intervals around each recorded pose and checks for gaps from
start to finish. Incomplete coverage (including the 513-pose limit per
moving pair and setting) cannot pass. Kernel or evidence errors can abort
the command. The bound assumes accurate kernel distances; the guard is not
a certified error bound or a manufacturing tolerance.

For moving pairs the top-level distances and volumes remain **installed**
measurements, `static_status` is their verdict and `status` includes travel.
`path` records a lower bound for a clear path, a failing pose, or an unresolved
interval. Fractions run from 0 (start) to 1 (installed). A failing fraction
is a witness, not necessarily the earliest collision. The private path files
hold the ordered measurements. `--replay` recomputes the path and checks
those files as well as the audit and images.

Sections of a failing pair show the witness pose when available. A clear
replacement is shown at the original witness pose for comparison. Otherwise
sections show the installed parts. The optional `offsets_mm` follow the row's
`parts` order. This checks one specified straight path, not rotation, assembly
order, sliding contact, thread engagement, or whether another route exists.

### Fixed-axis rotation

Use `--rotate PART PX PY PZ AX AY AZ DEG` **instead of** `--insert` to sweep
one rigid component about a stationary line. P is any point on the axis in
world mm. A is the direction, normalized by the host. The signed starting
angle in degrees follows the right-hand rule about A. The supplied STEP is
the final, zero-angle pose. A 90-degree hinge about Y, with +X swinging
toward +Z at the open pose, can be checked like this:

```sh
./data-gen cad-assembly /private/sweep --minimum-mm 0.5 \
  --part lid /private/lid --part boss /private/boss \
  --rotate lid 0 0 0 0 1 0 -90 --section 32 21 24 14
```

The path runs from the stated angle to zero (the same clearance test covers
the reverse traversal). No shortest-arc wrapping: a signed full revolution
is supported. Use a nonzero angle of magnitude 0.000001 through 360 degrees.
The axis and pivot stay fixed across all settings and both repair stages.
For each setting, the host bounds the rotation radius using all eight corners
of the replayed solid's measured box, plus a numerical guard. The isolated
worker cross-checks this against the imported solid and rotates fresh copies.
The furthest point travels at most radius times angular change in radians.
This arc bound replaces linear travel in the adaptive coverage test, including
the host's independent interval merge; endpoint chord length is insufficient.

Angular failure witnesses include the actual signed angle. Requested sections
rotate the solid before slicing in world coordinates. A passing replacement
is shown at the prior failure angle. `--replay` recomputes the measurements,
pose witnesses and overlays. The same uncertainty rules and 513-pose cap
apply. A prescribed sweep is not a joint solver, proof of contact, a coupled
motion check or evidence that a hinge can be manufactured.

### Inspection probe architecture comparison

`ops.probe_concepts` asks for three alternatives to drive a guided inspection
probe through one 12 ±0.25 mm cycle per turn. The first request names no
mechanism. It fixes the usable space, stock types, web, timing and objective:
least finished moving volume, then fewest custom moving pieces. The resulting
proposals were reviewed before introducing three bounded drawing schemas.
This is **not** an automatic compiler for arbitrary concepts. Only the pinned
response can enter the drawing stage; a changed proposal needs new review.

The `run`, `draw` and `revise` actions of `ops.probe_concepts` are separately
**paid**. They require `--send-synthetic` and `--approve-cents` of 16, 77
and 77 respectively and the same external private campaign root. Each stage
is write-once. `inspect` and `drawings` are offline. `revise` uses only the
pinned initial drawings and measurements. It increases required web from
1.5 to 1.8 mm, yoke straight-span spare from 0.25 to 0.6 mm, disk follower
edge margin from 0.5 to 1 mm, and tightens the link angle from 25° to 22°.
Run the offline scoring commands after their corresponding paid stage:

```sh
python -B -m ops.probe_trial score /private/probe
python -B -m ops.probe_trial replay /private/probe
python -B -m ops.probe_trial score /private/probe --margin
python -B -m ops.probe_trial replay /private/probe --margin
python -B -m ops.probe_trial stress /private/probe --margin
```

The input rotates about Z. For throw `e`, input angle `a`, and pin position
`(x,y)=(e cos a,e sin a)`, the output X coordinate is `x+p` for a centered
Scotch yoke, `x+R+p` for a spring-return eccentric disk against a flat face,
and `x+sqrt(L²-y²)` for the in-line link. `p` is the output hole location
and `L` is the link spacing. Since `L>e`, all three have extrema half a
turn apart. The yoke stroke range includes ±0.05 mm slot play at each end;
timing assumes centered joints, not a backlash model. The disk requires a
return spring strong enough to keep contact. Guide, pins, spring, clamps,
and bearings are ideal and excluded from volume. No force or cost ranking.

The verifier bounds travel, clearance to slot ends, disk contact span,
link angle, package and web over independent ±0.05 mm spacing errors. The
crank and second member are axially separated by 1 mm except for the disk
and shoe, which are tangent by construction. For the link, a conservative
package adds the half-diagonal of the end square around the pivot segment.
Nominal STEP checks independently measure bounds, complete cylindrical
walls, volume and the output hole at 24 poses, testing common volumes in
both orders. The yoke gets an R1.5 roller gauge; the disk gets a 0.1 mm
release check. These samples cross-check the analytical model, not real
dynamic tracking. Only drawings passing every gate enter the ranking.

The separate offline `stress` diagnostic rebuilds and measures both extremes
of throw and, for the link, both extremes of rod spacing in combination.
It also reports how far the crank could rotate while a stationary yoke waits
for its roller to cross the 0.1 mm gap on reversal. That is a conditional
backlash diagnostic, not a measured delay or a change to the centered-joint
ranking. Use it to flag cases where the timing assumption needs testing.

### Offset slider-crank

`cad-crank` takes four single-solid STEP files and a JSON contract. Unlike
`cad-assembly`, the moving parts use **local** XY frames. Z coordinates are
shared. The crank and rod each have two complete Z through bores: the first
centered at the local origin, the second on the positive X axis. The slider
has one Z through bore at its local origin. The fixture stays in world
coordinates. The crank pivots at world XY zero and turns counterclockwise
from +X. The rod's first bore follows the crank tip, its second the slider.
The slider stays to the right of the crank tip on the declared horizontal
guide and does not rotate.

```sh
./data-gen cad-crank /private/sweep /private/crank.step /private/rod.step \
  /private/slider.step /private/fixture.step /private/limits.json
```

Example contract for 10 mm crank spacing, 40 mm rod spacing and R2 bores:

```json
{"stroke_mm":[20,21],"guide_x_mm":[27,50],"guide_y_mm":10,
 "max_rod_deg":31,"return_ratio":[1.08,1.11],"minimum_mm":0.4,
 "pin_radius_mm":1.9,"radial_gap_mm":[0.05,0.15]}
```

For measured crank radius `r`, rod length `L` and signed guide offset `h`,
`L > r + |h|` is required. Slider pin X extrema are
`sqrt((L ± r)^2 - h^2)`. The ratio compares the longer and shorter strokes
**in time** at constant input speed. The audit gives separate extension and
retraction angles and the maximum absolute rod angle from +X. Inclusive
dimensional and timing comparisons use a numerical tolerance of 1e-6.

All six pairs must clear. Disjoint Z layers provide a constant lower bound.
For other pairs, the verifier bounds the displacement of both bodies over
each angular interval and subdivides uncertain intervals. With
`p = sqrt(L^2 - (|h| + r)^2)`, the absolute rod rotation per input radian
is at most `r/p`. Points within distance `D` of the first rod pivot travel
at most `r + D*r/p` per input radian. The corresponding slider bound uses
`D=L`. Optional `--tight` instead bounds slider speed by `r*L/p` using
the derivative of the slider position. Velocities on the rod pivot segment
interpolate the two endpoint velocities, so only the maximum distance from
the segment to the rod's bounding box corners needs an additional angular
term. Both methods use the same clearance and 513-pose budget per pair.
`--replay` recomputes the poses and measurements, checks complete
interval coverage and compares the private audit. A failed path includes
the witness fraction and transforms `[x_mm,y_mm,angle_rad]` in crank, rod,
slider order when available. Incomplete coverage cannot return `clear`.

The joints are ideal. The clearance check compares the measured hole radii
with a specified pin radius, not physical fasteners. The guide is a motion
constraint, not another solid. There is no binding-under-load, strength,
friction or manufacturing qualification.

`ops.crank_pilot` is a **paid**, synthetic sizing experiment. `run` requires
a new external directory and `--send-synthetic --approve-cents 77` for
three requests together. The model supplies the spacings, width and bore
radius. A fixed compiler builds the links, slider and post. `score` and
`replay` run offline. The eight spacing/offset error corners check kinematics,
not perturbed solid clearance. Bore and web limits are checked separately.
`stress` additionally rebuilds and sweeps the eight corner assemblies per
design with all bores at their small-radius limit. These are discrete
checks, not an enclosure of every intermediate dimensional combination.

The offline `obstruct` and `replay-obstruct` actions move the fixture inward,
leaving the original links unchanged. This is a separate challenge, not a
change to the initial score. `ops.crank_repair run` is a second **paid**
experiment, separately gated by `--send-sections --approve-cents 77`. It
accepts only the pinned synthetic drawings, collision report and regenerated
witness images. Each witness is a rod-local section with the circular post
transformed into that frame. The model may remove one rectangular edge notch
between the pivots. Offline `score` and `replay` check edit locality, nominal
motion and all eight rebuilt corners against the relocated post. A collision
witness is not necessarily the closest approach or the earliest collision.
Repaired corner sweeps use `--tight` and retain full measurements under
`relief/verification-v2`. Their STEP hashes normalize only the preview
exporter's clock. Earlier clock-dependent results are not overwritten.

### Eccentric cam and roller

`cad-cam` checks one co-registered STEP pair with **intentional geometric
contact**. Each member must be a circular disk with one complete cylindrical
through bore and planar ends normal to Z. The cam rotates around its bore;
the concentric roller translates parallel to Y at its supplied X and Z. At
zero angle the two outer surfaces must already be externally tangent, with
the roller center above the cam center. Unsupported profiles cannot pass.

```sh
./data-gen cad-cam /private/contact /private/cam.step /private/roller.step /private/limits.json
```

Example limits for an R11 cam with 3 mm eccentricity and an R5 roller on
a centered guide, with the cam pivot at the origin:

```json
{"stroke_mm":[5.99,6.01],"guide_y_mm":[13,19],"max_pressure_deg":12,
 "minimum_web_mm":2,"minimum_overlap_mm":5}
```

Let `D` be the sum of outer radii, `e` the eccentricity and `h` the signed
guide X offset relative to the pivot. Full travel requires `D > |h| + e`.
The upper tangent branch has Y extrema relative to the pivot of
`sqrt((D ± e)^2 - h^2)` and peak pressure angle `asin((|h| + e)/D)`.
These limits apply over the whole revolution, not only sampled angles.
The host checks the minimum remaining radial web on both parts and the
length of the common axial span. Dimensional comparisons allow 1e-6 mm.

The isolated worker additionally checks STEP separation and Boolean overlap
at 24 regular poses and the analytical extrema. When tangent Boolean cuts
cannot balance volumes and there is no overlap witness, the common solid
must be empty in both operand orders. Two independent
support slabs must each be 1 mm from the corresponding solid, on opposite
sides of the expected tangent plane. The host checks both support locations,
normal directions and the zero-distance contact on the common axial span.
Confirmed interference never qualifies for this fallback. A diagnostic 0.1 mm move
away along the common normal must produce that much separation. This probe
is not a permitted guide motion. `--replay` rebuilds the private audit from
both inputs, including every contact and release measurement. Only
`verified_contact` exits successfully. This narrow exception never converts
generic `cad-fit` or `cad-assembly` contact into clearance. The motion assumes
a follower kept against the disk: it does not establish spring force, rolling
without slip, wear, contact stress, guide hardware clearance or dynamic tracking.

The separate synthetic `ops.cam_pilot` sizing study fixes the mechanism and
asks the model for two outer radii, two widths and eccentricity. The solver
places the roller on the tangent branch. The **paid** `run` action requires
a fresh private external directory and `--send-synthetic --approve-cents 77`
for all three requests together. `score` and `replay` are offline. Nominal
STEP checks are distinct from the 32 analytical combinations of radius,
eccentricity, guide and axial errors per design. These corners are not a
continuous tolerance proof or a claim that a design is volume-optimal.

The separately metered `revise` action requires the pinned initial drawings
and its own `--send-synthetic --approve-cents 77`. It sends those dimensions
and worst-case measurements under tighter limits. `score-margin` and
`replay-margin` evaluate the new drawings offline without changing the
original score. The margin study additionally bounds the continuous error
box: both radii ±0.05 mm, eccentricity ±0.03 mm, guide X ±0.25 mm, axial
offset ±0.5 mm. Widths and bores are exact. For a fixed `D`, stroke increases
with eccentricity and absolute offset. At fixed eccentricity and offset it
is nonincreasing in `D`. The minimum absolute offset can occur **inside** the
guide error interval. The continuous check includes that case explicitly.
This assumes independent dimensional perturbations with no tilt or runout,
and allows the roller to settle at a different Y as dimensions change.

### Hinged-cover experiment

`ops.hinge_pilot` measures synthetic cover reliefs, not a physical hinge.
The pivot is prescribed. Each case uses a 60 × 48 × 4 mm plate, one or
two cylindrical obstructions, and a 0.5 mm minimum clearance. The first
three cases require cuts; a fourth is a control. Both sides of the central
28 mm band and the hinge root are protected by independent geometry checks
and changes are restricted to removal in two edge windows.

`canary` and `finish` are **paid** and share a 103-cent allowance for four
independent, text-only drawing requests. Both require `--send-synthetic
--approve-cents 103` and the same private external directory. Inspect the
first receipt before continuing. `score` and `replay` are offline. `stress`
and `replay-stress` test the same drawings with a larger pair of boss radii
(3 and 3.5 mm instead of 2 and 2.5 mm). These are new requirements, not
failures against the original brief.

Only the hash-pinned synthetic drafts and stress audits qualify for the
separate **paid** `correct` experiment (`--send-sections --approve-cents 77`).
This sends the prior drawings and actual witness cross-sections and gap
measurements for the three affected cases. It does not send the control.
`check-corrections` checks material removal relative to the previous lids,
not a fresh blank. `replay-corrections` rebuilds those checks offline. Use
`margin` to rebuild the three corrected covers and check the tighter 0.8 mm
gap at radii 2, 2.5, 3, 3.25 and 3.5 mm. These radii are shared across
bosses, not independent positioning or radius errors. The separate offline
`python -B -m ops.rotation_sweep` checks the verifier itself against 24
analytical sphere paths, including tilted axes and full revolutions.
Each campaign is write-once. No automatic resend on failure. Example:

```sh
python -B -m ops.hinge_pilot score /private/hinge
python -B -m ops.hinge_pilot stress /private/hinge
python -B -m ops.hinge_pilot replay-stress /private/hinge
```

## Resumable offline design review

`cad-review` takes a private task and an editable feature array. No running
server, inference calls or credentials are needed. The operator mediates the
exchange. Use a **new private** directory outside the checkout and runtimes.

```sh
./data-gen cad-review start /private/task.json /private/program.json /private/run --repair-scope /private/scope.json
./data-gen cad-review pending /private/run
./data-gen cad-review reply /private/run "$TICKET" /private/answer.json
```

Use the ticket returned by the most recent command, not a previous round's
ticket. Give only the indicated ticket directory to the indicated role, not
the entire run. The run contains private acceptance data and author source.
Keep the operator's copy immutable. `awaiting_reviewer` exposes the public
brief, current settings, camera frames and PNGs, not the program or gauges.
Use the [review verdict format](viewport.md#independent-offline-reviewer).
A single detail camera is available per inspected setting. A suspected issue yields
`awaiting_author` with the program and a localized visual finding; reply with
`{"tool":"edit","steps":[...]}` or `{"tool":"build","program":[...]}` using
the [session language](session.md). Submission is automatic after an edit.
There are at most three review rounds and two corrections. A paused run is never
a passing result. `session/` appears only after a terminal decision and is
the directory to use for corpus verification and recipe export.

Reviewer packets include `astra.json`, an unsent request containing the
actual overview and any requested detail. A separately authorized, metered
host may return a complete response via `reply ... --response`. That route
validates the model, ticket-specific metadata and response schema before
replay. It is never used for author edits. Do not use a response from
`cad-vision-packet` or another run. The CLI does not dispatch requests,
authenticate the reviewer, or verify payment receipts.

Each reply replays the bounded draft from the original program in a new
private workspace, checking stable geometry and every previous request.
It does not resend any inference. A stale ticket, changed packet or changed
render blocks resume. Checksums detect accidental changes, not a malicious
operator rewriting the whole history. The operator is responsible for
separating roles. A manual acceptance cannot override incomplete sampling,
the hidden grid checks or optional [repair scope](viewport.md#protect-material-outside-a-repair).

### Reviewing parameter variants

Add `--review-variants` to `cad-review start` to inspect up to three public
settings **per revision**. Selection starts with nominal and repeatedly picks
the setting farthest from its closest selected neighbor in range-normalized
parameter space. Ties follow grid order with axis names sorted. This samples
the public grid, not private gauges; it can miss other combinations.

Each setting gets its own ticket and one optional detail. Read `spec.values`
on every ticket. A suspicion stops the round and includes the affected
`feedback.review.values` in the author request. After an edit, review starts
again at nominal, even when only an alternate setting needed repair. A
previously suspected STEP cannot be cleared unchanged at that setting.
At most 18 reviewer replies and two edits are accepted over three rounds.

The final revision needs sampled overviews and explicit clearances for all
selected settings. `reviews[].samples` records them in inspection order;
the evaluator matches rebuilt STEP digests by parameter values, not order.
Keep every round's review files, including earlier suspected details: release
and corpus replay verify the stored STEP, PNGs and reports for each sample.
The full grid still has to pass the independent checks. Repair scope applies
at **every** setting: omit `minimum_change_mm3` when an unaffected setting
should remain identical. An unchanged nominal shape alone is not evidence
that the alternate settings are correct.

## Metered Astra vision pilot

`python -B -m ops.astra_pilot` is a separate paid host for two specific
frozen synthetic campaigns, not a generic image uploader. It rejects other
manifest hashes, including a freshly shuffled copy. A new paid run requires
explicit transfer consent and a 200-cent per-directory cap. Keep the source,
plan, usage ledger and results private, outside the checkout. The existing
`cad-review` and offline diagnostic commands do not dispatch anything.

```sh
python -B -m ops.astra_pilot canary /private/frozen /private/new-run --approve-cents 200 --send-public-images
python -B -m ops.astra_pilot finish /private/frozen /private/new-run --approve-cents 200 --send-public-images
python -B -m ops.astra_pilot score /private/frozen /private/new-run
```

`canary` sends one public case. Inspect the receipt before using `finish`,
which requires exactly one settled, validated canary and never resends it.
Both the token-count and generation endpoints receive the public question
and image. The transport explicitly requests JSON in the user input as well
as the instructions. The original packet stays unchanged. Each generation
is a separate default-tier request with low reasoning effort and no tools.
`score` is offline: it checks bindings and reconstructs the private STEP
comparisons. Scores are diagnostic labels, not release decisions.

The host checks the provider input count before dispatch and reserves for
2,048 input and 1,024 output tokens at 25 and 50 micro-USD per token,
respectively, including a conservative allowance for cache writes. Check
prices before reuse. This is a local cost allowance, not a provider invoice
or an account-wide cap. Count all runs and unresolved reservations against
your total budget. A failed transfer or unverifiable receipt retains its
reservation and stops dispatch. Do not automatically restart a stopped run
in a new directory. A validated receipt settles before verdict parsing.
For an exported packet, `astra.transport_body(packet)` returns the JSON-mode
wire copy. `VisionReviewer` already does this for its metered callback. Do not
modify or replace stored ticket packets.

The separate `replay-repairs` command is **offline only**. For the 12-case
synthetic follow-up, supply the frozen inputs, original author run and its
matching reviewer run. It reconstructs the author requests, verifies usage,
rebuilds the literal edits, and compares both material differences against
the controls. It does not run another model or replace the original score.

```sh
python -B -m ops.astra_pilot replay-repairs /private/fresh /private/author --reviews /private/reviewer
```

An exact nominal solid match is stricter than matching an underspecified
brief. It does not establish parametric robustness or manufacturing fitness.

### Parametric repair and generation pilots

`ops.grid_pilot` builds its own synthetic CAD inputs. Choose **one** offline
freeze operation for a new private directory outside the checkout:

```sh
python -B -m ops.grid_pilot freeze /private/grid-repairs
python -B -m ops.grid_pilot freeze-build /private/grid-builds
```

Repair uses 18 drafts, each with three nominal views, a public design brief,
two parameter axes and the existing feature program. Each family has a good
control, a nominal failure and a formula error invisible at nominal. Before
inference, the host checks the actual geometry and allowed repair region at
all four axis combinations. Generation instead sends six fully dimensioned
briefs, with bounds and parameter axes but **no** images or draft. One extra
level on each axis is withheld, giving five additional combinations per
family. These are the same six design families, not independent populations.

`canary` and `finish` are **paid**, with the same per-directory allowance and
receipt policy as the vision pilot. Choose the appropriate frozen directory.
Check the first receipt before continuing. Use a separate authorization for
each campaign. Never restart a failed transfer automatically.

```sh
python -B -m ops.grid_pilot canary /private/grid-repairs --approve-cents 200 --send-synthetic-drafts
python -B -m ops.grid_pilot finish /private/grid-repairs --approve-cents 200 --send-synthetic-drafts
python -B -m ops.grid_pilot score /private/grid-repairs
python -B -m ops.grid_pilot score /private/grid-repairs --models /private/passing-models
```

`score` is offline. Invalid outputs count as failures. The scorer rebuilds
and compares STEP material in both directions, checks locality for repairs,
and requires independent gauges and history replay for exact programs.
Controls require an explicit unchanged submission. Repeating `score` checks
the existing report instead of overwriting it. `--models` saves passing
nominal STEP files and their editable JSON histories in a new directory,
including control models when applicable. The cases are bounded boxes
and axial cylinders, not arbitrary sketches, assemblies or machining tests.

### Adjustable motor mount pilot

`ops.mount_pilot` asks for a dimensioned layout rather than a copy of a
reference solid. There are three built-in synthetic briefs, with two square
motor envelopes per brief. The architecture is fixed: a base, a translating
plate and four studs. The model chooses stock dimensions, stud locations,
and the coordinates and radii of every cut. The host turns numeric drawings
into editable box/cylinder features. The motors and studs are **test
fixtures**, not model-designed products.

Pick one offline freeze command and use a separate new owner-only directory
for each campaign. `freeze` minimizes stock subject to nominal constraints;
`freeze-reserve` adds explicit margins and a guide-slot placement error.
Both use 1,024 output tokens and a 31-cent cap. `freeze-extended` repeats
the margin brief with 2,048 output tokens and a 47-cent cap. `freeze-compact`
uses the same limits and adds a secondary target of less than 115% of the
original stock volume. It sends only the baseline volumes, not the earlier
designs. `freeze-decimal` retains the compact target and cap but requires a
0.1 mm drawing grid and 0.6 mm radial guide clearance after the shift. Each
campaign is a separate experiment, not a continuation of a truncated answer.
Incomplete output is scored as a failure. Only `canary` and `finish` contact the provider. They
send built-in text, not images or private files. Check the first receipt
before authorizing `finish`. Both paid commands share the frozen run cap.

```sh
python -B -m ops.mount_pilot freeze-extended /private/mount
python -B -m ops.mount_pilot canary /private/mount --approve-cents 47 --send-synthetic-briefs
python -B -m ops.mount_pilot finish /private/mount --approve-cents 47 --send-synthetic-briefs
python -B -m ops.mount_pilot score /private/mount
python -B -m ops.mount_pilot replay /private/mount
python -B -m ops.mount_pilot stress-step /private/mount
```

`score` checks both plates for interface coverage, edge and inter-cut
ligaments, guide head containment and driver clearance. Reimported STEP
checks include volume, openings, void probes and vertical cutter access at
hole and slot-end centers (R1.5, 12 mm stickout). This is not a toolpath.
`replay` rebuilds the score, pairwise path evidence, STEP models and history
sidecars. A missing or different result is an error, not a new paid call.

The loose-state fixture separates mating faces by 0.5 mm. Adjustment uses
the same displacement for carriage and motor, so their mutual clearance
is constant. Each moves relative to the base and four fixed studs. Service
tests a 40 mm vertical lift at both ends and the middle of travel, with
flange screws removed. Each design has 15 adjustment and 36 service pair
paths. Continuous translation checks require 0.2 mm separation. The base
anchors are assumed flush, not modeled. The tests omit thread engagement,
clamping, load, belt and pulley geometry, wiring and structural strength.

`stress` shifts only the guide-slot pattern as a group, using the eight
nonzero combinations of -0.25, 0 and +0.25 mm in X and Y. `stress-step`
also builds each shifted slide and checks all four stud paths. A clear
0.2 mm motion check does **not** waive the drawing's 0.5 mm radial guide
clearance or 3 mm web minimum. These are separate tests, not a complete
tolerance analysis. No mount is manufacturing-qualified.

### Open concept comparison

`ops.mount_concepts` separates a model's initial mechanism preference from
the measured stock ranking for the 20 mm stroke brief. The first prompt
does not contain a mechanism menu. A human-reviewed, hash-pinned concept
set determines the follow-up drawing schemas. **New concept answers do
not automatically qualify for paid dimensioning.** A different set needs
its own review, adapters and checks. The two repair prompts similarly accept
only the reviewed draft pair. This is a reproducible experiment, not an
autonomous compiler for arbitrary natural-language concepts.

| Action | Input or output | Paid allowance per stage |
| --- | --- | ---: |
| `concepts` | Three alternatives and a first choice | 16 cents |
| `layouts` | Three separate requests, 2,048 output tokens each | 47 cents |
| `extended` | Same two rail briefs, 4,096 output tokens each | 52 cents |
| `revise` | One correction per rail draft, with measured shift errors | 52 cents |

Each paid command requires `--send-synthetic` and `--approve-cents` matching
its stage. Use the same private external root, initially nonexistent. Each
stage has its own non-reusable ledger. No score or replay dispatches calls.

```sh
python -B -m ops.mount_concepts concepts /private/concepts --send-synthetic --approve-cents 16
python -B -m ops.mount_concepts score /private/completed-concepts
python -B -m ops.mount_concepts replay /private/completed-concepts
```

The direct-deck bound applies to separate horizontal slots on the specified
bolt axes with R1.8 shoulders, not all possible single-plate designs. For
the two rail layouts, the host expands symmetry, fixed interfaces and test
fixtures. The roller implementation places standard bearings on fixed rails
beside the moving saddle. Its geometric score covers free motion **before**
take-up, not rolling contact. The strip implementation uses fixed guide
strips and stud-head retention. Intentional mounting interfaces are not
counted as collisions. Motion, lift and slot perturbations use the loose
fixture assumptions above. Only passing layouts are ranked, by total
rectangular aluminum stock volume, then count of custom pieces. Purchased
hardware and machining cost are not included. No result establishes that
the mechanism constrains yaw under load, tensions a belt or locks safely.

`refine` (offline) first replays the original ranking and only accepts the
roller winner. It then seeks a layout for a **different requirement**:
±0.50 mm registration error in each axis. Even the transverse error alone
requires a slot radius of 2.5 + 0.6 + 0.5 = 3.6 mm, beyond the original
3.5 mm cap. The solver explicitly raises that cap by 0.1 mm. It varies
clamp centers and slot length in a bounded 0.1 mm neighborhood, derives
minimum slide dimensions and roller positions, and checks the lowest-stock
dimensionally eligible candidate in CAD. This is not a global optimizer or
model prediction. `replay-refinement` checks both the original and separate
refinement evidence. Neither command dispatches inference.

## Vision and diagnostics

`data_gen.cad.astra.VisionReviewer` adapts the [critic protocol](viewport.md)
to `gpt-6-astra` with real PNG image inputs. Its required host callback accepts
a Responses body and returns the complete parsed response. The host must
authorize data transfer, reserve budget, verify usage and settle receipts.
There is **no** network transport or key handling in this module. Do not
replace the offline sandbox with an unmetered client. `session.run` accepts
the reviewer explicitly. Unit tests use injected replies, not model inference.

`cad-vision-packet PUBLIC_JSON STEP NEW_FILE [--camera JSON]` writes a private,
unsent request for an arbitrary part, optionally with a second detail view.
Use only a nominal STEP corresponding to the supplied public specification;
the command binds the file digest, not the truth of that correspondence.
Review the export before any authorized transfer. It is not a release verdict.

```sh
python -B -m ops.mechanical_vision generate /private/vision
python -B -m ops.mechanical_vision score /private/vision
python -B -m ops.fit_trials /private/fit
```

Generation writes three shuffled rows per family, the views and briefs,
one unsent request per row and private truth. Review only public sheets and
briefs. Save `answers.json` mapping each family to three row-order labels:
`keep`, a [critic code](viewport.md), or `uncertain`. Scoring checks signed
material changes via both STEP differences against the control; labels are
synthetic, not independent expert annotations. This is a manual diagnostic.
For separate scoring of externally obtained responses, place one full JSON
response next to each request with `.response.json` instead of `.request.json`,
then use `score-responses` rather than `score`. The tool validates packet
identity, model, reply binding and schema but cannot authenticate the sender
or settle charges. It does not mix these scores with manual answers.
The rectangular-tooth wheel, radial impeller and counterbored insert blank
are illustrative. `fit_trials` separately builds helical external and internal
profiles, reversed and smooth controls and a plain pin/sleeve assembly. The
helices are interpolated triangular ridges, not standard production threads.

### Local vision inference (experimental, no API)

`ops.local_vision` scores the 18 shuffled examples from `ops.mechanical_vision`
with a local checkpoint. Use the CAD interpreter, a trusted read-only model
snapshot and a **new** private output directory. No weights are bundled or
downloaded. The runner accepts only the four BF16 shards and tokenizer pinned
by SHA-256 for `mistralai/Ministral-3-8B-Reasoning-2512`, snapshot
`f92c85ca4ef2ea45cb3f5ac7445ff8243a997460`.

```sh
python -B -m ops.local_vision run /private/snapshot /private/vision /private/local-results
python -B -m ops.local_vision score /private/vision /private/local-results
```

The host checks the public packet identities and passes only a fixed question,
public brief, panel order and RGB pixels to a network-isolated process. The
worker sees its own source, runtime and pinned weights, not the fixture code,
prior decisions, private labels, credentials or STEP files. Each row is an
independent sequence; rows in a family share matrix operations but not
attention. A red/blue visual control runs before the six batches. CPU inference
streams tensors from disk, so expect multiple reads of the checkpoint.

This is a custom NumPy implementation for this diagnostic, **not** the
vendor runtime. It uses short ASCII prompts, bilinear resizing to 504 x 168,
FP32 computation on BF16 weights, an approximate GELU, and an empty reasoning
prefix followed by `Answer:`. It scores the five space-prefixed letter tokens
for correct, missing, misplaced, wrong size or blocked. It does not generate
free-form explanations, request details, localize defects or abstain. Raw
scores are not calibrated probabilities. No claim of equivalence to a
different tokenizer, image processor, precision or decoding strategy.

`inference.json` records worker and input digests, timings and logits.
`answers.json` is written only after all predictions finish. The separate
scoring command checks the inputs and choices before opening the private
labels and rebuilding STEP controls. `score.json` goes in the local results
directory, never the source campaign. These checks detect accidental changes,
not a malicious operator. Scores are not Astra responses or release evidence.

For a narrower advisory question, use `bores` with a single **reviewer ticket
directory** and one to four expected hole centers in world X,Y millimeters:

```sh
python -B -m ops.local_vision bores /private/snapshot /private/run/"$TICKET" /private/crops \
  --site 9 9 --site 9 33 --site 45 9 --site 45 33
```

This mode is only for blue plates with circular, background-colored openings
in the sampled top view. Each site yields a 56-pixel square crop enlarged to
112 pixels. Pick sites whose expected opening fits comfortably inside that
crop. The model scores hole versus solid; the host projects the sites and
maps exactly one negative answer to a `missing` suspicion. Zero or multiple
negative answers give `unverified`, never whole-part approval. Inspect the
ticket and `decision.json` yourself before any manual reply. The command
does not resume a session or edit geometry. A visible circle cannot establish
bore depth, an exact diameter or through connectivity.