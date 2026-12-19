# Forge: test the CAD, then test the tests

The input is a frozen specification in millimetres and a **separate** editable construction program. The inspector sees a reimported STEP and numerical requirements, not a feature list extracted from author claims. The runner grades the result against the intended fault only after inspection. A kernel crash cannot score as a detected mutation.

## First qualification run

Three original AI-authored recipes; each has a nominal case, 15 parameter variants and two positive controls. None is imported. The same assistant wrote the initial specifications, programs and challenges. Their execution is separated, but this is **not** an independent blind generalization experiment. Some positive controls change the tooling without changing the solid. Do not count 73 rows as 73 independent designs.

| Family | Intended-valid accepted and meshed | Planted faults | Missed by structural checks alone | Missed with envelope added | Detected by intended check |
| --- | ---: | ---: | ---: | ---: | ---: |
| Clevis | 18/18 | 6 | 5 | 5 | 6 |
| Flange | 18/18 | 7 | 7 | 7 | 7 |
| Manifold | 18/18 | 6 | 6 | 5 | 6 |

The final run has 437 recorded operation prefixes across the 73 cases, including repeated prefixes. Each trace contains the literal operation, solid count, volume and signed volume change; replay prefixes to regenerate intermediate solids. Only the final STEP is stored per case. The 54 accepted solids were meshed at 3 mm; the rejected cases have no mesh labels. This run contains no new physics solutions. An intentional defect is **not** evidence of a mesher failure.

**A check we had to add:** moving one flange hole by 0.35 mm preserved volume, face count and area but obstructed about 6.16% of the required east clearance volume. A separate, extra hole outside all protected regions originally passed. The revised flange contract explicitly counts five inner loops on the bottom plane (shaft plus four fasteners). The six-loop case is now a regression test, not a held-out discovery. A blocked T outlet and a disconnected clevis arm exercise different checks.

## V2 audit and autonomous challenge loop

The v1 mutation set was too narrow. A cross-drilled manifold leak, extra clevis and flange tunnels, and a sealed flange cavity all passed v1. Topology now checks the number of shells separately from boundary Euler characteristic, including interior face wires. Blind pockets can leave topology unchanged, so the three revised briefs also specify more of the required material. A swapped clevis rib width and height revealed that changing shape does not prove a parameter means what it says. The nominal and parameter-grid checks now verify the feature and its surroundings independently.

From the repository root, run `python -m forge.stress artifacts/stress --seed 85119 --workers 6 --clean 12 --limit 15`. Use a new output folder and a different starting seed to explore new draws. The loop is offline, not a model call or a self-modifying agent. Each round selects parameterized parents and applies 11 faults and six valid alternatives. It records plans before execution, STEP artifacts, measured results and a running report. It stops at the requested consecutive clean count or the round limit (maximum 100). Rejected controls, accepted faults, wrong diagnoses and inconclusive trials reset the streak. **Any** finding makes the invocation unsuccessful even if later rounds are clear. Inspect the flagged seed and case, add a regression and fix the spec, generator or implementation before replaying. Do not automatically weaken a requirement to force a pass.

Final development run: seeds 85119–85130, 132/132 faults detected by the expected check, 72/72 controls accepted, no worker errors. These are geometry-only tests of specified fault distributions, not meshing labels or independent designs. The separate v2 campaign reran the 73 original variants against stronger contracts with 54 valid meshes at 3 mm and 19 targeted rejections. The author loop was tested with the offline manifold replay, not a paid provider.

The parameter diversity screen compares volume, area, centroid and bounds rounded to seven decimal places. Identical measurements block qualification pending review, not proof that two solids are identical. Equivalent tools are permitted as explicit controls. The screen runs within families, not across a corpus.

## Writing a design

Start with [the manifold](../briefs/manifold.json). Give each family a unique lowercase identifier and record who generated it in `source`. The first value of each parameter is nominal. The full Cartesian product must fit within 64 settings. Vary at most six axes, with one to eight distinct finite values each. Use `$name` for substitution; expressions, paths and generated Python are not part of the language.

- `program`: up to 64 named `add`/`cut` operations, starting with an addition. Primitive arrays: `["box",x,y,z,dx,dy,dz]`, `["z",x,y,z,length,radius]`, `["ring_z",x,y,z,length,inner,outer]`. Cylinders and rings also support the positive X and Y axes. Dimensions must be at least 0.001 mm. Each operation must change material by more than 1e-8 cubic mm in the requested direction.
- `spec.topology` (optional): `cavities` counts additional closed shells and `handles` is the total genus expected for the closed, orientable boundary. This assumes the trimmed analytic faces supported by the DSL, not arbitrary imported surfaces. Topology cannot distinguish equal-genus rearrangements.
- `spec.parameter_regions` (optional) uses the same format as `regions`, with up to 64 regions combined. It applies only to nominal and parameter-grid cases: alternate edits may intentionally replace or remove the parameterized feature. Put unconditional constraints in `regions`. Both types support an `except` list of up to 16 primitive volumes subtracted from the fixture before measuring occupancy.
- `spec.bounds`: `[xmin,ymin,zmin,xmax,ymax,zmax]` in the declared frame, absolute tolerance 0.0001 mm. `spec.regions` are named solid fixtures. A `void` fixture permits at most 1e-6 occupied fraction; `material` requires at least 1−1e-6. Size fixtures explicitly for design clearances. Overlap is computed with solid Boolean intersections, not sampled points. Optional `spec.openings` maps an envelope side such as `zmin` to an interior wire count. It requires one identifiable planar face and counts loops, not through-depth; pair with clearance checks.
- `edits`: independent siblings of the nominal program, never chained. `replace` changes a named step's primitive; null deletes the step. A `control` must pass. A `mutant` must fail its specific `target`, e.g. `region:floor`, not merely fail somewhere else. A qualified family needs parameter probes, a valid alternative, a negative challenge, all intended positives passing, all target violations found, and no execution errors. An input with only a nominal case can still be measured but cannot qualify.
- Structural checks: one positive-volume body with positive area, two edge uses per edge including seams, no loose entities, plus volume, area and bounds comparison across STEP export/import. These checks are **not** a complete B-rep validity proof. Unsupported fixtures, failed probes and process failures cannot approve a part. A failed structural prerequisite leaves dependent probes unverified. A failed mesh is a separate execution error, not a retroactive change to CAD validity.

## Author loop

Run this offline example in a fresh directory. It simulates an author that drills a blind outlet and then corrects the depth using measured feedback. It does not call an LLM.

```sh
python -m forge.author artifacts/draft briefs/manifold.json --author 'scripted replay 1' \
  --command "$(command -v python)" "$PWD/examples/manifold_replay.py"
python -m forge.run artifacts/judge artifacts/draft/candidate.json --workers 4
```

Replace the final command with a trusted operator-provided adapter for an actual model. The `--command` flag must be last; executable paths should be absolute because the working directory is temporary. One JSON request arrives on stdin: `instructions`, `brief`, `spec`, `parameters`, `required_step_ids`, and on retries `feedback` and optionally `previous`. Return only a JSON array of construction steps on stdout. The reference program, edit list and expected failure targets are withheld. The agent may revise steps, not the frozen contract. The input brief can omit `program`; the grader still needs named interventions compatible with the proposal. A probe pass is not a qualification; run the hidden challenges separately. Do not give an external author access to the grading files in a blind evaluation.

Each adapter call has a 120-second timeout. Default three attempts, maximum ten. Invalid replies and the first failed parameter case feed the next round; adapter process errors stop the session. The operator chooses the provider, billing and permissions. No model or network connection is required for replay. Launching a trusted adapter is not a sandbox; use external isolation for untrusted workloads.

## Evidence and limits

`forge.run` requires a fresh directory. The manifest precedes all attempts. Each process gets a 30-second wall limit by default (`--timeout`), and the worker count is bounded to 1–16. Mesh size is optional. There is a preflight envelope estimate, not a hard RAM limit. Use process/container limits before increasing scale. Rows record checks, lineage, per-stage seconds and errors. `parent` and `child` identify recipes plus parameter settings, not unique shapes. Keep every family together when splitting training data. Never feed targets, case names, outcome traces or measurement fields into a pre-action predictor. Missing cases are errors, not negative labels.

`forge.archive` accepts v2 and v3 runs. New v3 campaigns additionally reconcile fixture evidence, operation deltas and serialized-mesh fidelity; see [validation](validation.md). Void fixtures are clipped to the declared envelope after exclusions. Empty intersections are unverified. Material fixtures are not clipped. The parameter diversity screen now includes the centroidal inertia tensor. Archive checks compare the planned population and row identities, trace, check set, worker inputs/results, STEP and mesh hashes and recomputed summary. Publication uses a temporary ZIP without overwriting a destination. These checks detect inconsistent or damaged evidence, not coordinated forgery. Timings, headers and bytes can vary across replays. Existing v1 snapshots remain readable, but raw v1 runs lack mesh hashes. The author adapter accepts up to 65,536 UTF-8 bytes after completion, spooling output to a temporary file. This is not a disk quota. Worker process failures stop author retries instead of training on an infrastructure fault.

This first version covers axis-aligned single-solid examples. It does not prove tolerances outside the specified regions, global manufacturability, motion, strength, or flow. Next evaluation: have separate authors propose unseen fixtures and hold back fault families, compare no feedback vs measured feedback at matched budgets, and adjudicate false acceptances before expanding the dataset.

## Method references, not data sources

- [CADEvolve](https://github.com/kulibinai/CADEvolve): generators as editable programs, execution feedback.
- [CADTestBench](https://github.com/dimitrismallis/CADTestBench): executable requirements and challenge cases.
- [CADGenBench](https://github.com/huggingface/cadgenbench): separate geometric validity from interface checks.
- [build123d-MCP](https://github.com/pzfreo/build123d-mcp): distinguish unverified checks from pass and fail.

Forge is a new implementation using the existing Gmsh dependency, not a fork or a benchmark of those repositories. No external CAD files, generated programs or training labels were imported.