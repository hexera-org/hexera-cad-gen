# Forge V13 — fixed-task CAD, mesh and structural data

This is an offline development dataset, not an estimate of industrial success rates. Original AI-authored constructions only. No external design corpus, provider calls, production code, solver-generated text or paid authorization. A CAD pass means the part cleared the specified checks, not that it is safe to manufacture.

## What was generated

The [plan](../data/v13/plan.json) records the recipes, briefs, requirements, action graph, load cases, mesh sizes, placement conditions, timeouts and code digests before launching the measurement grid. The six new recipes share a rectangular end-interface convention. They are not six independent sources. All have two discretionary dimensions. There is no action-specific change to the protected volume gauges, load or support within a decision.

| Family | Discretionary dimensions | Functional requirements include |
| --- | --- | --- |
| Sill | Cable bore radius, tray floor | 4 mm clear passage, collar, recess, floor and twin ribs |
| Yoke | Access height, bearing radius | 4.8 mm transverse gauge, annular support and access |
| Indexer | Two port radii | Two offset gauges, support rings, diagonal keyway |
| Ladder | Two cut lengths | Two windows, cross tie and raised edge rails |
| Comb | Two inner blade heights | Root stock, continuous floor and central air gap |
| Capsule | Two service notch extents | Enclosed rotated cavity, roof, base and side skins |

Each family has a 3 × 3 complete grid, one intermediate positive control and two intended faults. The registry defines the mechanical gauges and topology separately from construction. This batch uses fixed gauges, **not** a mandate that every radius equal one nominal dimension. The choices are different valid design options, not permission to change dimensions to fix an immutable part. CAD-only preflight checked all 60 positives and rejected 12 faults on the intended gauge. All 72 STEP bodies had distinct mass-property signatures and their volumes agreed with disjoint-feature formulas to relative tolerance 1e-8. These are checks of this closed population, not arbitrary generated programs. The registry and the programs were authored within the same project.

## Reading the package

Consume [inputs](../data/v13/inputs.jsonl), [outcomes](../data/v13/outcomes.jsonl) and [lineage](../data/v13/lineage.jsonl) in lockstep with strict length checks. Only the inputs are visible at decision time. They contain the current program and measured parent face graph, zero or one feature replacement, constraints, mesher and structural setup. Units: mm, N, MPa, N mm and seconds. IDs, intended faults, successor graph, runtimes and future observations must not become model features. Do not use row position as a predictor.

Each root offers no-op, four single-axis changes, an intermediate control and two faults. Each of the four one-axis successors offers no-op plus two changes of the other axis. Both paths to a joint setting reuse the same measured state; this is an exhaustive graph of deterministic recipe interventions, not independent sequential tool histories. No solver history, process memory or plasticity is modeled. There are 120 directed edges including 30 identities. Each was evaluated at 4, 3 and 2 mm. The 360 rows refer to **216 unique geometry/size observations**, not 360 independent experiments. The 24 edited states that become decision parents are part of the same six lineages.

The [manifest](../data/v13/manifest.json) includes SHA-256 checksums and zero-based family holdouts. Never split siblings, alternative paths, resolutions or the yoke follow-up between train and test. These are development splits only. Weight repeated states appropriately. The 90 groups all have multiple CAD-passing nonidentity choices. Thirty contain both review and replicated screens among CAD passes, or 21 after excluding identities. All reviews come from the three bored families; half the families offer no mesh review contrast. This is still a strong shortcut risk.

The [state table](../data/v13/states.jsonl) stores one record per `(child, size_mm)`, including checks, replication trials, quality, solver job and both implementations. [Graphs](../data/v13/graphs.json) are keyed by child. The three [archives](../data/v13/archives) contain baseline STEP, MSH, raw rows, summary and plan. A state panel's `parent` is the campaign root; the immediate parent for an edit is in lineage. Archive STEP headers have independent timestamps. The exporter compares payloads after removing only the exporter timestamp and compares MSH bytes without normalization. Nonbaseline placement files are regenerated locally, not bundled. Checksums are integrity checks, not signatures.

## Which measurements can be used?

* **CAD:** all seeded failures remain observations. Invalid CAD was meshed in research mode, but no structural results are supplied for it.
* **Mesh:** `screen_target` means replicated eligibility under a four-condition test, not convergence. Keep `cad`, `outcome`, `local`, `global`, `containment` and `replication` separate. A review is not a meshing failure. Null means unscored. The 864 trials give 142 replicated screens, 38 local reviews despite global passes, and 36 CAD rejects. Forty-eight geometries screened at least once, 47 at all sizes.
* **Discrete elasticity:** on each of the 142 screened baseline meshes, two independent assembly/solve paths evaluated P1 and P2 displacements on the same linear tetrahedra. Each problem clamps x=0 with uniform traction at the opposite end, E=70,000 MPa and Poisson ratio 0.33. Force vectors are resultants in N. The second implementation rotates and translates the geometry and transforms the load and support. Equilibrium, moment, energy, integrated volume, interface area, solver residuals and enrichment are checked. Maximum relative difference across the four compared quantities was 8.61e-12. These are solver-specific observations. P1 vs P2 compliance differed by up to 59.7% relative to P2. Use `discrete_compliance_nmm` only to study the specified discretization.
* **Edit effects:** the [effect ledger](../data/v13/effects.jsonl) compares each nonidentity child against its actual parent at the same resolution. `paired_p2_relative_change` is null unless both orders clear the existing three-size sensitivity screen, changes agree with nested material addition/removal, and relative edit-volume and bore errors stay within 1%. These development criteria are not a proof of convergence. Of 90 nonidentity edits, 38 lack a complete pair across sizes and 52 remain ambiguous. **No uniform-mesh result clears this stricter target.** Preserve the nulls.

The radial check was added after observing discretization loss. It compares each through-bore tool radius to the minimum projected mesh radius over the passage, not merely the required clearance. On all 52 screened bored panels the worst baseline bore error exceeded the 1% diagnostic limit (3.91–12.79%). Flat-sided families have no bore measurement; absence is not evidence of zero general surface error.

## Frozen follow-up: change the mesh, not the yoke

The four uniform-mesh edits passing the sensitivity screen at both orders were yoke access changes. They still failed the bore accuracy requirement. This motivated a **post-hoc** study of all ten CAD-passing yokes, not a new blind sample or a replacement for the original data. Keep the complete grid, including the control. Reuse each of the 120 exact STEP files. Limit mesh size near the bearing to 0.18 times the designed radius, growing by 0.7 mm per mm away from the bore up to the requested size. Disable extension of mesh sizes from the boundary. This tests a combined sizing policy; it does not isolate the effect of either setting. Local size is fixed for a given radius across background sizes, so this is not a full local convergence study.

* Of 30 yoke panels, 19 previously screened and 11 needed review. After refinement all 30 replicated a mesh screen, with worst relative radius error across all arms 0.614%. Baseline element count grew by a median factor of 3.68. The 30 refined baseline meshes also passed both solver comparisons. See [measurements and all 13 edit effects](../data/v13/refinement/refined.json) and [solver input meshes](../data/v13/refinement/baseline.zip).
* The [target triples](../data/v13/refinement/targets.json) are `[input, outcome, lineage]` for six provisionally stable changes at three sizes. Every one changes access height. At 3.8 mm bearing radius, increasing the opening from 8 to 12 mm raised simulated P2 compliance by 48.2–48.8%; reducing it to 5 mm lowered it by 16.5–17.0%. The seven radius interventions were ambiguous and remain in the measurement report, not the screened subset. This subset is highly selected and is unsuitable for estimating general success rates. Do not mix the sizing policies or treat the 18 records as independent labels.

These screens concern discrete compliance, not stress, fatigue, material uncertainty or physical validity. They do not justify a broad training release. Stronger evidence needs new generators, structural changes beyond nested material edits, independently refined bore geometry, and externally validated reference problems.

## Verify or regenerate

From the repository root with the pinned environment active, use fresh directories. The first command checks the packaged ledgers and file digests. The second additionally reruns the three archived baseline campaigns in isolation and extracts the STEP graphs. The tests check the refined package and perform a live structural smoke test. To recompute all physics and all placements run the full generation sequence below.

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -B -m forge.branch_data data/v13
python -B -m forge.branch_data data/v13 --replay-archives
python -B -m unittest test_branches

work=$(mktemp -d)
python -B -m forge.harvest "$work/run" --workers 8
python -B -m forge.branch_data "$work/data" --from-harvest "$work/run" --workers 5
python -B -m forge.yoke_refine "$work/run" "$work/data" "$work/refined" --workers 6
python -B -m forge.yoke_refine --bundle "$work/data" "$work/refined" "$work/data/refinement"
```

Keep each new harvest with its own export: the refinement checks the exact original STEP file hashes including timestamps. Archive timestamps and stage durations vary between campaigns. Compare normalized STEP content, mesh bytes, trial decisions and physical measurements rather than new ZIP timestamps. The checked-in uniform measurements and all four transition ledgers were reproduced from the same harvest; regeneration from scratch is a separate experiment. Failure to match the frozen grid or verify a baseline stops publication. Preserve the run directory for inspection.