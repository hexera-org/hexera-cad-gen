# Batch 1 — the cheapest edit was too easy to guess

**Decision: stop scaling this particular batch.** It exercises the data pipeline, not a capability to predict difficult meshing failures. The count-only learner did not add value over a constant choice. No production traces or preexisting CAD were used.

## Observations

Six original constructions × three alternative actions × two target sizes = 36 meshes and 36 linear-elastic solves, all successful. This is 18 CAD variants of six parents, not 36 independent designs. Both resolutions of every sibling stayed in the same held-out family. The two size settings are 2 and 3 mm with first-order tetrahedra. A second local run without STEP/MSH export reproduced all 36 counts and compliance values on the same host. Timings vary and include export on the archived run.

| Count-only strategy | Mean excess elements relative to best sibling |
| --- | ---: |
| Keep original | 11.93% |
| Shift relief inward | 12.44% |
| Uniform random, expected | 8.12% |
| Suppress relief | 0% |
| Best constant from training folds | 0% |
| Ridge prediction of log element count | 0% |
| Hindsight minimum | 0% |

The predictor standardizes dimensionless design ratios using training folds alone and includes the proposed action. Its zero regret reflects the lack of variation in the winning action. It does **not** mean that the element counts were predicted exactly. The observed meshes range from 847 to 4,617 tetrahedra. The minimum observed minSICN was 0.0204. Successful generation is not a high quality guarantee.

### Why observations are not exact physical labels

The clamped end stays fixed and a uniform traction on the opposite end gives the authored resultant. Compliance is force dotted with displacement. Compare each modified part with its own control, not a different resolution. Positive means more compliant. Values below are **numerical observations**, not converged reference solutions.

| Family | Suppression: compliance change at 3 mm | At 2 mm |
| --- | ---: | ---: |
| strap | −5.85% | −5.81% |
| rib | −13.76% | −1.07% |
| window | −3.80% | −4.51% |
| pocket | −3.12% | −2.95% |
| rail | −3.04% | +0.92% |
| notch | −9.21% | −4.22% |

On the rail, filling a hole **adds material** under the same prescribed forces. Increased compliance is suspect: the two discretizations are not nested, and low-order tets are coarse relative to these ligaments. The sign reversal is a reason to flag the pair, not evidence that filling a hole is mechanically harmful. Even the maximum free-DOF residual below 6e−12 and mesh-vs-CAD volume discrepancy below 0.44% do not demonstrate convergence. Do not train a safety classifier on these signs.

## Next AI-authored batch specification

1. First refine the rail and rib in paired steps and compare against quadratic or independent reference solutions. Retain disagreements as uncertainty labels. Test the feasibility of a numerical error budget before imposing one.
2. Author new construction programs with nonoptional interfaces: e.g. mating lug pairs with a mandatory pin bore, a thin web with a protected cable passage, and a flanged plate with paired seats. Vary clearances relative to size. Include actions that preserve function, such as local size adjustments and face splitting. Removing a mandatory interface is inadmissible, not a cheap winner.
3. Add a separate deliberately damaged cohort: retain a clean reference program, produce controlled near-contacts, miniature edges and open boundaries, and execute alternate fixes from the exact same damaged parent. Keep the control and the generator lineage intact. Count filtered actions, infrastructure errors and actual geometric failures separately.
4. Freeze thresholds before a fresh evaluation. If a constant policy still dominates, expand the decision space rather than model capacity. Any runtime claim needs a paired execution test, not just replay of complete data.