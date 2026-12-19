# Research plan: deciding which experiment to buy

## Hypothesis and first falsification

At fixed mesher settings, a model of a **proposed change** can prioritize edits on unseen design families better than always keeping the CAD or applying one fixed edit. The goal is fewer real tool calls to reach an independently verified result, not merely low average prediction error.

Start with an edge-adjacent through-hole on a loaded solid. Its thin ligament competes with the target element size. Keep the design, translate the hole inward, or suppress it. No intervention is privileged: removing a feature can change stiffness, and moving a hole can introduce a new difficulty. Compare at two resolutions. These are synthetic simplification and clearance interventions, **not** repairs of invalid topology. A family is one independently authored construction program, not every parameter draw.

Pilot endpoint: predict the number of tetrahedra and compare the actual count selected by a pre-mesh ranking against keeping the original, fixed edits, uniform selection in expectation, a training-only best fixed action, and a hindsight oracle. Report regret `(selected - minimum) / minimum` averaged within each family, then across families. Use leave-one-family-out development folds. Also report mesh quality and paired compliance changes; minimizing cell count alone is **not** an acceptance criterion. Quarantine incomplete groups from count regret but report their coverage and reasons. Never claim runtime savings from an offline ranking.

**Stop rule:** if the learned ranker does not beat cheap fixed policies, do not deploy or scale it on the strength of the pilot. Diagnose action diversity, label noise and feature coverage. If every mesh succeeds, this run cannot evaluate failure prediction. An informative negative result is preferable to a fabricated failure or an easier test split.

## AI-only generation loop

1. **Designer:** start with a blank brief. Invent a functional object, required interfaces, units, adjustable dimensions, intended load, protected regions, a removable or adjustable feature, and an executable construction. Preserve the brief, author identity as available, recipe revision and random seed if sampled. Do not retrieve reference geometry. A parameter sweep over one AI recipe is one lineage, not a thousand independent AI designs.
2. **Critic:** check the solid count, watertightness, positive material, feature placement and boundary-condition applicability. Reject ambiguities explicitly. A CAD render alone is not proof. For future autonomous generation, use bounded declarative operations in isolated workers, not arbitrary model-generated shell commands.
3. **Intervention planner:** fork the exact same parent. Include a no-op, conservative and aggressive changes, and plausible mistakes. Change one factor at a time before testing interactions. Sample both sides of gap/size, curvature/size and thickness/size boundaries. Include intentionally broken CAD with known construction history in a later repair cohort. Never label it broken without a measured check.
4. **Meshing and simulation:** record every attempt, preserve solver inputs, and repeat selected cases at tighter resolution. For physically meaningful comparisons keep forces, supports, units, materials and functional interfaces identical. Numerical labels come only from actual tools. Never turn generated text into a simulated result.
5. **Auditor:** preserve refusals and disagreements. Verify mesh connectivity, boundary areas, equilibrium and residuals; use a patch test and refinement studies. Report discretization uncertainty separately from learned uncertainty. A small algebraic residual does not make a coarse discretization accurate.

For the first batch one AI author supplies the designs, actions and scenarios as code. No autonomous model API is invoked by replay. To expand, commission new independent designs against a coverage matrix: solids vs assemblies, machined vs thin-walled vs cast, blind pockets vs intersecting bores vs fillet chains, failure location, load type and scale. Review each generator before admitting its descendants. Reserve **new** generator lineages for a blind campaign after freezing the policy. Do not tune against them.

## Model ladder

**0. Cheap baselines.** Counts and dimensionless ratios; compare untrained rules, per-action medians and a regularized regression. At the pre-edit decision point exclude *all* downstream measurements, even from a successful sibling. Separately test post-edit/pre-mesh predictors given exact kernel facts, charging their acquisition time.

**1. One-step action model.** Encode oriented face/edge incidence and a separate spatial graph for nearly touching non-neighbors. Combine local curvature and distance relative to proposed mesh size with global body pooling. Tag operation targets and protected interfaces. Condition on mesher version/options, material and BCs. Predict per-stage failure probabilities, log cost/size quantiles, quality tails and matched changes in response. Mask unmeasured heads. Train within-parent pairwise ranking as well as absolute predictions. Compare topology-only, proximity-only, both, and no-action ablations on the same folds.

**2. Learned dynamics.** For two- to four-action sequences, encode measured child geometry as a next-state target. Predict latent transitions with an ensemble plus outcome heads. Split/merge maps need partial correspondences, not permanent face indices. Evaluate rollout drift and whether predicted best sequences actually outperform greedy choices. Use exact kernel transitions whenever cheaper. Replan after one measured edit rather than committing to an imagined trajectory.

**3. Advisory integration.** Expose top alternatives, localized risks, intervals, support/OOD checks and abstention. Start in shadow mode. Calibrate on separate generator lineages. For each real action, require actual validity, mesh checks and applicable physics checks. Sampling uncertainty and unfamiliar geometry triggers real execution, not automatic rejection. Reserve uniform exploration to estimate what the policy misses.

## Evidence gates for larger campaigns

- First instrument setup, geometry, surface mesh, volume mesh, solve, queue and memory separately. Cache temperature and hardware must match. Compare wall time and CPU-seconds: skipping parallel work need not save wall time.
- Before optimizing, estimate headroom with an oracle and a fixed rule. For failure ranking, require both successful and failed attempts. Record success-at-k, attempts to first verified candidate, calibration, tail cost, and missed feasible cases. Bootstrap **families**, not sibling rows. Match timeouts as censored runs and separate infrastructure faults.
- Tier by information cost: geometry checks on all designs, local or coarse meshing on a broad sample, volume meshing on controlled forks, physics on matched successes, converged reference solves on a stratified subset. Maintain a randomized audit subset when the rest are actively selected. Log sampling probabilities.
- Proposed promotion criterion on a new blind campaign: at least 30% less compute at matched verified success, no observed regression on clean controls, and at least 95% retention of feasible decisions. Publish paired confidence intervals and require enough independent cases to resolve regressions before activation. These are targets, not results.
- Start structural. A future flow campaign needs its own fluid domains, regime, boundary conditions, grid placement replicates, pressure/force quantities and convergence criteria. Structural compliance is not a proxy for drag. Training a shared encoder is a hypothesis to compare against separate models.

## Research anchors (methods, never training inputs)

| Primary work | What to borrow | What it does not establish here |
| --- | --- | --- |
| [Sandia, CAD Defeaturing Using Machine Learning (2019)](https://www.sandia.gov/research/publications/details/cad-defeaturing-using-machine-learning-2019-06-01/) | Prioritize edits using local pre-mesh quality predictions. | A mesh improvement need not preserve a load path. |
| [Learning-Based Prediction of Tetrahedral Mesh Quality under Nondeterministic Meshing (2026)](https://doi.org/10.1137/1.9781611979138.20) | Treat quality as variable across meshing trials. | Repeated runs of one geometry are not independent designs. |
| [Text2CAD (2024)](https://arxiv.org/abs/2409.17106) | Express design intent as a replayable construction sequence. | A successful construction does not establish engineering validity. |
| [BRepNet (2021)](https://arxiv.org/abs/2104.00706) | Directed boundary topology for localized geometry encoding. | Nearby surfaces need not share an edge. |
| [MeshGraphNets (2021)](https://arxiv.org/abs/2010.03409) | Learned physical response on an existing mesh. | A mesh-based input is unavailable at a pre-mesh decision. |
| [PlaNet (2019)](https://proceedings.mlr.press/v97/hafner19a.html) | Compare sequences in latent space, then replan from observations. | Long-horizon CAD planning still requires new transition evidence. |