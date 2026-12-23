# Reference-free design sessions

See [offline STEP views and localization audits](viewport.md) for optional
author-directed cameras, visual feedback and external quality screening.
For a single supplied offline task, `--reviewer ABSOLUTE_SCRIPT` adds a
[separate visual review before hidden checks](viewport.md#independent-offline-reviewer).

## From a goal to a design

Use `cad-session GOAL NEW_DIRECTORY --from-goal --turns 10 --author NAME
--command ABSOLUTE_EXECUTABLE ...` for a trusted offline adapter. `GOAL`
is plain UTF-8 prose of up to 2048 characters, e.g.
[`examples/goal.txt`](../examples/goal.txt). The adapter is not bundled.
Do not supply task JSON or private data. Braces and square brackets are
rejected before the first call to catch accidental task-file uploads.
With this flag each invocation receives an extra `stage` field:

1. `brief`: receives only the goal as `brief` and instructions. Return
   `{"brief":"...","bounds":[...],"parameters":{"name":[nominal,alternate]}}`.
   Specify functional dimensions and interfaces in prose, not a CAD program.
   Choose 1–3 axes with two settings each, all fitting the same exact bounds.
2. `checks`: receives the new public brief, parameters and `spec.bounds`,
   never a solution. Return `{"regions":[...]}` with both material and void,
   at most 16 after expansion. Use the existing gauge syntax. Do not specify
   feature IDs or construction operations. The checks must distinguish every
   axis with each combination of the others held fixed.
3. `author`: the normal design protocol below, starting with `previous:[]`.
   Author calls do not receive the hidden checks, their results, or planning
   transcripts. The designer decides the construction. Empty, malformed or
   insufficient plans stop the run instead of triggering a reference fallback.

The first two one-shot calls count toward `--turns` (minimum 4). All commands
are separate invocations; operator-provided adapter files and runtimes must
not contain answers or private tasks. Stage separation is **not** model
independence or a guarantee that the brief is original or well posed.

Before the first design call, `origin.json` records the goal and hashes of
the generated brief, hidden checks and frozen task. The normal checks must
pass for all combinations. Before release, the evaluator substitutes one
setting's solid for the other in each single-axis contrast. It verifies the
rebuilt STEP digest against the corresponding correct run. At least one
direction must fail a region by more than 1e-6 mm³; if the first direction
does not, the evaluator tries the reverse. Otherwise `insensitive_gauges`
blocks release, even if both solids are different and pass their own checks.
The private evidence binds `origin.json` and `parameter-challenges.json`.
Keep those files and all run logs private. These checks do not validate
the prose, certify manufacturing or prove novelty.

Optional `--billet-milling` with `--from-goal` asks the brief planner to specify
tool access from solid stock and requires `billet_milling.access` alongside
`regions` in the hidden checks response. This adds no model calls. See the
[milling contract](milling.md) for the limits and the different protocol for
externally authored tasks.

## Competing starts

`--explore-from PRIVATE_INDEX` can optionally guide the brief stage of
`--from-goal` toward a sparse geometric category. It is rejected on frozen
tasks. See [cross-run retrieval](corpus.md) for the data boundary and limits.

For `cad-session` or `cad-openai`, set `--candidates 2` through `4` before
`--command` (default 1). The total `--turns` limit is shared across all
starts. If using `--from-goal`, the brief and checks are generated once,
using two turns. Split the remainder evenly, giving spare turns to the first
starts. Each must have at least two turns. Unused turns do not roll over.
The online spending limit is also shared. A transport error stops new starts.

Each author starts empty with the same public requirements and a different
architecture exploration instruction. There is no list of part families,
no sibling history and no private verdict in the prompt. This is context
separation, not a guarantee of statistical independence or originality.
Each `candidate-N` directory is a normal session. The root contains a private
`competition.json`, not a winner STEP. A successful competition means at least
one passing submission and completed comparisons, not that all candidates
passed. Review unsuccessful attempts as well as the shortlist.

The evaluator replays passing designs and compares every pair of their STEP
solids at **every** matching setting in the shared task frame. It reports
material intersection over union (IoU), symmetric difference and changes in
boundary Euler characteristic. A pair within 1e-6 mm³ difference throughout
is `same_solid`. Otherwise any IoU ≥0.99 or matching scale-normalized area
and principal inertia signature at any setting triggers `similarity_review`.
The latter screen is insensitive to translation, rotation and uniform scale,
but can collide; it is not a rigid registration test. Remaining pairs are
`different_geometry`, not certified novel. The shortlist keeps passing starts
in index order only when different from all earlier retained starts. Identical
programs or similar geometry are not counted as additional shortlist entries.
All successful submissions remain available for review. Failure to establish
a comparison yields `unverified` without a shortlist. This is a bounded
within-task comparison, not corpus-wide deduplication.

If the measured Boolean volumes fail to balance, the competition worker can
still distinguish sufficiently different solids **without reporting an exact
overlap**. It reimports both original STEPs and independently integrates the
volume along each of three axes at orders 12, 24 and 48. This supports closed
single-shell solids with planar faces and full rectangular B-spline panels.
It checks trim coverage, area, boundary closure, convergence, file digests and
agreement with raw and released volumes. The measured ranges are expanded on
each side by the greater of 1e-5 mm³ and one part per million of raw volume.
The smaller upper volume divided by the larger lower volume bounds IoU from
above; their gap bounds symmetric difference from below. These are numerical
guards, not certified integration errors. `method: volume_bounds` reports
`iou_upper_bound` and `symmetric_difference_lower_bound_mm3` only if they
resolve both thresholds. The failed Boolean partition remains in `measurements`.
Similar moments still force review. Unsupported or inconclusive measurements
stop the shortlist. No fallback applies to protected edits, alignment or
exact STEP differences. Run `"$PYTHON" -B -m ops.overlap_sweep` to compare all
six pairs of the exploration workload across six settings in both orders.

## From an externally specified task

Run from the checkout with the normal offline environment:

```sh
./data-gen cad-session /private/task.json /private/fresh-run --author local-v1 --turns 10 --command /usr/bin/python3 /opt/agent/adapter.py
./data-gen cad-probe /private/probe.json
```

Supply your own trusted offline adapter. The task is operator-authored JSON:

```json
{"schema":"data-gen/task/1","public":{"brief":"30 by 20 plate, 6 thick, centered through hole with editable radius in mm.","bounds":[0,0,0,30,20,6],"parameters":{"radius":[2,3]}},"private":{"regions":[{"id":"through","expect":"void","shape":["z",15,10,0,6,"$radius"]},{"id":"rim","expect":"material","shape":["ring_z",15,10,0,6,"$radius",6]}]}}
```

Bounds are exact. First values are nominal. Up to 6 axes, 8 values each,
64 combinations total. Private regions are required; optional topology,
openings, rectangular_pocket and coaxial_taper use the existing inspector.
No solution program, family label or required feature IDs are supplied.

Each call starts a fresh sandbox with a JSON request on stdin: instructions
including primitive syntax, brief, parameters, spec (bounds only), previous
program and feedback including calls_remaining. Emit one JSON object on stdout:

* `build` with `program` replaces the current program. Use unique IDs.
* `edit` with `steps` replaces matching IDs in place and appends new IDs.
* `inspect` remeasures the current program.
* `batch` runs [independent inspections and trial edits](#parallel-previews)
  in parallel without creating a revision.
* `explore` compares [complete designs](#parallel-design-exploration) on the same
  public gauges. `promote` rechecks one passing snapshot before switching to it.
* `repair` and `fit` compare alternatives against agent-specified gauges (below).
* `restore` with `turn` remeasures an earlier build/edit or promoted repair, defaulting to nominal
  values. Feedback lists restorable turns and summarizes six recent attempts.
  Source indices in diagnostics and expansion maps are zero-based; turns start at 1.
* `submit` alone freezes the current design and ends the adapter loop. No
  private verdict returns to the agent. A fresh worker checks each assignment
  until failure, including distinct measurement signatures. Only a pass writes
  the top-level nominal `model.step` and `model.step.json`. These contain
  the public brief, accepted program, parameter axes, measured edit outcomes
  and [STEP-local graph](history.md). Review for disclosure before sharing.
  Each successful case must have the expected checks, matching input and
  STEP digests, effective source operations and consistent probe counts.
  A separate worker rebuilds nominal geometry and must reproduce the normalized
  STEP bytes and report. `evidence.json` records per-setting digests and
  `result.json` binds that evidence. Grid hashes cover unannotated worker
  outputs. `released_step_sha256` covers the annotated deliverable. A separate
  private `revisions.json` records program snapshots, parent turns, promoted
  edits and restores. `revision_id` binds it to the evidence. This detects
  mismatches; it is neither
  a signature nor independent CAD-kernel certification. Keep the manifest private.

`build`, `edit`, `inspect` and `restore` take optional `values` (complete assignment,
defaults to nominal), `regions` (up to 16 self-chosen gauges) and `faces`
(query object), and `sections` (plane coordinates). Observations include STEP facts, volume changes in expanded
order, ineffective indices and gauge violations. `source_indices[i]` identifies
the source feature responsible for expanded operation `i`. Invalid actions
cost a turn and preserve the previous program. A valid build or edit that
fails geometry checks is still editable and restorable.

Standalone probe input uses `program`, `bounds`, optional `values`, `faces`, `edges`, `arcs`, `sections`, `regions` and the inspection options below
as above, without `tool`. Read the JSON status, not just the process exit code.

Each session costs 2–24 calls maximum (120 seconds per adapter, 30 per CAD
case). Session failures exit nonzero. Keep the entire run private: task,
requests, actions, observations, submission, worker reports and result.json
include evaluation data. Count incomplete, exhausted and failed trials too.
Only mount trusted adapter dependencies (absolute file arguments are mounted
read-only); keep private data outside runtime trees and never embed it in argv.
The adapter must not share secrets or prior evaluations across trials. The
task digest is not authentication. Tests are only as good as the supplied
requirements; passing is not evidence of novelty, generalization or production
qualification. The Python callback used by tests is trusted, not a sandbox.

## Parallel design exploration

Use `explore` to compare different ways of building the entire part, even
before the first build. This is one author's search, **not** the independent
sessions of `--candidates`. For example, for a 30 × 20 × 6 envelope with
`radius` set to 2 or 3 mm, compare a bored plate to two joined cross members:

```json
{
  "tool":"explore",
  "programs":[
    [{"id":"plate","op":"add","shape":["box",0,0,0,30,20,6]},
     {"id":"hole","op":"cut","shape":["z",15,10,-1,8,"$radius"]}],
    [{"id":"across","op":"add","shape":["box",0,4,0,30,12,6]},
     {"id":"along","op":"add","shape":["box",9,0,0,12,20,6]},
     {"id":"hole","op":"cut","shape":["z",15,10,-1,8,"$radius"]}]
  ],
  "regions":[
    {"id":"pin","expect":"void","shape":["z",15,10,0,6,"$radius"]},
    {"id":"rim","expect":"material","shape":["ring_z",15,10,0,6,"$radius",5]}
  ],
  "billet_milling":{"access":[
    {"id":"entry","tip_mm":[15,10,3],"from":"auto","cutter_radius_mm":1.5,
     "stickout_mm":6,"holder_radius_mm":5,"holder_clearance_mm":0.25}
  ]}
}
```

* Supply 2–4 full programs. To include the current revision, use the string
  `"previous"` in place of one program. All programs must use all parameters.
  Supply 1–16 expanded `regions` shared across the comparison. Optional
  engineering requirements are shared too (e.g. `minimum_web_mm`,
  `through_bores`, `required_sections`, `billet_milling`). No child actions,
  `values`, topology pages or section images. Use the same nominal plus up to
  two far-apart public settings as `repair`.
* To screen pocket reach, supply `discover_access` with `tools` and an
  explicit `minimum_floor_fraction` (optionally `single_entry:true`). See
  [finite-radius floor coverage](milling.md#finite-radius-floor-coverage).
  Discovery runs after ordinary public checks. No recognized pocket, a
  failed screen or unresolved entry prevents promotion. `floor_defect`
  summarizes a blocked feature when measurable. The public request is part
  of the case and cache identity, and promotion reruns it from scratch.
  This is an author-side filter; the final evaluator does not inherit it.
  Supply functional gauges to prevent a candidate from replacing a needed
  feature with an easier one. A result covers recognized pockets only.
* For [branching cavities](milling.md#branching-cavities), add `staged:true`
  and `cavity_tree:true` inside `discover_access`. Results include
  `floor_order` and `floor_tools` per sampled setting, with `peak_tool_changes`
  as an additional objective. With `roughing_radius_mm`, a node may occur
  twice in `floor_order` (rough then finish). Minimize `peak_fine_cut_mm3`
  and `peak_floor_passes` as well. Add `residual_map:true` to inspect
  [remaining stock](milling.md#locating-remaining-stock) by layer in a probe
  or localize over-limit `floor_defect.layers`. With `maximum_remnant_mm3`,
  each final region must meet the cap and `peak_remnant_mm3` records the
  largest across settings. Promotion rechecks the full tree. Compare
  complete programs using `explore`; [mouth rounding](#branching-cavity-mouth-rounding)
  and [holder relief](#branching-cavity-holder-relief) can also be
  [coordinated](#coordinated-cavity-repair) with separate permissions.
* Results in `feedback.candidates` are zero-based and in input order. The
  overall `pass` means **at least one** passed. Only programs with confirmed
  STEP reports, all checks passing across the sample, consistent finish and
  shell selections and distinct setting measurements can be promoted.
  `fail`, `invalid` and `unverified` never get a score. For a failed setting,
  inspect `defect` for the first failed region's violation volume and available
  centroid. `obstructions_mm3` separates cutter and holder interference by
  approach for the first blocked target. The public gauges are
  only as good as their coverage of the brief.
* `frontier` lists every passing candidate not beaten on at least one
  objective while matched or beaten on all others. Minimize peak solid volume,
  imported face count and expanded operation count. With access targets,
  also minimize the number of distinct proven entry sides covering all
  target/setting pairs (`shared_sides`). The hard `max_directions` applies
  to each part separately. When floor coverage is requested, also minimize
  the largest per-setting sum of missed area (`peak_floor_residual_mm2`)
  and entry count (`peak_floor_entries`) across recognized floors. The
  reported `minimum_floor_fraction` is the worst achieved fraction for
  any selected tool/floor/setting. These are proxies, not material cost, a fixture
  plan or a novelty test. Exact ties stay visible. The agent chooses the tradeoff.
* `explore` never changes the active program or creates a revision. To
  switch to the second design from turn one, send
  `{"tool":"promote","turn":1,"index":1}`. `feedback.promotable` lists
  available snapshots, including those outside the frontier. Changing the
  incumbent does not change saved sources or gauges. Promotion reruns every
  sampled setting without the cache. Only success creates a restorable revision,
  recording the original parent, exploration turn, candidate index and the
  revision switched away from. Finish with a separate `submit`. Allow at least
  three author calls to explore, promote and submit. No extra model calls.
* A single pool schedules at most four isolated workers for up to twelve
  candidate/setting pairs. Identical lowered cases (including feature IDs,
  values, bounds and resolved checks) run once per comparison. Only confirmed
  passes can be reused across explorations within this draft. No approximate
  matches or persistent cache. `measurements` counts dispatched cases and
  `reused` counts saved dispatches. Local case digests map to the originating
  `measured.json` and worker directories. Final evaluation always starts fresh.

`"$PYTHON" -B -m ops.explore_bench --repeats 5` alternates one and four
workers comparing a rational loft, guided skin, polygon loft and prismatic
construction. It times the exploration turn only and checks all twelve search
and three promotion reports, feedback and chosen source. This is a scripted
scheduling benchmark, not a measurement of autonomous design ability.

## Parallel previews

Use one `inspect` if you want several checks (e.g. faces, a section and wall
thickness) on the **same** geometry. Use `batch` when the checks need different
settings, competing edits, or different pages or slices. For example, after
building the [offset bore](../examples/offset-bore.json) with the public
radius axis `[2,3]`, compare the current design and a proposed fix:

```json
{
  "tool":"batch",
  "regions":[
    {"id":"pin","expect":"void","shape":["z",15,10,0,6,"$radius"]},
    {"id":"land","expect":"material","shape":["ring_z",15,10,0,6,"$radius",6]}
  ],
  "calls":[
    {"tool":"inspect","values":{"radius":2},"sections":{"x":15}},
    {"tool":"inspect","values":{"radius":3},"faces":{"kind":"Cylinder"}},
    {"tool":"preview","values":{"radius":2},"steps":[
      {"id":"bore","op":"cut","shape":["z",15,10,-1,8,"$radius"]}]},
    {"tool":"preview","values":{"radius":3},"steps":[
      {"id":"bore","op":"cut","shape":["z",15,10,-1,8,"$radius"]}]}
  ]
}
```

* A batch costs **one author turn**. It requires an existing program and
  2–4 calls. Each gets the same starting snapshot, a separate directory and
  its own sandboxed CAD worker with the normal per-case timeout. There are
  no extra adapter invocations, retries, paid requests or hidden gauges.
* `inspect` accepts normal inspection options. `preview` additionally needs
  complete named `steps`, applied like `edit` to a disposable copy. Top-level
  `regions` are optional defaults; a call's own list replaces them (`[]`
  disables them). Each `values` must be a complete public assignment;
  omitting it means nominal. No nested batches, state changes or submission.
* Read `feedback.results` in request order. Indices start at zero. Each
  status is `pass`, `fail`, `invalid` or `unverified`. The aggregate is
  `unverified` if any call was invalid or inconclusive, otherwise `fail` if
  any failed, otherwise `pass`. A failed trial does not cancel its siblings.
  Recent history retains the ordered `batch_statuses` rather than treating
  the last trial's volume as the current design's volume.
* The next request includes numeric section measurements, **not** image masks
  or PNGs, even with image transfer enabled. Use a separate `inspect` for
  visual feedback. Results over 12 KiB are summarized with `truncated:true`;
  oversized shared gauge definitions are flagged with `regions_truncated`.
  Inspect a narrower query to recover detail. Private `turn-N/call-I/`
  directories retain observations and available preview artifacts.
* A subsequent `submit` always freezes the **unchanged** incumbent. Apply a
  trial explicitly with `edit` or have `repair` compare it against the incumbent.
  Use sequential turns when an action needs the result of a previous one.
  Final private evaluation and STEP replay do not reuse previews.

`"$PYTHON" -B -m ops.batch_bench --repeats 7` alternates the execution order
of two offline scripted drafts. It compares complete worker-report digests
for four public radii on the intentionally failing offset bore. Wall time
spans the preview turns only, excluding build, submission and private
evaluation. Request bytes include all author turns, including build and
submit. These are serialized JSON sizes, **not** token counts or prices.
Speed depends on hardware and load. Parallelism trades higher peak memory
and CPU use for less waiting; it does not reduce the number of CAD checks.

## Edge selection and finishing

Inspect the sharp part before choosing a finish. For example:

```json
{"tool":"inspect","faces":{"normal":[0,0,1],"loops":2},"edges":{"direction":[0,0,1],"near":[0,0,4],"within":0.01}}
```

`normal` filters planar faces by outward direction. `loops` counts all
boundary wires, including the outer wire. The edge query finds straight
convex edges parallel to a nonzero vector, bounded by two perpendicular
planes. Set `"concave":true` inside `edges` to find re-entrant corners instead.
The worker classifies all four material quadrants at each edge midpoint.
`near` and `within` optionally restrict midpoint distance (mm,
1e-6 numerical allowance). `edge_page` includes up to 12 sorted results
starting at `offset` (default zero), total count, endpoints, midpoint,
length and inward support normals. These are measurements on reimported STEP,
not permanent names. No kernel tags are accepted. A candidate may still
lack stock for the requested size.

End the program with **up to eight finish steps**, at most 16 selected edges
in total. Each step counts toward the 64 expanded operations. For example:

```json
{"id":"corners","op":"fillet","shape":["edges","$radius",0,0,1,4]}
```

The array encodes size (fillet radius or equal chamfer setback ≥0.001 mm),
direction XYZ, expected count (integer 1–16), then optionally midpoint filter
`cx,cy,cz,within`. Use `chamfer` instead of `fillet` for a 45° facet.
Use `inner_fillet` to round a concave edge by **adding** material. Every
selector runs on the current solid, so a later selector must count only
the sharp edges that remain. No `add` or `cut` after finishing begins.
Dimensions can be expressions. A wrong count fails rather than selecting
the closest edge. The finish itself cannot have constraints or repeat.
Only isolated, full-length prismatic corners with square end caps are
supported. No interacting blends, variable radii along a rail or curved
rails. Rotated parts can have smaller **finished** bounds. Diagnose
`finish_error`, edit or restore an earlier revision. For a worked example:

```sh
./data-gen cad-probe examples/sequence.json --sheet /tmp/sequence.png
```

The four pocket rounds add material, the two left rounds remove material,
and the last step bevels the two remaining vertical exterior corners. The
tool-access check verifies one approach inside the pocket, not the whole part.

Each grid setting reselects every stage's edges. Release and replay require a
unique match to nominal by ordered inward plane normals. Chains and internal
fillets additionally compare local ranks among all like-oriented candidates
before applying any midpoint filter. This catches moves to an equivalent
corner in another pocket, but can reject valid edits that reorder or add
peers. A single external finish retains the original normals-only format.
This isn't persistent topology naming; same-rank substitutions can escape. Protect
specific locations with private requirements and constrain edits separately.

`edge_finish` checks exported face type, location, area, endpoints, adjacent
planes, cylinder orientation and radius or bevel normal. Every finish face
must still match uniquely on the final STEP. Starting from sharp stock,
a separate construction cuts triangular prisms for bevels and cuts or adds
squares minus cylinders for rounds. At **every stage**, both directed STEP
differences must be empty. The signed change must agree with the rail length
times `size² × (1 − π/4)` for rounds or `size² / 2` for bevels. The chain
report includes separate added and removed totals so errors cannot cancel.
Analytical membership, including samples
on both sides of each finish, remains active. Booleans and STEP readback
share OpenCASCADE; this is not cross-kernel validation.

Optional `private.required_finishes` is independent of the submitted program.
Example for one vertical rail on the plate:

```json
[{"id":"datum_corner","shape":["fillet","$radius",0,0,0,0,0,8,1,0,0,0,1,0]}]
```

After type and size specify sharp start XYZ, end XYZ and two orthogonal
unit vectors U and V pointing into material, with U × V pointing along
the edge. For `inner_fillet` the added patch lies along −U and −V. Each of
1–16 requirements must match a distinct, complete trimmed
STEP face even if the design does not use a finish operation. Like gauges,
requirements allow expressions and bounded `repeat`. Unlisted corners are
not forbidden. Use material gauges to protect shoulders and mating lands.
Run `python -B -m ops.finish_sweep --seed 83015` for the rotated-frame
regression using closed-form support, area and volume checks.
Run `python -B -m ops.sequence_sweep --seed 49139` for mixed internal and
external finishes on 64 rotated through-window solids. The sweep varies
stage order and compares directional supports, topology, area and volume.

## Session feature language (`data-gen/features/2`)

For tangent line/arc routes see [round sweeps](sweeps.md). Use `sweep` as
an add, cut or gauge, inspect toroidal faces with `faces:{"kind":"Torus"}`,
and require intact inner or outer bend surfaces with `required_bends`.
For changing polygon sections see [ruled lofts and section measurements](lofts.md).
Use [guided curved lofts](skin.md) to interpolate through parallel line/cubic
sections and edit longitudinal slopes at individual anchors and handles.
Use [rational profiles](nurbs.md) for exact conics and editable knot vectors.
For a single `nurbs` add, request `minimum_panel_radius_mm` to check both
principal curvatures over each full side panel, excluding joins.
For editable cubic segments see [Bézier sketches](bezier.md). `bezier` and
`bezier3d` extrude, `bezierturn` revolves, and `required_cubics` inspects
whole edges on the finished STEP, independently of the author's program.
`required_sections` is available for any program, independently of lofts.
Use [inward shelling](shells.md) directly after a supported single `add`.
For instance `{"id":"skin","op":"shell","shape":["walls","$wall",1]}`
opens the end cap. Other adds, cuts and terminal finishes can follow.

Use a literal, `$name`, or an `=` formula for shape coordinates and dimensions.
Inside a formula use plain names, parentheses, unary minus, `+ - * /`, and
`sin` or `cos` of degrees. Use compact division like `=diameter/2` to avoid
path-like strings. Each formula is capped at 128 characters and 48 syntax nodes;
intermediates must stay within ±10000. No executable Python, attribute lookup,
imports, indexing or arbitrary function calls.

`repeat` expands one feature in order. Use a positive JSON integer or a
reference like `$count` to an integer parameter, not a formula. Within a
repeated feature `idx` starts at zero; avoid naming a parameter `idx`.
The program is limited to 64 operations after expansion. Repeated IDs
gain `_0`, `_1`, etc.; expanded names must remain unique within 48 characters.
Use the original ID for edits. An executable `cad-probe` input:

```json
{"bounds":[-40,-40,0,40,40,8],"values":{"count":6,"pitch":50,"diameter":4},"program":[
  {"id":"disk","op":"add","shape":["z",0,0,0,8,40]},
  {"id":"ports","op":"cut","repeat":"$count","shape":["z","=pitch/2*cos(360/count*idx)","=pitch/2*sin(360/count*idx)",-1,10,"=diameter/2"]}
],"faces":{"kind":"Cylinder","near":[25,0,4],"within":0.01}}
```

Preview and private regions also accept `repeat`. Each region has its own
`idx`, shared by its shape and any `except` shapes. Limits after expansion:
16 preview gauges, 64 private gauges. For example, use this region to check
every through hole in the example, going clockwise from positive X:

```json
{"id":"pin","expect":"void","repeat":"$count","shape":["z","=0.5*pitch*sin(90+idx/count*360)","=0.5*pitch*cos(90+idx/count*360)",0,8,"=0.5*diameter"]}
```

Checks report `region:pin_0`, `region:pin_1`, etc. Private patterns use the
task values, not candidate feature locations. Checking one position can miss
distortion elsewhere. Void gauges alone cannot rule out oversized or extra
holes; specify required material and topology where appropriate.

All measurement actions accept `faces:{}` or filters as above. Centroid distance
is not point-to-face distance. Results from the reimported STEP include area,
surface centroid and OCC bounding boxes (not precise support limits). Use
`offset` for pages of 12. Queries are read-only and recomputed each build;
no stable topology IDs or construction references are implied. Source formulas
survive in submission.json; each case records literal expanded worker inputs.

## Circular arc sketches

For an extrusion mixing lines and circular arcs, use the `profile` or
`profile3d` header with kind `arcprofile` or `arcprofile3d`. Follow each
loop count with triples `u,v,bulge` instead of pairs. For example:

```json
["arcprofile",24,15,-1,10,4, -9,-4,0, 9,-4,1, 9,4,0, -9,4,1]
```

This makes a 10 mm deep tool with two straight sides and two semicircles.
Bulge describes the **outgoing** edge, including the closing edge. It is
the tangent of a quarter of the signed sweep: zero is straight, positive
is CCW viewed from +N, negative is CW. Use ±1 for semicircles or
±0.414213562373095 for quarter circles. Split larger sweeps. The same
encoding works for regions, exclusions and edit windows. These are
extrusions, not sections for `revolve`.

Require at least one arc, 3–24 vertices per loop, 24 total, one CCW outer
loop and up to two disjoint CW holes. Chords, arc sagittas (maximum
deviation from the chord) and height must be at least 0.001 mm; radii
are bounded at 10000 mm. Non-adjacent edges must be separated by at least
0.001 mm. The validator checks arc/arc, arc/line and line/line intersections
and rejects cusps, nested holes and degenerate joins. These are sketch
validity tolerances, not a substitute for the wall screen.

The kernel constructs circular arcs through their exact midpoints. Each
edge length, the signed area including circular segments, and the extruded
volume are checked before Boolean composition. The separate membership
checker uses chord parity corrected by circular segments and distances to
trimmed arcs. It samples the curve and both caps, not just the chord.
For a repeatable tilted-plane regression, run
`python -B -m ops.arc_sweep --seed 78301`.

Inspect the reimported result with `arcs:{}` or e.g.
`arcs:{"near":[24,15,8],"within":12,"offset":0}`. `arc_page` shows up
to 12 circular edges sorted by center, with radius, axis, midpoint and
sweep. The optional location filter refers to the **center**, not a point
on the curve. Full circles are included. This works regardless of source.

Optional `private.required_arcs` tests individual STEP edges, not the
construction used to produce them. For example, require the left top rim
of the slot in `examples/arc-slot.json`:

```json
[{"id":"left_rim","shape":["arc","=24-pitch/2",15,8,0,0,1,"=24-pitch/2-radius",15,8,180]}]
```

The fields are center XYZ, axis XYZ (either sign), arc midpoint XYZ and
unsigned sweep in degrees strictly between 0 and 360. The radius is the
center-to-midpoint distance. Each of 1–32 requirements after optional
`repeat` expansion must match one distinct unsplit circular edge. The
matching tolerances are 1e-6 mm for distances, 1e-6 degrees for sweep and
1e-7 for normalized axis distance. A split rim or polygonal substitute
fails even if a clearance gauge happens to pass. Extra edges are not
forbidden. Specify material and void regions separately; an edge by itself
does not establish wall direction or a through opening.

## Constrained sketches

Use `profile` for XY, `revolve` for a full Z turn in local radius/height,
or `profile3d` for extrusion along an arbitrary plane normal:

```text
["profile3d", x,y,z, height, nx,ny,nz, ux,uy,uz, n, u0,v0, ..., uN,vN]
```

The origin is `(x,y,z)`. The unit normal N points along positive depth.
The U direction is the normalized projection of the supplied hint onto
the plane. V = N × U. Zero or nearly parallel inputs are invalid. Sketch
vertices lie at `origin + u*U + v*V`. Use a CCW outline viewed from +N,
followed by up to two clockwise holes, each with a vertex count. Close loops
implicitly. The same literal geometry is available for gauges and `cad-diff`
windows. Constraints belong to construction features only.

For `cad-session`, `cad-openai` or `cad-probe`, add `constraints` to a
feature. See the [complete example](../examples/constrained-slot.json).
With constraints, vertex coordinates must be literal numeric seeds and counts
literal integers. They select a local solution branch, not driving dimensions.
Use expressions, `$name` or numbers for targets and placement. Indices start
at zero across all loops in order. Each repeated instance solves separately.

| Rule (JSON array) | Meaning | Equations |
|---|---|---:|
| `["at",a,u,v]` | Anchor point a | 2 |
| `["u",a,value]`, `["v",a,value]` | Fix one coordinate | 1 |
| `["du",a,b,value]`, `["dv",a,b,value]` | Signed difference b − a | 1 |
| `["horizontal",a,b]`, `["vertical",a,b]` | Equal V or equal U | 1 |
| `["mirror_u",a,b,k]`, `["mirror_v",a,b,k]` | Reflect across U=k or V=k | 2 |
| `["midpoint",a,b,c]` | Put a halfway between b and c | 2 |
| `["length",a,b,d]` | Euclidean distance d | 1 |
| `["equal",a,b,c,d]` | Equal segment lengths AB and CD | 1 |
| `["parallel",a,b,c,d]`, `["perpendicular",a,b,c,d]` | Segment directions | 1 |
| `["tangent",a,b,cu,cv,r]` | Line AB tangent to the datum circle, contact on segment. Positive r puts its center left of A→B, negative right. | 1 |
| `["radius",a,b,r]` | Drive the positive radius of the directed circular edge A→B | 1 |
| `["smooth",a,b,c]` | Forward tangent continuity at B between consecutive edges A→B and B→C; at least one must be an arc | 1 |

For constrained arc sketches, bulges are fixed numeric literals (not
unknowns); coordinates are seeds. Other segment rules refer to chords,
including `length`. With no constraints, bulges may be expressions. See
the [slotted plate](../examples/arc-slot.json) for a solved example. A
`fit` variable can target the radius rule's slot 3, not a seed or bulge.

Use exactly two independent equations per vertex **in total**. Shared
vertices are coincident by construction. Limits: 24 vertices per sketch,
64 rules per feature and 192 solved vertices per expanded program. With no
constraints, coordinates retain their existing literal or formula meaning.
The bounded least-squares solver uses an analytic Jacobian and backtracking.
It rejects nonconvergence, unresolved freedom, redundancy, invalid contours,
and row-normalized condition numbers above 10,000. It rechecks the rounded
coordinates against a 2e-9 mm residual bound. These are numerical guards,
not production tolerances or proof of a unique solution across edits.

`sketch_solutions` in preview reports the source and expanded operation,
equation count, rank, free and redundant equations, iterations, residual and
condition number. Invalid edits preserve the previous source. A conflict's
`constraint_index` identifies a large residual, not necessarily the cause.
To search a driving target instead of modifying seeds, add a zero-based
`constraint` to a `fit` variable. For the example's width rule:
`{"id":"window","constraint":4,"slot":3,"choices":["=width-1","$width","=width+1"]}`.
`slot` counts the rule name at zero. Vertex references are not fit targets.

## Check which material an edit may change

Add optional `edit_scopes` to the **private** object alongside `regions`.
For the plate example, permit enlarging only the central bore:

```json
{"edit_scopes":{"radius":{"windows":[["z",15,10,0,6,4]],"mode":"remove","minimum_change_mm3":1}}}
```

Each key names a varying public parameter. For every combination of the other
parameters, compare the first value with every alternative. For instance, two
radii and three offsets produce three radius comparisons. Input STEP files
are checked against their recorded hashes. The kernel computes both directions
of solid subtraction. Any measured material change outside the union of the
1–16 literal primitive windows rejects the submission. `remove` forbids material
gain; `add` forbids loss; `either` (default) allows both. An optional nonnegative
`minimum_change_mm3` applies to the **sum** of gain and loss (default zero).
These are fixed volumes in part coordinates, not moving feature references.

Checks run only after every individual case passes and stop at the first
violation or indeterminate result. Budget up to 30 seconds per comparison.
`edit-checks.json` and its digest in `evidence.json` stay private. They are
not part of the recovered STEP history or agent feedback. A missing comparison
or a contradiction between a zero residual and separately measured moments
blocks release. Kernel tolerances can still obscure tiny changes. These tests
do not replace dimensional requirements on features inside the windows.

### Protected exterior without a whole-part overlap estimate

`proof:"volume"` is the default. For `mode:"either"` only, a task author
can instead request `proof:"locality"` **before** evaluation. Example for
the first turn of the [routed tube](sweeps.md):

```json
{"edit_scopes":{"bend":{"proof":"locality","windows":[["box",26,-4,-4,18,19,8]],"minimum_change_mm3":1}}}
```

This is a different contract, not a fallback on failed Booleans. For each
STEP, cut away the windows and independently intersect with them. Require
nonempty protected material and balance of volume and all three first
moments between these partitions and the original. The report's `whole`,
`inside` and `outside` arrays contain volume in mm³ followed by the three
first moments in mm⁴. Compare the **protected bodies** in both directions,
including intersection volume, conservation and a separate moment check.
Any measured exterior difference blocks a pass.

The absolute volume change is at most the volume of the symmetric difference.
`change_lower_bound_mm3` uses the smaller net change from the interior and
whole-part measurements, each reduced by both volume guards (per input:
max of 1e-7 mm³ and 1e-8 times its measured volume), floored at zero. This
is a numerical screen, not a certified OCC error bound. Insufficient evidence
for a positive minimum is `unverified`, including equal-volume relocations.
With minimum zero the contract requires only an unchanged exterior. No
whole-part IoU, separate gains/losses or exact change volume are inferred.
Use the default proof for those quantities or one-way edits. `cad-diff`
accepts the same policy; competition and corpus comparisons still use the
default volume proof.

## Wall and bore inspection

Use [`required_walls`](shells.md#local-wall-requirements) for numerical
thickness checks on the finished STEP. This is independent of `shell` and
does not replace `minimum_web_mm` or general region checks.

`build`, `edit`, `inspect`, `restore`, `cad-probe` and the task's `private`
object accept `minimum_web_mm` and `through_bores`. An agent's preview cannot
set the private contract. Use a number ≥0.5 to tighten the [sampled wall
screen](quality.md); the default is 0.5 mm. Neither option is carried to a
later action implicitly. `repair` and `fit` still use region objectives and
the default screen. Reinspect with the desired options after a repair.

For a straight 4 mm through hole in a 30 × 20 × 6 mm plate:

```json
{"bounds":[0,0,0,30,20,6],"minimum_web_mm":1,
 "program":[{"id":"plate","op":"add","shape":["box",0,0,0,30,20,6]},
            {"id":"cut","op":"cut","shape":["z",15,10,-1,8,2]}],
 "through_bores":[{"id":"pin","shape":["z",15,10,0,6,2],
                   "center_tolerance_mm":0.02,"diameter_tolerance_mm":0.01}],
 "faces":{"kind":"Cylinder"}}
```

Supply the actual envelope-to-envelope span and **radius**, not the overlong
cutter. Position tolerance is maximum radial center displacement at either
rim; size tolerance is absolute **diameter** deviation. An additional 1e-6 mm
numerical guard is applied. This is a fixed-coordinate CAD comparison, not a
GD&T or shop inspection certificate. Use `repeat` and formulas in `shape`
as for regions (16 expanded preview bores or 64 private). List all openings
on both envelope planes for each specified axis. The checker requires one
planar support at each end, two full circular rims and a continuous inward
cylindrical wall. It rejects extra openings, ambiguous matches, reused walls,
blind, interrupted or stepped holes. Split supports may be unverified. This
contract is inappropriate for counterbores, countersinks or cross-drilling.
Use regions and topology to protect other features and exclude hidden cavities.
Face inspection reports cylinder `diameter_mm`, `inward`, `axis` and an
`axis_point_mm` on the infinite axis (not necessarily a rim center).

## STEP sections

Request e.g. `"sections":{"x":15,"y":10,"z":3}` in a measurement. Choose
one to three planes strictly inside the requested bounds, in mm. The worker
intersects copies of the reimported solid with the planes, measures face
areas, then samples the boundary curves and fills the trimmed faces. Each
panel reports kernel area, approximate raster area, face count, overlay pixel
counts, lower-left origin and pixel pitch. The views in sorted axis order
show YZ, XZ, XY respectively (right, up). Each panel fits the union of
requested and measured extents with padding; scales can differ.

Offline feedback includes a 192 × 192 `mask` per plane: hex bytes, four
2-bit indices per byte, most significant first, rows from the top. Indices
0–3: empty, material, excess, missing. The last two use only agent gauges.
`sections.png` in the turn directory is a 2× enlargement. For standalone
use, `cad-probe examples/offset-bore.json --sheet NEW.png` writes the image
instead of returning raw masks. An empty `sections` result means unavailable,
not a verified empty cut. Subpixel features and tangent cuts can mislead;
never score a part by overlay pixels. Preview gauge failures also report the
largest residual solid's centroid and OCC box; a centroid need not lie inside.

## Automatic pocket redesign

Build the `program` in [floor-coverage.json](../examples/floor-coverage.json)
with its stated bounds, then send [redesign.json](../examples/redesign.json)
as the next **session action**, not as a probe. No patches or candidate
dimensions are required. Use `submit` separately. Only a selected geometry
change creates a revision, which you can inspect, edit or restore as usual.

* `id` names one unrepeated, unconstrained `cut`: a `box`, `profile` or
  `profile3d`. Box dimensions, sketch placement and extrusion depth can use
  expressions. Polygon vertices and loop counts must be literal; the tool
  will not silently freeze a constraint solution or a parameterized outline.
* Give `discover_access` one fixed tool and `minimum_floor_fraction`, or
  enable [staged coverage](milling.md#staged-cutter-coverage) to compare
  up to four tools. `single_entry:true` applies to each selected cutter.
  Optional `billet_milling` and `minimum_web_mm` are additional checks.
* With `staged:true`, `status:pass` and `selected:0` mean the original
  design passed at every sampled setting. See `trials[0].settings` for
  the selected tool indices and residual after each stage. No geometric
  alternatives run in this case. When a verified failure does require an
  edit, Hexera uses a missed boundary witness from the smallest eligible
  cutter (or the smallest measured cutter if all require multiple entries)
  and rechecks the entire tool list after the change. An inconclusive
  holder-limited shortfall never authorizes redesign.
* Supply `regions` protecting **both material and void**, and 1–16 fixed
  literal `change_windows` in world coordinates. Unlike `removal_windows`,
  these authorize **both gains and losses** inside their union. Protect any
  critical interface inside the windows with gauges. Unspecified functions
  are not inferred. This changes the design before machining, not an
  already cut part.
* Hexera measures the incumbent at up to three public settings. It needs
  passing ordinary checks and one unobstructed, cutter-limited pocket with a
  measured coverage or connectivity defect. It checks the cut against the
  imported floor's height, area, island count, and each boundary segment's
  endpoints and midpoint. Missing or ambiguous evidence stops selection.
* Up to three generated alternatives run in parallel. Each must pass all
  checks at every sampled setting with distinct measured results across
  settings. The tool remeasures [floor reach](milling.md#finite-radius-floor-coverage)
  and checks independently imported STEP differences. It minimizes peak,
  then total, **added plus removed** volume in mm³, breaking ties by proposal
  order. No global minimum is claimed. `selected:0` keeps the original;
  `trials` reports sampled fractions, entry counts, and measured changes
  when available. A failed branch can stop at its first failing setting.
  This advisory search does not replace the separate private evaluation.

### Branching cavity mouth rounding

Build the `program` from [corrective-tooling.json](../examples/corrective-tooling.json)
with its bounds, then send [cavity-rounding.json](../examples/cavity-rounding.json)
as a session action. The action tightens `maximum_remnant_mm3` to 1 and
authorizes material **addition only** in five small windows. The original
design is kept if tooling alone passes all sampled settings.

Name the complete mouth cut, not a lower pocket. Use an XY box or a
literal polygon (`profile` or `profile3d`); placement and depth expressions
are retained. Each over-limit region must identify two adjacent outer spans
at a convex right angle on that mouth. A lower-layer violation, holder-only
failure or unmapped defect cannot authorize rounding. Keep critical voids
and material protected with gauges, including any inside the windows.

The planner tries radii 0.05, 0.25 and 0.5 mm above the largest implicated
mouth cutter radius across failed samples. It reruns the complete tree,
matches the edited cut to the imported mouth, checks unchanged islands and
lower contours, depths and dependencies, and compares the STEP difference
against the authorized windows, number of added pieces and analytical added volume. It minimizes
the worst then total changed volume among passing trials. Review `selected`
and `trials`; `submit` is still separate.

### Branching cavity holder relief

Build [branching-pocket.json](../examples/branching-pocket.json)'s program
with its stated bounds, then send [cavity-relief.json](../examples/cavity-relief.json).
This action uses an 8 mm radius holder on the fine cutter. It opts into
**removal only** with `holder_relief:true` on `redesign`, not inside
`discover_access`. Require `staged:true`, `cavity_tree:true`, `residual_map:true`
and a floor threshold. A remnant cap alone never authorizes rounding.
A passing tool assignment keeps the original design.

Target a literal `profile` or `profile3d` mouth. The reported holder shortfall
must match a single straight wall with perpendicular neighbors opposite a
rectangular direct child. All failed samples must implicate the same source
edge (`wall`, zero-based). Hexera moves the entire edge outward by the worst
deficit plus 0.05, 0.25 or 0.5 mm. It checks the full tree again, preserves
lower boundaries and islands, and requires a single removed piece matching
the expected strip volume inside the authorized windows. Protect required
lands with material gauges. Inspect `holder_margins` on passing settings.
Use `explore` for alternatives that need multiple wall edits.

### Comparing seat relocation with widening

Build the branching pocket above, then send
[cavity-relocation.json](../examples/cavity-relocation.json). With
`holder_relief:true`, add `relocate:{"id":"seat","windows":[...]}` instead
of `rounding_windows`. Only use this if the seat position is negotiable.
Protect all functional interfaces with material and void gauges.

Hexera checks tooling first. For each of the three proposed wall offsets it
also tries translating the named unrepeated box cut away from the obstruction
along one world axis. The box must match the measured rectangular direct
child at every sample, with no islands or descendants. The mouth and other
nodes must stay fixed during translation. Its two changed strips must each
be one piece of the expected volume inside `relocate.windows`. The separate
`change_windows` apply only to mouth widening. An unmatched seat cannot
move; authorized mouth proposals can still compete.

With the example's 7.5 mm holder radius, a 0.8 mm move adds and removes
57.6 mm³ each. Its 115.2 mm³ total change beats 172.8 mm³ for widening.
`shift_mm` reports the world XYZ displacement. A 1.25 mm move fails at
the opposite wall. The score measures geometry change, not functional
equivalence or machining cost.

### Split holder relief

Build the same branching pocket and send [cavity-split.json](../examples/cavity-split.json).
Set `split:true` inside `relocate` to authorize changing **both** features in
one revision. Use at most 16 fixed windows in total. Without this option,
widening and relocation remain alternatives. Combining relocation with
`rounding_windows` requires [adaptive splitting](#adaptive-relief-with-corner-rounding).

After tooling, the planner compares single-feature candidates and three
splits of the worst sampled shortfall plus 0.05 mm. The opening takes
3/8, 4/8 or 5/8 and the seat takes the rest. A verified partial widening
must fit `change_windows` and preserve the lower geometry. If it still
fails on the same wall and child, the planner tests the complementary
translation against `relocate.windows`. The final design must pass the
full tree and public checks at every sampled setting. Its direct STEP
difference must fit the union and agree with the separate changes in the
two axial layers. `relief_trial` links each split to its widening report.

Here each feature is limited to 0.50 mm and the initial holder margin is
−0.75 mm. A 0.30 mm widening plus a 0.50 mm translation leaves 0.05 mm
margin and changes 136.8 mm³. This is a bounded comparison, not a continuous
optimizer; a failed search does not prove that no feasible split exists.

### Adaptive split holder relief

Build [the branching pocket](../examples/branching-pocket.json) and send
[cavity-adaptive.json](../examples/cavity-adaptive.json). Set both `split:true`
and `adaptive:true` inside `relocate`. This replaces the three fixed fractions
with up to three window-based proposals. Both window lists must use boxes.

At each sampled setting, the planner measures how far the entire mouth wall
can move outward and both seat faces can move inward in their respective
window unions. Adjacent boxes can cover a face together. A gap stops the
travel. The smallest limits across settings determine the common interval:
for target correction `T`, widening `w` must satisfy `0 < w < T`,
`w <= wall_limit` and `T - w <= seat_limit`.

The planner tries the interval endpoints and midpoint, replacing a zero-share
endpoint with the nearest quarter point and dropping duplicates. Single-feature
trials still run separately. The `allocation` report records `target_mm`,
`wall_limit_mm`, `seat_limit_mm` and the proposed `extensions_mm`. An empty
list means no shared proposal at this target, not that the part is impossible
to machine. The same independent STEP and access checks decide which trials pass.

Here the mouth can widen 0.17 mm and the seat can move 0.65 mm. For a 0.80 mm
target the fixed fractions all exceed the mouth limit. The adaptive search
tests 0.15, 0.16 and 0.17 mm. The 0.15 mm widening and 0.65 mm seat shift
change 126 mm³ and leave 0.05 mm of holder clearance.

### Coordinated cavity repair

Build the same branching pocket, then send
[cavity-coordinated.json](../examples/cavity-coordinated.json). This adds
`maximum_remnant_mm3:1` to the discovery query and `rounding_windows` to
the action. Use at most 16 fixed windows in total. `change_windows` allow
only the wall removal; `rounding_windows` allow only subsequent additions
at corners of the **widened** mouth. The windows may overlap.

After checking tooling, Hexera tries up to three wall offsets. Only a
verified, in-scope widening with mapped over-limit mouth corners across
the failed samples may seed up to three rounding trials. An intermediate
that fails manufacturing cannot be selected. A passing widening needs no
rounding. Each combined trial names its `relief_trial` and must pass the
complete manufacturing screen and public checks at every sampled setting.

Hexera compares the original and widened solids, the widened and rounded
solids, and the original and final solids. The final comparison checks the
union of both sets of windows and determines the score. In the example,
1.30 mm relief removes 280.8 mm³ and 2.05 mm radii add 27.056 mm³ relative
to that widening. Of this, `restored_mm3` is 10.402 mm³ inside the strip.
The final difference is 270.398 mm³ removed and 16.654 mm³ added, with
0.05 mm minimum holder margin and 0.858 mm³ largest projected remnant.
These are geometric screening results, not a machining tolerance guarantee.

### Adaptive relief with corner rounding

Build [the branching pocket](../examples/branching-pocket.json), then send
[cavity-compound.json](../examples/cavity-compound.json). This combines
`relocate.split:true`, `relocate.adaptive:true`, a `maximum_remnant_mm3`
limit and explicit `rounding_windows`. The 16-window limit applies across
all three lists. Corner permissions cannot expand wall or seat travel.

After tooling, a verified wall edit, seat translation or completed split
can seed rounding if the remaining failures map to mouth corners. An
unfinished split cannot. Follow `relief_trial` from the rounded result to
the pre-rounding trial and, for a split, again to the partial widening.
Rounding must preserve the parent's lower geometry and fit its own addition
windows. Only the wall removal can overlap the corner additions. The direct
original-to-final STEP comparison checks the combined windows and sets the
score. Failed intermediates never become revisions.

Here a 0.15 mm widening and 0.65 mm translation clear the holder but leave
excess stock. Rounding five corners to 2.05 mm reduces the largest projected
remnant to 0.858 mm³, below the 1 mm³ limit. The final change is 147.537 mm³,
including both sides of the seat translation and excluding double-counted
overlap at the mouth.

### Relieving a stepped opening

For [stepped coverage](milling.md#stepped-pockets), use the same `redesign`
action, but name the outer `box` cut. To reproduce the example, build the
program from [stepped-pocket.json](../examples/stepped-pocket.json) with
the mouth changed to `["box",4,5,6,32,22,7]`, then send
[stepped-relief.json](../examples/stepped-relief.json). Both tool centers
can enter, but the padded lower holder lacks 0.75 mm at the two Y walls.

The search first checks tooling without editing the part. A measured
outer-holder conflict can generate up to three widening edits using the
worst sampled flank deficits plus 0.05, 0.25 or 0.5 mm. These are trial
allowances, not verification tolerances. Every candidate repeats the
sequence checks. Here the selected extension is 0.8 mm per Y wall and the
independent STEP difference measures 307.2 mm³ removed. The stepped mode
allows **removal only** within `change_windows`, keeps the mouth depth and
all measured lower rectangles and depths, and requires the usual material
and void gauges. A slimmer holder may avoid the edit entirely. It does not
reshape internal shoulders or solve a residual-only failure by widening.

## Measured repair

Start from a build. Supply your own gauges; do not infer acceptance from them.
For the offset-bore example, on the radius grid `[2,3]`, try:

```json
{"tool":"fit","variables":[
  {"id":"bore","slot":1,"choices":[13,14,15,16,17]},
  {"id":"bore","slot":2,"choices":[8,9,10,11,12]},
  {"id":"bore","slot":3,"choices":[-1,1,2]},
  {"id":"bore","slot":5,"choices":["=radius*1.1","$radius","=radius*0.9"]}
],"regions":[
  {"id":"pin","expect":"void","shape":["z",15,10,0,6,"$radius"]},
  {"id":"rim","expect":"material","shape":["ring_z",15,10,0,6,"$radius",5]}
]}
```

* `fit` replaces 1–4 distinct shape slots, never the primitive at index 0.
  Each list has 2–8 choices, product ≤512. A sandbox samples interior points
  near gauge and exclusion boundaries at five scales, then checks constructive
  membership across settings. Loss combines fraction of wrong-side points and
  bounded margin deficit. Sort by worst setting, then sum and choice indices.
  Invalid programs, unchanged source and duplicate resolved alternatives are
  skipped. This screen can miss a good solution; it is not a distance oracle.
* On finished solids `fit` accepts **only size slot 1** on finish features.
  The sandbox builds the incumbent once per public search setting and uses
  its selected edge frames to estimate signed patches for the candidate sizes.
  No such estimate can win directly: the measured search rebuilds shortlisted
  candidates, checks the finish stages and vetoes changed rail frames. Use
  `repair` or `edit` for selector or underlying geometry changes.
* `repair` skips screening. Supply `patches` instead of `variables`: 1–3 lists
  of full named steps, each list applied independently to the same incumbent.
  For instance, `"patches":[[{"id":"bore","op":"cut","shape":["z",15,10,-1,8,"$radius"]}]]`.
* For subtractive machining repairs only, add `removal_windows` (1–16
  fixed, literal volumes, in the same frame as `bounds`) and a nonempty
  `billet_milling.access`. This opts into stricter selection. Each challenger
  must pass **all** gauges and machining checks at **every sampled setting**.
  A fresh sandbox compares the original and candidate STEP solids, requiring
  at least 1e-8 mm³ removed, no material added, and no changes outside the
  union of windows. No approximate overlap fallback is allowed. Up to nine
  additional comparisons, each limited to 30 s, may be needed. Local
  `difference.json` files retain full evidence. `trials` reports per-setting
  `removed_mm3` for successful cuts; failed comparisons report `removal_status`
  and, when measured, `added_mm3` and `outside_mm3`. Prefer the smallest
  **peak** removal, then smallest sum, then input order. A passing incumbent
  wins. Failure to verify a challenger cannot displace it. `fit` does not
  accept this option. Fixed windows apply only to this repair, not to later
  edits; use independent private requirements for final acceptance.
* Both actions require `regions`. Compare the incumbent and at most three
  challengers with fresh CAD workers at nominal and up to two farthest-first
  settings (normalized parameter ranges). First establish the full baseline;
  an incomplete baseline stops the search. Then measure up to three independent
  challengers concurrently, each in setting order. Compare in patch order,
  not completion order. Up to 12 CAD cases per turn, 30 s per case, plus
  a 15 s screen for `fit`. No model calls inside this search.
  Optional [billet_milling](milling.md) adds agent-selected machining checks
  to the measured comparisons, not to the analytical prefilter.
* Each branch must have valid structural checks. Challengers must use all
  parameters and give distinct sampled signatures. A larger violation fraction
  on **any** tested gauge at **any** setting vetoes a challenger. Rank remaining
  branches lexicographically by failed gauge count, maximum and sum of violation
  fractions. Keep the incumbent on a tie. Structural failures need `edit` or
  `build`, not `fit`. A winning partial repair can still have failed gauges.
* `selected=0` retains the program. Positive indices refer to the input patches
  or the shortlist, starting at 1. The worst selected setting is returned with
  `trials` and `settings`. The turn retains branch sources, literal CAD cases,
  and, for `fit`, the complete local ranking and search space. A private verdict
  can still reject a perfect preview on an untested setting or missing requirement.

Research context (adaptations, not reproductions): VISTA-CAD (arXiv:2612.02631)
separates proposing edits from judging them. StepCAD (arXiv:2610.03799) uses
geometry-guided local search. NumCAD (arXiv:2612.23178) studies coupled numeric
parameters and geometry feedback. Here there is no target mesh or image, no
learned scoring function, no model training, and no private reward during search.
The scripted controls in `tests/test_repair.py` exercise a misplaced blind bore,
a rotated recess, a translated pattern and deliberately misleading preview wins.
These tests include the right answer in the candidate space; they do not test
whether a model can invent it, choose the right gauges or author a novel design.

## Paid pilot

`cad-openai TASK NEW_DIRECTORY --turns 6 --approve-cents 50 --send-public-design`
opts into one online design session. Add `--from-goal` to use a text goal
instead of a task, with 4–8 calls **total**, including both planning calls
under the same spending cap. This additionally sends the goal to the provider,
which generates the public brief and then the private gauges in separate
requests. Those generated gauges are never sent back to the designer. Do not
use this mode for confidential or independently held-out specifications.
Keep both paths outside the repository.
The trusted host reads OPENAI_API_KEY from the parent directory's .env, not
from shell arguments. It sends OpenAI the public brief, dimensions, generated
program and numeric preview observations as text with store=false. Only with
the additional `--send-sections` flag may it also send the last requested
preview's section sheet as a PNG. Image input counts against the call budget.
Raw masks are excluded from model text in both modes. No STEP files,
private fixtures or final evaluation results are included. Use only approved
nonconfidential tasks. Geometry workers remain network isolated.

This is a per-invocation local token-cost guard, not an account limit. The
fixed GPT-5.4 mini snapshot uses default tier. Recheck rates before use:
the ledger budgets 1 and 5 micro-USD per input and output token respectively.
Each call requires 420,480 micro-USD remaining (400k context plus 4096 output
tokens); lower budgets cannot dispatch. Settled calls use reported usage at
those conservative rates. No retries or resume. On an uncertain charge retain
the ledger and reconcile manually before another run. The design subdirectory
contains the private session. Never publish this directory or the ledger.

For new live calls, `started_at` is Unix time in seconds and `request` is
also sent as `X-Client-Request-Id`. Use these to investigate a timeout.
`trace` can include HTTP status, a recognized server request ID and a fixed
failure category, not provider error bodies. A crash may leave no trace.
`reserved` means the maximum is held, **not** a measured bill, even for
HTTP errors. `settled` with `invalid_output` means usage was validated but
the reply could not be released to the CAD session. Do not retry either
case automatically. Reconcile unknown charges against provider records.