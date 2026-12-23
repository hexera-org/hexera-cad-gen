# Straight tool access from a solid billet

Use this opt-in screen for one continuous solid **machined from solid stock**,
not for assemblies, plugged channels, hollow feedstock, casting or additive
processes. The final imported STEP, not the author's declared cutting tools,
determines interference. No mesh, toolpath generation or physics is involved.

## Try the example

```sh
./data-gen cad-probe examples/milling-access.json
```

The flat tool can enter from `zmax`. From `zmin` its sweep would remove about
12.57 mm³ of the pocket floor. Shorten `stickout_mm` from 6 to 4.25 and the
padded holder hits the top rim even from `zmax`. Inspect
`checks.billet_milling.targets.seat_floor.routes`, not just the overall status.

## Contract

Omit `billet_milling` for process-neutral checks. `"billet_milling":{}` only
forbids sealed cavities: require one boundary shell on the verified single
solid. A through passage is not an enclosed void. A vent can remove the
extra shell while still being far too small for a cutter.

## Discover targets and compare tools

For public previews, `discover_access` needs tooling dimensions **but no
target positions or approach directions**. Run:

```sh
./data-gen cad-probe examples/discover-access.json
```

The example has a flat-bottomed bore and a rectangular pocket. The shorter
tool collides with the rim of the bore; the longer tool can reach both
centers from `zmax`. Inspect `discovery` separately from the CAD `status`.
To request discovery on the current design:

```json
{"tool":"inspect","discover_access":{"tools":[
  {"cutter_radius_mm":2,"stickout_mm":4.25,"holder_radius_mm":5,"holder_clearance_mm":0.25},
  {"cutter_radius_mm":2,"stickout_mm":6,"holder_radius_mm":5,"holder_clearance_mm":0.25}
]}}
```

* Supply 1–4 fixed tools. Use this query with a probe, build, edit, inspect,
  restore or batch child. [Parallel exploration](session.md#parallel-design-exploration)
  accepts discovery with a required floor fraction; private acceptance does
  not use these author-selected checks. Discovery only
  runs on a passing preview. It neither changes the design nor grants a
  manufacturing pass. Use a batch to compare settings.
* Recognition uses the reimported STEP. It looks for inward, axis-aligned
  full cylinders bounded by two complete circular rims on planar supports,
  and interior axis-normal floors with perpendicular walls, including rotated,
  concave and circular-arc outlines and up to two islands.
  Through segments are checked all the way to the opposite rim in each
  direction. Blind bores require a disk floor. A coaxial annular shoulder
  and the narrower bore below it produce separate centerline witnesses;
  neither certifies that the entire shoulder can be cut. The feature list is sorted
  spatially; positions and zero-based indices are local to this setting.
* `radius_limit_mm` is the centered disk limit at the measured feature,
  **not** a guarantee of access. Each `trials` entry corresponds to a supplied
  tool, with depth, stickout sufficient to keep the padded holder outside
  the envelope, and detected collision volumes by segment. The ordinary
  billet screen checks each route. A smaller stickout may still work if the
  holder clears the entry. At most 24 tool/feature/side trials are allowed.
* No recognized features, unresolved measurements, unsupported inward
  cylinders or excess work can yield `unverified`. Sealed cavities fail.
  By default a discovery pass means only that every **recognized** feature has a clear
  centerline with the supplied tools. Add the optional coverage screen below
  for finite-radius corner and passage checks. Neither mode establishes a toolpath.
* On success, `suggested` is a `billet_milling` policy at the inspected
  setting. The search minimizes distinct entry sides, then distinct tool
  indices, then prefers earlier tools and lexicographic sides. Review before
  reuse; replace literal coordinates with formulas for moving targets.
* For a single blocked feature with a measured holder collision and clear
  cutter, `relief_options` ranks tool/side alternatives by the measured
  interference volume at this setting, breaking ties by tool index and side.
  `repair_trial` is the first option's `trial`. Each option has its own
  `billet_milling` policy, proposed `patches` and `removal_windows` limited
  to its padded holder sweep. Do not mix contracts or silently switch tools.
  The proposal is not a verified or necessarily manufacturable fix. Add
  `tool: repair` and mandatory `regions` protecting material, interfaces and
  clearances; use the original revision and inspect the result. The
  [scoped repair](session.md#measured-repair) compares the actual STEPs
  across sampled settings. It cannot protect requirements omitted inside
  the windows. Final evaluation uses independently specified checks.

### Pocket floors and overhangs

`./data-gen cad-probe examples/pocket-access.json` combines an L-shaped
floor, a protected island of stock and a rounded slot. The worker reconstructs
trimmed wires from STEP lines and circles, checks their orientation against the
adjacent walls and compares integrated area to the imported face. Sketch
limits apply (three loops, 24 spans after splitting major arcs). Open-sided
recesses, tilted floors, spline boundaries and sloping walls are outside this
recognizer. Unsupported geometry may be skipped; a pass never implies every
surface was recognized.

The area centroid can lie outside the pocket or on an island. The worker
searches for a disk using signed distances to the actual trimmed segments and
arcs. `radius_limit_mm` is the clearance at the returned point, while
`radius_upper_mm` bounds the largest possible disk on this floor. Subdivision
stops at a 0.001 mm gap or a fixed work limit. A cutter between the two bounds
is `unverified` rather than rejected as oversized. Even a feasible disk still
requires a clear tool and holder sweep.

`obstruction_mm3` measures retained material in the entire floor extrusion
toward the stock envelope, excluding islands. Positive interference flags
`occluded` and withholds suggestions even if the centerline clears. This
is an axial visibility check, not proof a finite-radius tool can machine the
whole floor. An explicit `billet_milling` recheck of the suggested centers
does not repeat the projection test. Rediscover after geometry changes.

### Finite-radius floor coverage

`./data-gen cad-probe examples/floor-coverage.json` compares two tools in a
two-chamber pocket. Both pass at the original center. Only the smaller tool
reaches at least 99% of the floor with one connected set of center positions.
Add these fields **inside** `discover_access`, alongside `tools`:

```json
{"minimum_floor_fraction":0.99,"single_entry":true}
```

* The fraction must be in (0, 1]. Each recognized planar line/arc pocket
  floor needs a qualifying tool. There must be at least one such floor.
  Bores and annular shoulders still get centerline checks, not area claims.
  An overhang vetoes the result even if a chosen tool center is clear.
* For a clear projection, shrink the floor inward by cutter radius, expanding
  islands. The resulting loops bound the allowed **center** regions. Grow those
  regions back by the cutter radius to obtain the swept footprint. The worker
  intersects trimmed lines and circular arcs, discards hidden spans and
  integrates oriented loops including circular segments. A separate signed
  distance membership check can veto but never supply an area. Ambiguous
  contacts, exact-width channels, degenerate arcs, or exceeding 96 offset
  spans or 1,024 pieces per pass can return `unverified`. Full coverage
  requires matching the original boundary, not merely equal rounded areas.
* Each trial's `coverage` gives `center_components`, `center_area_mm2`,
  `reachable_mm2`, `unreachable_mm2`, `fraction` and `entries_mm` in world
  coordinates. `single_entry` defaults to false: a passing tool may need to
  retract between disconnected regions. True requires one connected center
  region per floor. Entry positions for a passing route are checked with
  separate cutter/holder sweeps, within the existing 24-route budget. Every
  selected component gets a target in `suggested`. A later `billet_milling`
  check tests only those positions, not the areas or connectivity.
  `missed_point_mm`, when present, is one missed boundary point (from the
  endpoints and midpoints of floor trims). `missed_distance_mm` is its gap
  to the swept footprint, not a global maximum. `routes_budgeted` counts
  initial trial slots plus additional entry sweeps. An unverified trial does
  not get a recommendation even when the original centerline is clear.
* If the padded holder enters the envelope, require its entire footprint to
  stay within the projected floor. Only the cutter contributes swept area.
  This is conservative where a wider opening could clear the holder:
  `holder_limited` marks this case and insufficient coverage is `unverified`
  rather than a claim that no toolpath exists. These are advisory geometric
  checks on the current setting, not a simulation of stock removal or a
  guarantee about unrecognized faces, flutes, fixturing or motion planning.

`"$PYTHON" -B -m ops.reach_sweep --seed 97531` checks the swept area against
closed-form corner and circular-segment losses, then rechecks all suggested
entries in a fresh worker for each of the six stock directions.

`"$PYTHON" -B -m ops.pocket_sweep --seed 95231` checks analytical disk
limits, projected volumes and remeasured tool access from all six sides.

`"$PYTHON" -B -m ops.discovery_sweep --seed 87119` generates 108 controls
across all six entry directions and rechecks the suggested contracts.
Add `--relief` to rebuild 72 cylindrical cases with the proposed holder
clearance cuts, check the original targets and rediscover the new shoulders.
Use `--scoped` instead to first compare both a larger and a minimal relief
against the same access contract and check measured removal analytically.

### Staged cutter coverage

`./data-gen cad-probe examples/staged-coverage.json` measures two tools on
the same floor. Set `staged:true` and `minimum_floor_fraction` inside
`discover_access`. Optional `maximum_residual_mm3` limits remaining projected
stock, including a limit of zero. Both limits must pass. Without `staged`,
the existing independent-tool selection is unchanged.

| Tool or combination | Floor reach | Projected residual |
| --- | ---: | ---: |
| 2 mm cutter radius alone | 87.04% | 90.71 mm³ |
| 0.75 mm radius, shorter stickout alone | 94.20% | 40.59 mm³ |
| Both, in that order | 96.71% | 23.03 mm³ |

The 2 mm tool reaches chamber walls that the short tool's padded holder
keeps it away from. The short tool reaches into the passage. Of 700 mm³
of projected stock, the first tool covers 609.29 mm³. The second covers
only **67.69 mm³ more**. Their common volume is not counted twice. If a
smaller cutter also keeps its holder clear, its footprint contains every
larger cutter's footprint: adding a rougher cannot improve final reach.

* This mode needs one recognized, unobstructed pocket, no other recognized
  features or unsupported inward cylinders. It models a straight prism from
  the imported floor to the envelope plane, excluding islands. Each cutter
  gets credit only for its **full-depth** footprint, never the holder's
  volume. The residual is not a measurement of physical stock after a CAM
  operation: shallower passes, stepped mouths, existing voids, fixtures,
  cutting order feasibility and tool motion are not simulated.
* A passing **trial** means that the sweep and all its entries were
  measured. Only `discovery.status` says whether the combined requirements
  passed. `single_entry:true` excludes tools with disconnected center
  regions. A holder-limited miss can be inconclusive. Entry checks share
  the existing 24-route budget. `suggested` rechecks selected entries only.
* `stages` lists eligible tools in supplied order. `plan` is the first
  passing subset with the fewest tools, breaking ties by zero-based input
  index. Each list starts from the original stock. `new_mm3` counts the
  additional volume covered at that stage, `fraction` is cumulative, and
  `residual_mm2` and `residual_mm3` are the remaining floor and prism.
* The worker extrudes line/arc sweeps and fragments the prism into disjoint
  `stock_cells` grouped by tool membership (`mask` bit *i* = tool *i*).
  It also subtracts each multi-tool subset from a fresh copy (`stock_checks`,
  at most 11). The verifier checks volume balance, each tool's analytical
  area times depth, disk nesting and every subset residual. Both Boolean
  operations use OpenCASCADE. An ambiguous partition is `unverified`.
* `explore` reports the selected indices per setting, peak residual volume
  and count of distinct tool indices used across settings. `promote`
  remeasures the screen. [Redesign](session.md#automatic-pocket-redesign)
  checks for a passing tooling choice before changing geometry. These
  public screens do not change hidden acceptance criteria.

`"$PYTHON" -B -m ops.stages_sweep --seed 67373` checks six approach sides,
varying depth, nested and complementary footprints, entry and volume vetoes.

### Stepped pockets

Run `./data-gen cad-probe examples/stepped-pocket.json`. Use `stepped:true`
with `staged:true` and `minimum_floor_fraction` inside `discover_access`.
This is a different model from combining cutters on a single floor:
it assigns **one cutter to each level**, top down. The tool list is a
catalog, not a required sequence. A tool may be reused. Up to four tools
and four levels give at most 256 assignments. Passing assignments minimize
distinct tool indices, then tool changes, then total residual volume, with
input indices breaking ties.

The worker reconstructs one stack of 2–4 strictly nested, axis-aligned
rectangular cuts in rectangular stock matching `bounds`. It reads planes
and line trims from the imported STEP, matches openings to shoulders, checks
the material surrounding the stack, and tests each layer for obstructions.
Cut history does not determine the machining order. `levels` are ordered
from the mouth to the bottom. `rect_mm` is `[low_u,low_v,high_u,high_v]`
in world coordinates on YZ, ZX or XY for X, Y or Z entry respectively.
Depth is a positive distance from the named envelope side. Holes, islands,
multiple stacks, sloping walls, curved boundaries, extra stock features and
uncertain partitions are outside this mode and return `unverified`.

The example uses a 32 × 24 mm opening and a 16 × 12 mm lower seat:

| Cut | Depth from stock | Layer thickness | Exposed floor reach | Stock remaining |
| --- | ---: | ---: | ---: | ---: |
| 2 mm radius cutter | 6 mm | 6 mm | 99.40% | 596.60 mm³ |
| 1 mm radius cutter | 9 mm | 3 mm | 99.55% | 23.18 mm³ |

* `projected_stock_mm3` is the sum of disjoint layer volumes, here 5,184
  mm³. Each `plan` stage reports `new_mm3`, `layer_residual_mm3` and
  `residual_mm3` (including deeper uncut layers). A shoulder's coverage
  denominator excludes the next opening. The worker partitions each swept
  layer; the verifier checks the four corner losses against `(4−π)r²`
  times layer thickness. `minimum_floor_fraction` applies separately to
  every exposed floor. `maximum_residual_mm3` caps the sum of remaining
  stock after the last stage. `summary.fraction` is the worst floor.
* Individual trial status refers to the central axial entry against the
  finished part. Only `discovery.status` measures whether a sequence passes.
  Effective stickout must span the current layer. Every earlier cut must
  clear the next rectangle, including its corners. Wherever the padded
  holder enters a prior layer, its entire motion over the cutter-center
  rectangle must fit the **rounded opening actually swept** there. The
  four extreme center positions suffice because the opening is convex.
  `holder_margins` reports clearance beyond the specified padding. In the
  example the lower holder has 0.25 mm left, even though its padded diameter
  exceeds the seat width. `suggested` rechecks center entries only.
* The rectangular center region must have positive area and is connected.
  `single_entry` is therefore satisfied per accepted stage. A failed
  assignment does not prove the part impossible to machine: this screen
  does not search partial sweeps, multiple passes per layer, alternate
  fixtures, or continuous toolpaths. STEP and Boolean checks still use
  OpenCASCADE. Do not use the result as CAM certification.

`"$PYTHON" -B -m ops.stepped_sweep --seed 48371` tests all six stock sides,
varying lower depths, a restricted mouth, a slimmer holder and a residual veto.

### Branching cavities

Use `staged:true,cavity_tree:true` **instead of** `stepped:true` for one
axial pocket tree in rectangular stock matching `bounds`. Run
`./data-gen cad-probe examples/branching-pocket.json` for a concave opening
with a rectangular seat and a deeper round-ended slot. Check
`discovery.status` separately from the ordinary build result.

| Selected stage | Depth from stock | Cutter radius | Exposed floor reach | Stock left |
| --- | ---: | ---: | ---: | ---: |
| Common opening | 6 mm | 2 mm | 99.64% | 2,104.99 mm³ |
| Round-ended slot | 12 mm | 2 mm | 100% | 1,033.75 mm³ |
| Rectangular seat | 10 mm | 1 mm | 99.66% | 29.19 mm³ |

The 1 mm tool has insufficient effective stickout for the slot. The 2 mm
tool would miss the 99% requirement in the seat. Visiting the deeper slot
first needs one tool change instead of two. The seat consumes 4 mm of new
depth and the slot 6 mm, **both measured from the common opening**. Stock
removed above the branches counts only once.

* The worker follows shared STEP walls between opening and floor trims.
  Wall normals distinguish retained islands from lower cavities. Each
  `nodes` item reports its zero-based `parent` (`-1` for the root), depth,
  exposed area, layer stock and locally eligible tool indices. Node indices
  follow breadth-first geometric order, not the construction program. A
  child opening is excluded from its parent's exposed floor area; islands
  are excluded from both the cut and its floor. The worker checks the
  reconstructed layers against the imported part and the surrounding stock.
* `plan[].level` indexes `nodes`. A child requires its entire opening to
  fit inside the swept footprints of all its ancestors. The padded holder
  must fit over the full cutter-center region in each ancestor it enters.
  Finite line/arc separation checks include endpoints, intersections and
  interior extrema; a center plunge alone cannot establish clearance.
  Siblings are not ancestors, even if their depths differ.
* By default the screen evaluates every parent-before-child order with one cutter per
  node. It minimizes distinct tool indices, tool changes, then projected
  residual volume, with deterministic order and index tie breaks.
  `minimum_floor_fraction` applies to every exposed floor, and the optional
  `maximum_residual_mm3` to the whole tree. `summary.fraction` is the worst
  floor. Each disconnected center region needs a checked entry;
  `single_entry:true` requires one per node. The budget is 24 entry checks
  across trials. `suggested` only rechecks entry positions.
* This mode supports 2–4 nodes with perpendicular walls, planar floors and
  simple lines or circular arcs. Each trim set has at most 24 spans and
  three loops including children and islands. Extra stock features,
  intersections across branches, multiple mouths, overhangs, ambiguous
  offset geometry and exhausted budgets can return `unverified`. A failed
  search is not proof of impossibility. The model does not simulate actual
  toolpaths or fixtures.

#### Roughing and finishing a layer

Run `./data-gen cad-probe examples/roughing-pocket.json`. Adding
`"roughing_radius_mm":2` to the same tree lets the planner compare single
cuts with consecutive pairs: a cutter at or above 2 mm radius, then one
below it. It minimizes final residual first, then new volume cut below the
threshold (`summary.fine_cut_mm3`), distinct tools, changes and operations.
This shifts work away from small cutters; it is not a time or cost estimate.

The example roughs the seat with the 2 mm tool already in use for the slot.
It takes 994.27 mm³, then the 1 mm tool removes only 10.30 mm³ of new stock
instead of 1,004.57 mm³. The tree still has 29.19 mm³ left and one change.
The seat appears twice in `plan`, marked `pass:rough` and `pass:finish`.
`eligible_tools` lists tools that can finish a layer locally. Only completed
layers report `fraction`; roughing may leave stock over child openings.

The worker fragments each layer with the candidate footprints and checks
subset residuals independently. These full-depth rolling-disk sweeps must
nest: the fine pass removes the difference, not its entire footprint again.
Each pass requires its own checked entries and ancestor holder clearance.
`single_entry:true` excludes pairs. Descendants use the completed opening,
never the rough opening. There is no axial stepdown or wall allowance model.

`"$PYTHON" -B -m ops.cavity_sweep --seed 41873` checks all six approaches
with varying depth, analytical stock volumes, holder vetoes and entry rechecks.

#### Locating remaining stock

Add `"residual_map":true` to a cavity tree, with or without roughing.
`./data-gen cad-probe examples/residual-map.json` reports five remnants in
the opening, none in the slot, and four in the finished seat. Each seat
corner shrinks from 3.434 mm³ after roughing to 0.858 mm³ after finishing.
`summary.remnant_count` and `largest_remnant_mm3` consider only the last
pass of each layer. Regions are not merged across different depths.

* `plan[].remnants` covers just that layer immediately after the pass.
  Each item gives volume, world `centroid_mm` and axis-aligned `bounds_mm`
  (XYZ min then XYZ max). Neither a centroid nor a box is an entry witness.
* `source_spans` gives zero-based `[ring, edge]` pairs on the node's
  `contours_uv`. Each `[u,v,bulge]` starts a span to the next vertex, wrapping
  at the end. Ring zero is the opening; later rings are islands. UV uses the
  next two cyclic axes after the approach axis, with V negated for min sides.
* If the whole-tree residual cap alone blocks a clearance-checked assignment,
  `defect.layers` locates the lowest-residual such assignment without returning
  a plan or suggested access. Holder failures alone produce no map.
* The planner subtracts the swept outline, integrates signed triangle and
  circular segment moments and matches each region to a separate stock solid.
  Ambiguous topology, inconsistent evidence or more than 32 remnants in a
  mapped layer return `unverified`. This is projected stock, not a toolpath.

#### Corrective tooling by remnant size

With `residual_map:true`, set `maximum_remnant_mm3` to cap the volume of
**each connected remnant in a completed layer**. This is independent of
`maximum_residual_mm3` (total stock) and the exposed floor requirement.
Rough passes can temporarily exceed the cap. Without `roughing_radius_mm`
the planner still selects one cutter per layer. With both options, it first
minimizes volume cut below the roughing radius among passing assignments,
then distinct tools, changes, pass count and final residual. Without the
individual cap, the original ranking is unchanged.

Run `./data-gen cad-probe examples/corrective-tooling.json`. The 2 mm
rougher leaves 5.150 mm³ per opening corner and 3.434 mm³ per seat corner.
At a 3 mm³ cap the 1.5 mm cutter brings them to 2.897 and 1.931 mm³.
At 2 mm³ only the opening needs the 1 mm cutter. At 6 mm³ no finishing
is necessary. The slot is already clear.

For each paired finish under this cap, `corrections` links `rough_index`
in the preceding pass's `remnants` to `finish_indices` in the current one.
An empty list means complete removal. `new_mm3` counts the stock removed
from that rough remnant, `remaining_mm3` the sum of its surviving pieces.
Nested sweeps and unique interior witnesses establish ownership; ambiguous
evidence is unverified. If no clearance-checked assignment meets both caps,
the diagnostic minimizes excess per-region volume then total residual.
These are **whole-layer sweeps**, not individual corner toolpaths or a
dimensional tolerance guarantee. When the 1 mm³ cap rejects every tool in
this example, [automatic mouth rounding](session.md#branching-cavity-mouth-rounding)
can change the design within explicit corner windows. The selected 1.05 mm
radius adds 7.098 mm³ of material, leaves the seat and slot unchanged and
brings the largest projected remnant to 0.858 mm³.

### Redesign from a missed boundary

The [session redesign action](session.md#automatic-pocket-redesign) uses
the failing setting with the most center components, then lowest fraction,
then largest reported boundary gap. It maps that witness to the source
sketch plane. For a narrow opening it looks for facing parallel spans with
overlapping projections, preferring the channel closest to the witness.
It can move both flanks along perpendicular neighboring edges, or translate
a complete island away from the opposing wall. It does not try arbitrary
deformations or a sequence of multiple channel changes.

For corner relief the proposal is a **new cut**, not a machining instruction.
The tool rolls a slightly larger disk inside the polygon and writes the
swept boundary back as an editable line/arc sketch. A rectangular box uses
the corresponding closed-form tangent points. Trial radii exceed the cutter
radius by 0.05, 0.25 or 0.5 mm to avoid relying on collapsed offsets. These
are search choices, not verification tolerances or shop recommendations.
The imported result must still pass with the original tool.

For the two-chamber example and 2 mm cutter radius, the original floor
reaches 87.04% with two entry regions. Widening the 2 mm passage to 4.2 mm
joins them but reaches only 95.53%. Rolling the widened outline with a
2.05 mm radius yields 100% of the **revised** floor and one entry. The
nominal STEP comparison measures 35.86 mm³ added and 66 mm³ removed. A
4.6 mm alternative reaches the floor but violates the change windows.
`"$PYTHON" -B -m ops.redesign_sweep --seed 72247` exercises rounding,
passage widening, island shifting and scope rejection from all six sides.

## Explicit targets

To test particular access requirements add this field to a probe or put it
inside `private` alongside `regions` in an external task:

```json
{
  "billet_milling": {
    "max_directions": 1,
    "access": [
      {"id":"seat_floor", "tip_mm":[12,9,1], "from":["zmin","zmax"],
       "cutter_radius_mm":2, "stickout_mm":6,
       "holder_radius_mm":5, "holder_clearance_mm":0.25}
    ]
  }
}
```

* Every target must have a unique identifier, a flat tip center inside or
  on the exact envelope, and one or more distinct entry sides (`xmin`,
  `xmax`, `ymin`, `ymax`, `zmin`, `zmax`). A side names the **origin** of
  travel, not the direction vector. Up to 24 approaches total. Only the tip
  coordinates accept parameter references or formulas. Keep tooling fixed.
  For an unrestricted **interior** tip use `"from":"auto"` to try all six
  sides against the imported STEP and select a minimum joint cover from the
  clear approaches. Each auto target consumes six of the 24 routes. All six
  depths and padded sweeps must be resolvable; specify an explicit list for
  boundary tips or restricted access. This discovers sides, not tip positions.
* The cutter and shank have the same radius. Model a coaxial holder of at
  least that radius, with its nose one stickout behind the tip. Add the
  holder clearance radially and axially toward the tip. Dimensions are in
  mm; radii, positive clearance, remaining reach, approach depth and any
  nonempty holder segment must be at least 0.001 mm. Approach depth and
  padded holder radius are capped at 10000 mm.
* For each approach, the swept volume from outside the envelope to the tip
  is split into two disjoint axial intervals. From tip to padded nose use
  cutter radius. Beyond it use padded holder radius, which includes the
  shank. Clip to the envelope. If the nose remains outside, only the cutter
  is needed. The holder model conservatively extends to the entry plane.
* Each interval must have zero positive-volume intersection with retained
  material. Boundary contact is permitted, including at the flat tip. Reports
  localize the largest obstruction on failed segments. An analytical solid
  membership check can veto a false Boolean result, not establish clearance.
  Indeterminate checks cannot count as clear. Missing or inconsistent pass
  evidence blocks release. The evaluator repeats the screen at every setting.
* `max_directions` is optional (default 6, range 1–6, requires `access`).
  Enumerate the 63 nonempty subsets of sides, smallest first. `clear_sides`
  gives a minimum set of **verified** directions covering all targets, or
  null. `lower_bound` also allows unresolved approaches. If only unresolved
  approaches could meet the limit, the screen is unverified, not a pass or a
  proven obstruction. This is per setting; the selected sides may change.
  A direction count is not a fixture or machine setup count.

## Authoring and evidence

* Use `--from-goal --billet-milling` on `cad-session` or `cad-openai` to ask
  the planner for an explicit tooling requirement and require a nonempty set
  of hidden approach checks before the first build. For frozen tasks encode
  process intent in public prose and the actual checks in private JSON. Never
  substitute model-authored checks for independent benchmark requirements.
* `build`, `edit`, `inspect`, `restore`, `explore`, `repair` and `fit` can request the
  author's own `billet_milling` screen. Repair still requires region gauges.
  Lost access or a newly sealed void can veto a geometrically attractive edit.
  A sealed solid with requested access has no measured routes; repair it with
  `edit` or `build` first. `fit` ranks by regions before measuring shortlisted
  candidates, so it can miss a clearance-improving change.
* Private targets stay in session evidence, not portable STEP metadata.
  `cad-corpus add` re-evaluates the original contract. `cad-history --replay`
  alone does not recover or recheck private manufacturing requirements.

## Scope and validation

This tests specified straight approaches **only**. It does not discover every
surface requiring access, verify that a target is functional, check gouging
between targets, determine stock removal order, or model flutes, fixture
collisions, machine travel or material behavior. A failed approach doesn't
exclude machining with another tool or strategy. Construction and Boolean
inspection still share OpenCASCADE. `manufacturing_qualified` stays false.

Run `"$PYTHON" -B -m ops.milling_sweep --seed 59143` for 120 randomized
STEP checks over six entry sides. The oracle uses independent closed-form
volumes for clear, padded-holder, oversized-cutter and wrong-side cases.
These are geometry controls, not production success rates.

Research context: Mirzendehdel et al. (arXiv:2002.07627) model machining
accessibility and collisions with parts and fixtures. Harabin and Behandish
(arXiv:2205.11805) consider tool geometry and orientations in hybrid process
planning. This screen uses explicit witnesses and simple analytic envelopes,
not their full methods. For related research on intent-preserving edits, see
Intent2CAD (arXiv:2611.03449). No datasets or model scores are imported.