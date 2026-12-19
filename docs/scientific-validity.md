# Forge V4: measure first, distinguish the labels

The same three original synthetic families were measured at three sizes. They are **three parents**, not 219 independent designs. The earlier structural pilot is a separate six-parent experiment. No customer models, external CAD or inherited observations were used.

## Results and replay

| Requested size | CAD pass / reject | Generated meshes among rejects | Global passes among approved | Local reviews among approved |
|---|---:|---:|---:|---:|
| [15 mm](../data/forge-v4-coarse.zip) | 54 / 19 | 18 | 18 | 54 |
| [6 mm](../data/forge-v4-medium.zip) | 54 / 19 | 19 | 36 | 54 |
| [3 mm](../data/forge-v4-fine.zip) | 54 / 19 | 19 | 54 | 54 |

218 MSH files were produced. The detached clevis failed connectivity at all three sizes. The blind manifold outlet failed generation at 15 mm. The other 215 observations completed mesh auditing, which is not the same as passing the local screen. Rejected CAD remains rejected. The gated 3 mm comparison skipped 19 rejects and reproduced the same mesh measurements on the other 54.

From the repository root in the existing Python environment:

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m unittest -v
python -m forge.diagnostics data/forge-v4-coarse.zip data/forge-v4-medium.zip data/forge-v4-fine.zip
python -m forge.bore_study artifacts/bore
python -m forge.refinement artifacts/structural
python -m forge.stress artifacts/new-stress --seed 174544 --workers 5 --clean 5 --limit 8
```

To regenerate the campaigns, run the following for each size (3, 6, 15). Choose a new directory each time. The runner returns 1 if a family does not qualify; inspect its summary before archiving. This outcome is expected for these fixtures. Do not turn errors into successful deliveries.

```sh
python -m forge.run artifacts/research-3 briefs/*.json --mesh-mm 3 --workers 4 --research
python -m forge.archive artifacts/research-3 artifacts/research-3.zip
```

The diagnostics command accepts run directories or archived evidence. It validates matching plans, settings, row membership and measured fields. ZIP replay also checks inventory and hashes. Hashes detect damage, not coordinated forgery. Do not open untrusted archives without external resource limits.

## How to read a row

- `status` is the CAD verdict. `experiment` describes the mesher and selection policy. By default the worker skips failed CAD. With `--research` it also tries rejected parts that have positive mass, nonempty topology, closed incidence, STEP round-trip consistency and acceptable measured envelope cost. This permits multiple bodies for diagnostics; the current single-body mesh auditor still rejects disconnected tetrahedra. Resource estimates are not a RAM limit.
- `mesh_outcome` distinguishes `not_requested`, `policy_skip`, `budget_skip`, `structural_skip`, `unverified_cad`, `worker_error`, `interrupted`, `generation_error`, `export_error`, `audit_error` and `measured`. A pre-mesh checkpoint preserves the CAD observation after a worker interruption. Native errors are observations, not proof that no mesher can ever work. A missing result is **not zero cost or a negative training example**.
- `mesh.audit.status` is global fidelity. `mesh.audit.local` records per-fixture evidence on reloaded linear tetrahedra and boundary triangles. The local result is `review` or `no_witness`, not a certificate. `eligibility` remains separate: `cad_rejected`, `unverified`, `cad_only`, `review` or `screened`. The region band of 1e-7 mm is numerical contact handling, not a simulation error budget. A review means investigate application-specific requirements, not that all simulation results are wrong.
- `seconds.mesh` and `seconds.mesh_audit` are separate. Do not compare these directly with V3 combined timings or treat parallel local runs as cloud cost measurements. `forge.equivalence` still measures **global** comparability, not permission to use either mesh.

## Local clearance and its limits

For simple axis-aligned cylindrical voids without exclusions, clip every tetrahedron to the axial interval of the fixture inside the design envelope. Project each convex clipped polyhedron perpendicular to the axis. If the center is inside a projected triangle the minimum radius is zero; otherwise search the projected segments between vertices. Compare the minimum with the required radius. A tangent-only contact at an end cap is not axial overlap. This is a floating-point calculation, not an exact-predicate proof. A design exceeding the stated transverse envelope already fails CAD validation. `axial_cells` is the number of overlapping cells; no radius is reported if none intersect the axial span.

For other void fixtures, test the centroid, six inward-shifted edge midpoints and four inward-shifted corners of each tet. For material fixtures, test seven points per surface triangle against the required material volume. An interior surface there indicates missing material on its outside. Composite fixtures subtract exclusions. `depth_mm` is an observed interior margin, **not** the same as radial intrusion, a Hausdorff bound or an exact volume. Finite sampling can miss small features, a wholly missing material island, or defects between samples. Keep the per-region coordinate and element index. No general self-intersection test or independent CAD kernel has been added.

### Matched sizing intervention

On the same nominal clevis STEP, the background size stayed at 3 mm. The requested size near the pin was reduced and grew by 0.6 mm per mm of radial distance outside the 4 mm cylinder, capped at 3 mm. The pin fixture stayed at **3.98 mm**. [Raw results](../data/bore-v4.json).

| Local target mm | Tetrahedra | Minimum radius mm | Local result |
|---:|---:|---:|---|
| 3.00 | 2,764 | 3.70143 | review |
| 1.00 | 6,073 | 3.96115 | review |
| 0.65 | 10,235 | 3.97756 | review |
| 0.42 | 19,427 | 3.99104 | no witness |
| 0.32 | 30,309 | 3.99562 | no witness |

The 0.65 mm case escaped the initial sparse screen. Full bore projection caught the 0.00244 mm deficit. The first tested setting with no witness is not an optimum. These are five trials on one parent, not a transferable meshing rule.

## Selection, shortcuts and uncertainty

The [diagnostic report](../data/diagnostics-v4.json) measures in-sample category lookup scores, majority scores, singleton bins and a separate leave-family-out size-only baseline. `family + size` reproduces 162/162 approved global labels, but the size-only baseline trained on other families gets only 90/162. All approved local labels are `review`. Kind or target presence alone reconstructs the CAD verdict. These are warnings, not learning results. Never use grader fields, IDs, source, targets or post-action measurements as model inputs. Group all siblings and equivalent programs together. Collect diverse actions and contrasting labels on independent new designs before training. The [stress replay](../data/stress-v4.json) is geometry only.

The [structural report](../data/refinement-v4.json) uses [54 separately executed pilot solves](../data/physics-v4.jsonl) at 3, 2 and 1.5 mm. It pairs each edit with its own control under the same load. A `stable_screen` needs a consistent sign and a finest-level relative compliance change exceeding both the full observed range of relative effects and the sum of the last two level changes in control and edit compliance divided by finest control compliance. This is a conservative heuristic, not a confidence interval, convergence order, continuum solution or safety label. Missing solves are `not_measured`. Eight of 12 comparisons were ambiguous; two changed sign. No loads were invented for the new Forge designs.