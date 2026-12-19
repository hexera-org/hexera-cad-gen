# V9: distinguish CAD changes from discretization effects

Offline development study, **not** independent validation, a new training cohort or a live API integration. The eight CAD families and six structural families are different experiments. No external geometry, inherited labels, customer data or production code. All prior studies including the V7 negative results remain frozen.

## Rigid placement and seed challenge

Each of 84 source cases at 3, 6 and 15 mm was independently reconstructed in four isolated workers: baseline, +100 mm in X, +90° around Z, and seed 73 instead of 1. The same movement applies to the construction, envelope, openings, exclusions and resolved parameter gauges. The inverse map is applied to centroid and inertia for comparison. Track the original parent, child and contract; replicas are not extra independent cases. Rotation of an axis-aligned circular part can give exactly the same body. Neither seed changes nor placements are independent random samples.

All 252 baseline rows matched the V8 run by case, child, contract, mesh hash (including absent meshes) and eligibility. CAD verdicts never changed. See the [plan](../data/v9/placements/plan.json), [panels](../data/v9/placements/panels.jsonl), [summary](../data/v9/placements/report.json) and [mesh-only check](../data/v9/placements/recovery.json).

| Change vs baseline | Element counts changed / both measured | Mesh stage changed | Eligibility changed |
| --- | ---: | ---: | ---: |
| Translate | 186/230 | 0 | 5 |
| Rotate | 175/226 | 5 | 6 |
| Reseed | 122/230 | 0 | 5 |

These changes overlap. Comparing raw mesh bytes across placements is not a test of topological equivalence. Of 1,008 attempts, 917 completed audit, 75 failed mesh generation, and 16 failed audit. Of 252 panels, 50 were screened under every condition, 116 consistently needed review, 63 rejected CAD, seven had conflicting measured eligibility and 16 were unverified. The coarser baseline passes lost to this test were axle probe 6, bleed probe 4 and carrier probes 2 and 7. For all four the 3 mm setting screened across all conditions, with matching STEP bytes except for the timestamp within each placement. This post-hoc comparison reuses the fine arm; it is not a new success at the original setting or a general repair policy.

Schema 6 transition exports retain raw outcomes. A **separate** replication field is joined only for the pinned V9 panel digest, matching lineage, setup and baseline observation (not the variable STEP timestamp). The ranking target rejects missing, sensitive and unverified panels instead of silently converting them to negatives. No new ranking score is reported: dropping difficult cases would change the benchmark population. Historical ledgers still use their historical targets. Local recovery checks input records and artifact hashes; the panel summaries do not replace full archive replay or independently certify the mesher.

## Structural experiment

For each original structural family, hold load, clamp, material, outer geometry and the remaining tetrahedra fixed. Partition the solid into stock and the cylindrical relief using OCC fragment ancestry. Compare empty versus filled using one conforming mesh per pair. Check fragment volumes, common end triangles, connectivity, boundary topology, overlap, equilibrium, energy and moment balance. This only works for these unloaded, interior reliefs with unchanged end interfaces; it says nothing about shifting a hole or changing loads.

Two displacement spaces use the same straight tetrahedra. P1 is the existing linear implementation. P2 adds shared edge nodes and integrates quadratic shape-function gradient products at four points with a tensor formulation. For constant surface traction the quadratic corner shape functions integrate to zero and edge functions to one third of the triangle area. The clamp includes edge nodes. Tests compare the entire embedded linear stiffness matrix, exact polynomial energy, a pure-bending field under independent linear traction integration, and uniaxial tension. For a conforming force-controlled pair, adding unloaded material cannot increase compliance; enriching the trial space on fixed geometry cannot reduce it. Measured violations beyond the roundoff guard invalidate the pair. These checks are not a comparison with an independent solver.

The global screen passed **every** uniform pair, yet the edited volume was 5.81–18.22% too small. After this discovery we added an exploratory 1% feature-relative screen on both volume and radius, **not** an engineering standard or prespecified blind threshold. Compare the integrated difference to πr²d. The minimum radial distance of the stock to the axis and maximum radius of the plug bound the radial discrepancy for these particular through features. Neither this metric nor P2 displacements create curved geometry.

The focused sizing intervention targets 0.18r at the relief, growing by 0.7 mm per mm of radial distance to the circular wall, capped at the background size, with boundary extension off. The local target is held fixed as the background changes, so this is not uniform convergence to the continuum. All 18 focused pairs had feature volume error below 0.41% and radial error below 0.67%, versus 8.15–37.65% radial error on the uniform meshes. Median filled element count ratio was 3.83×; no wall-time saving is claimed.

Across [uniform](../data/v9/uniform) and [focused](../data/v9/local) studies: six families × three background sizes (3, 2.5, 2 mm) × two actions × two degrees × two sizing policies = 144 solves. The screen requires global and feature checks at every level, the existing drift/range screen at both degrees, and a finest P2 change larger than the largest inter-degree difference in relative effects. This is a heuristic **direction** screen, not a quantitative error guarantee. None of the uniform comparisons passed the combined gate.

| Family | Focused P1 change at 2 mm | Focused P2 change at 2 mm | Three-level screen |
| --- | ---: | ---: | --- |
| Strap | −8.19% | −9.52% | Stable |
| Window | −5.82% | −6.95% | Stable |
| Pocket | −4.21% | −4.78% | Stable |
| Rib | −0.73% | −0.63% | Ambiguous |
| Rail | −0.26% | −0.20% | Ambiguous |
| Notch | −3.99% | −4.24% | Ambiguous |

For the rail at 2 mm, independent V7 P1 remeshing suggested **+0.915%**. Uniform shared P1 gives **−0.230%** with 4,114 common cells plus 54 plug cells. The focused P2 effect is only −0.203%, while the last-pair drift is 2.47%. Despite excellent equilibrium, focused P2 absolute compliance for the unfilled rail is 52.2% higher than P1. Do not treat a small ratio change as a converged response. Still needed: independent solver or physical validation, local and global refinement together, curved interfaces, transformed load checks and blind designs.

## Reproduction

From the repository root, with the pinned environment and Linux isolation prerequisites. Use a fresh directory. Focused P2 is memory intensive. Plans record source fingerprints at execution; timestamps and later code additions change hashes. All investigator-facing evidence stays separate from training inputs.

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d)
python -B -m forge.replication "$work/placement" --workers 6
python -B -m forge.recovery "$work/placement"
python -B -m forge.shared "$work/uniform" --workers 2
python -B -m forge.shared "$work/local" --workers 2 --focused
python -B -m unittest test_replication test_quadratic test_shared test_responses
```

The offline Responses simulator now checks for charges insufficient to cover visible output and rejects invalid ledger states. Its token accounting applies **only** to the fixture tokenizer. No provider access, shared remote authority or protection against coordinated rollback is implied.

Method references (not data sources): Gmsh reference manual, `occ.fragment`, `mesh.setSizeCallback`, meshing options; NASA-STD-7009B, verification and validation; the FEniCS tutorial on manufactured solutions and error convergence. None validates these Forge results by itself.