# V14: feature transfer and representativeness

**Purpose:** test spatial edits and local mesh fidelity, not estimate the distribution of industrial parts. This is a designed challenge set. No model was trained or evaluated on unseen production work. There are no physical response labels, external CAD, customer files or paid calls. Keep V13's structural and V14's geometry-only tasks separate.

## Sampling frame

V13's 72 child graphs contained 1,620 planar and 48 cylindrical faces. None of the 90 nonidentity edits preserved volume. The [V14 plan](../data/v14/plan.json) crosses four moving feature types with addition and removal, one authored construction per cell. The grid was fixed before the placement campaign, after CAD preflight and nominal geometry checks. It is not blind. Each family has three positions × three underside relief angles, a suppression control and two misplaced-feature challenges. The eight lineages share a design grammar. Equal cell counts do not imply real-world frequency or independent sampling.

| Moving feature | Removal | Addition | Uniform error range, accepted CAD panels |
| --- | --- | --- | --- |
| Regular polygon extrusion | Pentagonal pocket in hex stock | Hexagonal drive lug | Below 1e-9% |
| Spherical cap | Slide detent | Carriage bumper | 6.61–17.26% |
| Half torus | Circular race | Raised bead | 10.43–33.30% |
| Frustum | Tapered recess | Locating stud | 3.09–5.33% |

The construction language adds `prism` (3–16 regular sides, +Z extrusion, angle to first vertex), `sphere` and `torus` (ring torus about Z). Analytical membership, interface probes, rigid placements, offline author instructions and schema were extended together. These are construction tools, **not** general reverse-containment gauges. Use only supported fixtures for mesh acceptance. A primitive's existence does not mean every Boolean combination is supported. Exploratory spherical cuts through a pole produced ambiguous edge incidence and one seam-crossing union failed STEP reimport. The spherical families here use lateral caps away from the poles. Unsupported cases should not be converted to valid training examples.

## How to use the data

Read [inputs](../data/v14/inputs.jsonl), [outcomes](../data/v14/outcomes.jsonl) and [lineage](../data/v14/lineage.jsonl) in lockstep. Only inputs may be predictors. Use the zero-based `holdout_indices` in the [manifest](../data/v14/manifest.json) to hold out both families of the same **moving** feature together. These are not primitive-disjoint splits: e.g. polygonal stock occurs in another group. Keep the matched and refined examples with the same root and never use them as an independent validation sample. Do not expose row order, hashes, family names or acquisition metadata as features.

* 96 distinct STEP payloads, graphs and CAD mass-property signatures: 80 passes, 16 expected functional failures. These are variants, not 96 generators. Checks on all 768 placements compare analytical volume, centroid and centroidal XY inertia to measurements transformed back into the design frame. The off-diagonal term detects the tested angle substitutions that preserve both volume and centroid. The formulas assume these disjoint features, not arbitrary CSG. Equal moments alone cannot prove geometric equivalence.
* There are 160 directed edges (40 identities, 64 translations, 48 rotations, eight suppressions). Of the 112 equal-volume nonidentity edits, 96 pass CAD and 16 are deliberate faults. Each edge is observed at 3 and 2 mm, giving 320 rows over **192 distinct geometry/size panels**. The 80 fixed-task groups all offer multiple CAD passes. The two paths to a joint setting reuse the same state. Preserve that dependence in evaluation.
* The [archives](../data/v14/archives) contain the reverified baseline STEP and MSH, raw checks and run summaries. [Panels](../data/v14/panels.jsonl) include the four ordered conditions: baseline, X translation, 90° Z rotation and changed seed. [States](../data/v14/states.jsonl) and [graphs](../data/v14/graphs.json) join by child ID; also use requested size for states. Placement hashes refer to separately generated files. The archive join checks STEP content except the exporter timestamp and exact MSH bytes. Other placement files can be regenerated. Directory digests protect against accidental changes, not a malicious publisher.

## What a pass means

`screen_target` is the original functional and global mesh decision. Every CAD-approved panel cleared it, so it offers **no mesh-failure contrast** within CAD passes. `feature_target` additionally requires each measured feature's relative signed-volume error to be at most 1% on all four trials; it is null when ineligible or unresolved. It is a diagnostic of the two manipulated features only, not whole-part, pointwise, stress or manufacturing accuracy. The quoted ranges are the worst error per panel across features and conditions, not mean errors.

For the mobile feature and optional relief, select oriented skin triangles on the expected tool surface, reject unexpected open contours, then integrate signed tetrahedral volumes about the attachment plane. The planar closure has zero contribution. The observed patch must have one rim (two for the torus) and the correct sign. This uses the audited, non-overlapping skin and the specific attachment geometry. It is not a general feature recognizer. There are 1,472 feature measurements including controls and faults. Of the 160 screened uniform panels, 40 cleared the local volume check, all polygonal. **Feature type alone separates this binary target.** Use the actual errors and paired mesh interventions rather than treating this as evidence of learned generalization.

## Two post-hoc controls

**Matched CAD:** in the main grid `|dx| ≤ 4 mm` predicts CAD acceptance on 128/128 translation rows. The [additional CAD experiment](../data/v14/matched) mirrors a new required material or clearance box and rechecks the same parent and ±4 mm edits. All pre-existing requirements remain. Each of 16 parent/edit pairs now has two outcomes on identical geometry, one pass and one failure. The 32 examples are supported by 192 CAD executions including parent controls; the changed seed has no effect in CAD-only mode. Geometry without constraints cannot exceed 50% deterministic accuracy on these pairs. Direction relative to the extra box is still a shortcut; this is a narrow test of requirement use. Do not infer mesh labels from it.

**Mesh-only intervention:** [refinement](../data/v14/refinement) remeshes all eight nominal geometries at a 3 mm background size in all four conditions. Exact original STEP hashes are required. Minimum sizes are 0.30 mm for toroidal features, 0.50 for spherical, 0.55 for tapered and 0.65 for polygonal. A local sizing field and disabling size extension from boundaries change together. All eight nominal panels cleared the functional and local volume screens. Worst error was 0.507%; the median baseline element-count multiplier was 3.81. These 32 meshes do not upgrade any original panel or establish convergence. The result includes no other angle or position settings.

## Reproduce

From the checkout root using the pinned Linux environment:

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -B -m forge.transfer data/v14
python -B -m unittest test_transfer
work=$(mktemp -d)
python -B -m forge.coverage_parts "$work/run" --workers 8
python -B -m forge.transfer "$work/data" --from-run "$work/run" --workers 8
python -B -m forge.matched "$work/run" "$work/data" "$work/matched" --workers 6
python -B -m forge.feature_refine "$work/run" "$work/data" "$work/refine" --workers 6
```

The first command rebuilds the core ledgers and checks package digests, not a fresh kernel replay. The tests also check both supplemental studies and remesh a rotated race. The full sequence generates fresh artifacts and replays the measurement archives. Do not mix harvest directories. Timing, ZIP timestamps and STEP headers change. For historical V13 source-pinned regeneration use revision `006d781` or a fresh harvest under the current code.

## Remaining gaps

Most faces are still planar (1,736/1,856). The eight tasks share shifts, angles and coordinate conventions. There are no interacting curved cuts, general sketches, tolerance stacks, swept surfaces, sheet bends, assemblies, contact or non-structural response data here. No target usage proportions have been provided. Define the expected task distribution before estimating representativeness or sampling by prevalence. Keep a separate stress set for rare but consequential failures, and withhold entire original generator lineages before selecting the next model or thresholds.