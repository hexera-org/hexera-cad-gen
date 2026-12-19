# Forge V12 — what actually generalizes?

**Development evidence only.** The generator can execute bounded programs, report measured errors and compare some interventions. We have not demonstrated performance on new design populations, trained a general engineering world model or run a live model. No external designs, labels or CAD files were used.

## What the agent does

* `forge.studio.freeze` requires a registered brief, grid and operator policy before requesting a specification. There are eight current registered families, not an open-ended brief generator. The requirements role can add checks, not delete required ones. An independent review of the policy's interpretation of the brief is still needed.
* `forge.author.iterate` asks for a complete JSON construction, compiles it and tries the parameter probes. On a violation it returns the previous proposal and public measurements for a replacement, up to three rounds by default. `forge.studio.studio` separately requests a control and faulty edits from a challenger. Its qualification campaign is CAD-only. The role is not a blind external judge.
* `forge.responses` builds a strict Responses request with tools disabled. `forge.rehearse` calls a local broker and `forge.simulator` uses `forge-scripted-v1` fixtures, including a deliberately wrong first draft. It does not call OpenAI. The 1,008 placement trials are executions of authored documents, not AI conversations. `forge.explore` is a separate stochastic parameter search.
* `forge.bore_agent` is a deterministic decision policy. It is not an LLM or a trained planner. Its measured episodes are separate from the one-step export and the six structural families.

## Why 252 distinct inputs do not give 252 choices

The [audit](../data/v12/cohort-audit.json) groups the exact public input excluding only `edits`: same parent program, graph, resolved requirements (including CAD-only scope) and mesher. This intentionally measures exact matches, not geometric or semantic equivalence. Of 189 groups, 165 contain one action, nine contain three, and 15 contain four. **No group has two CAD-passing actions.** Parameter probes change resolved fixtures. Deliberate edits share functional requirements but offer just one passing control. A score pooling those tasks does not demonstrate ranking valid alternatives at fixed requirements.

The eight parent programs use two to four steps. Counting each of 84 child IDs once gives 609 planar, 145 cylindrical and 10 conical faces. Child IDs are not independent designs. Of 50 replicated screens, 36 come from carrier and shoe; only 25 distinct children ever screen. Guide, nozzle and return line have no replicated screens. All 23 sensitive/unverified outcomes abstain. No edited child is a subsequent parent in this export. There are no aligned load/response observations in it. The separate structural study checks two discrete solver implementations, not continuum accuracy.

## A schema-valid, non-coaxial nozzle

At `a796fad`, changing only the positive control to `["frustum",0.4,0,0,0,0,24,3.5,8]` passed the challenger schema, both functional gauges and the CAD-only campaign (seven positives, three detected faults). It was **not** a mesh pass: the 3 mm campaign sent all seven positives to review. A cone can contain the minimum throat and leave the outer annulus intact while missing the specified axis.

The new `coaxial_taper` datum applies even to controls. For this registered interpretation the inlet is at low Z, the outlet is larger and the XY datum is (0,0) mm. On the reimported STEP we require a cylindrical outside, one conical inside and two planar annular ends. At each end the unsplit circular boundaries must meet the appropriate side faces. We measure both centers and radii and compare to the axis, not the recipe. The 1e-7 mm numerical band is not a manufacturing allowance. Drafted stock, split rims, steps and other unsupported topologies cannot earn a pass. Other checks still enforce the throat, stock and annulus. The predicate does not verify a curved mesh or arbitrary passages.

Rebuild pre-V12 schema 6 nozzle evidence. In the [refreshed placement study](../data/v12/placements/report.json), the nozzle contract changed for 30 panels. No original mesh hashes (including missing values) or panel decisions changed. Of 120 nozzle checks, 96 passed **this datum alone**, 12 inverted tapers failed and 12 blind holes had unsupported topology. The thin-wall cases still fail their annulus gauge. The off-axis example is a disposable regression outside the cohort.

## A bounded feedback experiment

The [episodes](../data/v12/bore-agent.json) pose a different task: choose among explicitly allowed CAD radii, not how to mesh an immutable design. Varying radius also changes the exact CAD gauges. Keep the functional gauges, non-radius parameters and mesh settings fixed. Never enlarge a specified hole to work around discretization. For fixed CAD, mesh refinement is a separate action.

At each visited state, a fresh baseline run must match the published panel before the policy can use its decision. On `review` only, increase the radius with the largest positive baseline mesh intrusion to its next permitted value. Stop if no increase is available, there is no intrusion above numerical contact, or the classification is not `review`. The policy sees no future decisions. Record all one-axis increases after choosing, reusing measurements within an episode. Updating a selected state changes the available actions. Branches include future observations: **never feed the full trace to a predictor**. Keep related families and every branch and resolution together when splitting data.

Across four known families and three mesh sizes, 69 distinct case/size panels supported 12 episodes with 25 selected moves. Eight episodes made at least two moves. At 23 visited states at least two increases passed CAD; at six a replicated screen and review were both available. Three episodes terminated screened, five in review and four sensitive. On the 3 mm rotor the right radius changed from 2.55 to 3.1 mm, then the left from 2.55 to 2.9 mm; each removed one mesh intrusion. No physics or optimality claim follows. This post-hoc policy and grids were developed with access to the cohort; the traces are neither blind nor new independent designs.

## What to test before scaling

Freeze original, independently authored briefs, controls, faults and acceptance tests before viewing proposals. Hold out entire construction strategies and feature combinations, not just dimensions. Require multiple CAD-passing alternatives under the same requirements. Include unsupported tasks and test abstention. Broaden the language and graders together (sketch constraints, rounds, patterns, assemblies). Measure first-attempt versus repaired success, false acceptances, diversity, cost per distinct accepted program and multi-step prediction error against simple policies. Pair geometry with loads, supports, quantities of interest and convergence evidence before interpreting outcomes as physics.

GPT-6.3 Astra (`gpt-6.3-astra`) is a candidate for bounded JSON proposals, not the grading oracle. No Forge performance estimate can be inferred from other CAD benchmarks. A supervised model comparison would need independent spending enforcement, verified request and usage accounting, a restricted project, no automatic retry, tested recovery of uncertain debits and explicit authorization. Existing simulator token counts, receipts and rates are not provider contracts.

## Reproduction

Use the pinned environment and fresh directories. Rebuild the three research archives and export as in [V8](reliability.md) with the current documents. From the checkout root, with `work` set to their parent:

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -B -m forge.replication "$work/placements" --workers 7
python -B -m forge.recovery "$work/placements"
python -B -m forge.cohort_audit "$work/export" "$work/audit.json"
cmp data/v12/cohort-audit.json "$work/audit.json"
python -B -m forge.bore_agent "$work/agent"
cmp data/v12/bore-agent.json "$work/agent/report.json"
python -B -m unittest test_taper test_replication test_bore_agent test_decisions
```

The export and agent match the committed panel, not an arbitrary new run. New STEP header timestamps change file digests. Compare replayed measurements and mesh bytes instead. Historical results remain at their original revisions.

Method references (not design sources): OpenAI, *GPT-6.3 Astra* model documentation and *Structured model outputs*; Gmsh reference manual, OCC curve loops, mass and center of mass; Mallis et al., *Text-to-CAD Evaluation with CADTests* (arXiv:2605.07807); Willis et al., *Fusion 360 Gallery* (arXiv:2010.02392); Hafner et al., *Learning Latent Dynamics for Planning from Pixels* (ICML 2019).