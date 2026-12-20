# Before the mesh

Can an agent choose a better CAD edit **before** it spends time meshing it? This repository starts from zero, with original AI-authored engineering designs, not a collection of existing jobs. The expensive tools act as teachers. The first student is a one-step ranking baseline, not a trained general world model.

**Source boundary:** no imported parts, customer jobs, inherited labels, external CAD corpora, or production code. The author supplies intent, a constructive geometry program, a load case and alternative actions. The executor measures outcomes. Keep design proposals separate from observations, including failures.

Read [the research plan](docs/research.md) and [the experience contract](docs/experience.md). Numerical outputs are synthetic experiments, not engineering certification.

## Forge: qualify a CAD generator before scaling it

**V14:** [Feature coverage, matched constraints and local fidelity](docs/feature-transfer.md) · [dataset](data/v14) · [matched CAD](data/v14/matched) · [refinement](data/v14/refinement). Eight original families with additive and subtractive polygonal, spherical, toroidal and tapered features. Of 160 uniform panels passing the general mesh screen, 120 missed a 1% feature-volume check. Development CAD/mesh data only; no physical labels or paid generation.

**V13:** [Fixed-task data generation and limitations](docs/branch-data.md) · [dataset](data/v13) · [STEP and MSH archives](data/v13/archives) · [mesh-only refinement](data/v13/refinement). Six original construction families, 72 geometries and 360 directed transition rows. Every one of 90 decision groups has at least two CAD-passing edits, even excluding the no-op. Discrete solver measurements are not validated physical labels.

**V12:** [What actually generalizes? Agent boundaries and a coaxial taper regression](docs/generalization.md) · [fixed-task audit](data/v12/cohort-audit.json) · [rule-based episodes](data/v12/bore-agent.json) · [replication](data/v12/placements). The V12 export has no identical-task comparison between two CAD passes. Separate radius-choice episodes exercise multi-step feedback on known grids. No live inference, training release or spending authorization.

**V11:** [STEP pocket datum and second elasticity implementation](docs/verification.md) · [cross-solve](data/v11/verification) · [replication](data/v11/placements). The two implementations agree on the same meshes, not necessarily on the continuum answer. Still offline; no paid authorization.

**V10:** [adversarial audit, offline spending recovery and remaining gates](docs/audit-v10.md) · [updated placement evidence](data/v10/placements) · [cohort diagnostics](data/v10/cohort-audit.json). The full carrier gauge now includes both mouths. Current labels require replication evidence. No live provider transport or paid generation.

**V9:** [placement sensitivity, mesh-only recovery and matched structural comparisons](docs/numerics.md) · [offline evidence](data/v9). Four of 54 mesh passes did not replicate at the original size. These are development screens, not permission for paid generation or simulation training labels.

**V8:** [engineering label checks and OpenAI-format offline rehearsal](docs/reliability.md). New runs require schema 6 and fresh evidence replay. A screened mesh is not a converged simulation. Paid generation and dataset scaling remain **NO-GO**.

**V7:** [offline broker rehearsal and evaluation](docs/rehearsal.md) · [frozen development protocol](data/protocol-v7.json) · [all-action results](data/ranking-v7.json). The graph-summary model did **not** beat the DSL-only model. The simulator accepts no API credentials. Start with the Linux requirements below.

**V6 offline pilot:** [contract checks, isolated rehearsal, recovery and acceptance gates](docs/preflight.md) · [development transitions](data/transitions-v6) · [action baselines](data/decisions-v6.json). No paid inference. The current subprocess tools require Linux with working unprivileged user namespaces, Bubblewrap and `prlimit`; see the pilot guide before running earlier examples.

**V5:** [generation, verification and graph export](docs/studio.md) · [four new families](studio) · [diagnostics](data/diagnostics-v5.json) · [132 transitions](data/transitions-v5) · [adaptive search](data/exploration-v5.json). Start with the V5 guide to replay the separate roles without inference credentials.

[Protocol and results](docs/forge.md) · [Example designs](briefs) · [Measured comparison](data/forge-v1-summary.json) · [STEP, meshes and evidence](data/forge-v1.zip)

**Audit revision:** [v2 campaign](data/forge-v2-summary.json) · [seeded stress report](data/forge-stress.json). The v1 ZIP is a historical snapshot, not the output of the revised briefs. Rebuild the new evidence locally with the commands below.

**V3:** [research, checks and limitations](docs/validation.md) · [paired construction experiment](data/equivalence-v3.json) · [mesh fidelity results](data/fidelity-v3.json). Each new meshed run reloads its MSH file, verifies the tetrahedral boundary and flags excessive disagreement with the STEP solid.

**V4:** [scientific validity and replay](docs/scientific-validity.md) · [matched archive diagnostics](data/diagnostics-v4.json) · [clevis refinement](data/bore-v4.json) · [structural sensitivity](data/refinement-v4.json). All 54 CAD-positive configurations showed local conflicts at all three uniform sizes. This is diagnostic evidence, **not a training-ready success dataset**.

After installing the dependencies below, run from the repository root:

```sh
python -m forge.run artifacts/check briefs/*.json --workers 4 --mesh-mm 3
# Exit 1 is expected here: V4 withholds qualification on local review.
python -m forge.archive artifacts/check artifacts/check.zip
python -m forge.diagnostics data/forge-v4-coarse.zip data/forge-v4-medium.zip data/forge-v4-fine.zip
python -m forge.stress artifacts/stress --seed 85119 --workers 6 --clean 12 --limit 15
python -m forge.equivalence artifacts/pairs --workers 4 --all-probes
```

This track checks reimported solids against engineering requirements and challenges the checks themselves. It does not use the structural pilot's boundary conditions on arbitrary new parts. The [author loop](docs/forge.md#author-loop) also accepts new programs through a JSON adapter.

## First batch

[Findings and next experiment](docs/pilot.md) · [36 measured transitions](data/batch1.jsonl) · [fold predictions](data/evaluation.json) · [STEP and mesh archive](data/batch1.zip)

The six design recipes and loads were authored here by an AI coding assistant. Replay uses deterministic Python programs, **not** a live model service. Gmsh builds and meshes each solid in memory. A sparse linear tetrahedral solver measures the response. The ranker only sees design parameters, proposed edits and setup. A trivial rule tied it: this pilot is not a demonstrated savings or a trained general world model.

## Reproduce

From the repository root on Linux with Python 3.11 and Gmsh's system libraries (including `libGLU.so.1`):

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m unittest -v
python evaluate.py data/batch1.jsonl
python generate.py artifacts/new-run --export
python evaluate.py artifacts/new-run/rows.jsonl
```

Use a fresh directory on every generation. Omit `--export` to skip writing the STEP and MSH files. No network or API credentials are needed after dependency installation. Each run writes its planned interventions to `manifest.json` before execution, then flushes one transition per line. The evaluator checks against the pinned batch definition; a missing row stops evaluation. For a recorded error the entire sibling group is excluded from the paired score with coverage reported. The archive contains the original manifest and one directory per `family-action-size` with the part and mesh; CAD repeats across the two mesh resolutions. The JSONL holds scalar observations, not field arrays.