# Forge V5: qualify new constructions and export one-step experience

Run commands from the repository root in the environment described in the README. Every run needs a new destination. No outside CAD, production code or training labels were imported. The four programs and their challenges were authored here by an AI coding assistant. The role replay is scripted, **not** a claim about live model performance.

## Separate the roles

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python examples/studio_replay.py setup artifacts/adapters
python -m forge.studio artifacts/session artifacts/adapters/brief.json artifacts/adapters/config.json --workers 4
python -m forge.adversary artifacts/challenge studio/guide.json examples/guide_holdout.json \
  --budget 2 --command "$(command -v python)" "$PWD/examples/challenge_replay.py"
```

The adapter config is an operator-owned object with `requirements`, `author` and `challenger` entries. Each entry has an `identity` and a `command` argv array with an absolute executable. Use absolute paths: adapters run in temporary directories. Each takes one JSON object on stdin, responds only with JSON on stdout, and has a 120-second timeout. Supply only trusted commands. This separates information in messages, **not** filesystem access, network access, weights, billing or permissions. Run external authors in separately restricted environments for a genuine blind trial. No paid agent was launched.

1. The brief has `family`, `brief` and `parameters`. The requirements author receives the text and axes, never the construction. It returns `spec` and `interfaces` (required editable step IDs). Require both material and void fixtures, and parameter witnesses for each axis. Store the frozen contract before the first design attempt.
2. The author sees that fixed spec. Only replacement programs are accepted. On the scripted guide the first, vertical hole failed; the corrected inclined hole passed the grid. Qualification is still pending at this point.
3. The challenger sees the completed candidate and returns controls and targeted changes. Require a control and at least two distinct violated requirements. Only measurements determine whether these claims hold. `forge.studio` measures **CAD**, not mesh or physics. Run the resulting `challenged.json` with `forge.run` for mesh trials.
4. The optional adversary can propose entirely different programs, not just replacement steps. It sees nominal values, public tests, the reference program and public feedback. A separate list of holdout regions must first accept the reference. A counterexample must pass public tests while failing a private check. Keep proposals and errors. The guide regression adds a groove beside a step that originally escaped the public tests. The new `step_surround` requirement catches it. The example holdout is published, so this is a regression, not a blind result.

## Geometry and independent verification

The existing box, ring and cylinder vocabulary now includes `["rotbox",cx,cy,z,width,height,depth,degrees]` (rotate about bottom centre around Z), `["cylinder",x,y,z,dx,dy,dz,r]` and `["frustum",x,y,z,dx,dy,dz,r0,r1]`. The signed axis vector contains the length. Taper radii must be positive and distinct. The kernel's conservative box for an oblique bore overstated the guide height by 5.49 mm; six exterior slab distances measure actual support positions before and after STEP exchange.

The construction's analytic membership is computed independently of kernel Booleans using signed primitive margins and set union/difference. Compare with reimported STEP point classifications at 96 envelope and 16 per-tool locations (fixed seed; ignore margins within 1e-5 mm). A mismatch or lack of both inside/outside evidence withholds a positive verdict. The reference/vertical guide substitution test found 11 discrepancies among 144 locations. This is a sampled independent calculation, **not** an independent STEP reader or a general B-rep proof. Multiple bodies are unverified by this check. A wrong program can still match its own STEP.

The mesh auditor rotates oblique cylindrical voids into a local axial frame for finite-span projection. Tapered surfaces and composite fixtures still use sampling. Only parameter fixtures may opt into `cad_only: true`; functional regions cannot opt out. On the carrier the exact drill radius is checked on STEP while mesh clearance always uses the specified 2 mm minimum. This is a distinction in the design brief, not a retroactive change to V4 labels.

For first-order tetrahedra, a spatial search bounds potential intersections. The auditor tests positive-volume overlap using face normals and edge cross products, skipping face neighbors already checked for opposite orientation. Shared contact alone is allowed. The tolerance is the greater of 1e-10 mm and 1e-11 times the maximum mesh extent. More than three million candidate pairs produces an audit error, not a pass. Tests compare 48 random pairs with a separate barycentric feasibility calculation. This is a floating-point screen, not exact geometric certification; coincident nonconforming contacts and sub-tolerance overlaps can escape.

## Evidence and outcome contrast

Each of [3 mm](../data/forge-v5-3.zip), [6 mm](../data/forge-v5-6.zip) and [15 mm](../data/forge-v5-15.zip) contains 44 research attempts. There are four parents, not 132 independent designs. At each size all 12 deliberate faults failed their intended CAD check and all 32 positives passed CAD. All 132 produced measured meshes. Across sizes, 18,000 membership probes and 2,315,599 candidate tetrahedron pair checks were recorded, including repeated geometry. The [diagnostics](../data/diagnostics-v5.json) still flag perfect in-sample global classification from family and size, and leakage via grading metadata. There are no mesher-generation failures here.

| CAD-approved local result | 3 mm | 6 mm | 15 mm |
|---|---:|---:|---:|
| No witness | 14 | 10 | 14 |
| Review | 18 | 22 | 18 |

`no_witness` is not a physics guarantee. Family and resolution identify 85/96 local labels in-sample. The carrier supplies the within-family contrast; the other three families are still individually single-class. These are development examples only. The [older geometry stress suite](../data/stress-v5.json) operates on V4 families separately.

```sh
python -m forge.run artifacts/studio3 studio/*.json --workers 4 --mesh-mm 3 --research
# Expected exit 1 if any family needs review. Inspect summary.json before archiving.
python -m forge.archive artifacts/studio3 artifacts/studio3.zip
python -m forge.diagnostics data/forge-v5-3.zip data/forge-v5-6.zip data/forge-v5-15.zip
python -m forge.transitions artifacts/graphs data/forge-v5-3.zip data/forge-v5-6.zip data/forge-v5-15.zip --workers 4
python -m forge.explore artifacts/search studio/carrier.json --budget 12 --seed 5204
```

The [adaptive search](../data/exploration-v5.json) measures one baseline and 12 bounded, single-parameter changes at three resolutions. It mixes uniform restarts and perturbations of previous candidates, weighting individual parents inversely by the population of their outcome bin. Each fully measured bin retains its lowest total element count, not a general speed claim. All attempts remain in the ledger. Use continuous axes only. Do not treat this adaptive sample as a population estimate. Attempt 11 measured minimum cable radii 2.617, 1.830 and 2.294 mm, respectively: only the middle resolution violated the 2 mm clearance. Never infer clearance solely from the requested size.

## Reading the transition ledgers

The export verifies campaign evidence and uses isolated STEP extraction workers. Graphs include face types, areas, centroids, oriented edge uses, edge lengths and distances for all non-edge-adjacent face pairs. Seam loops count twice. Extraction caps a part at 256 faces; pairwise distance extraction is quadratic. Native failures stop export rather than silently trimming the dataset.

- `inputs.jsonl`: nominal parent graph and construction, functional requirements, proposed operation replacements/deletions by parent index, mesher settings. No grader IDs, outcome fields, child graph, target names or parameter-only fixture list. The empty action is the control. This is a **pre-edit** decision record, not a CAD generator.
- `outcomes.jsonl`: aligned child graph, CAD status, measurement stage, global and local outcomes, element count, quality and timings. Missing observations are null. The graph is a next-state target, never an input for that example. No simulation fields are inferred.
- `lineage.jsonl`: audit metadata, never features. `manifest.json` binds the three files by hash and lists leave-one-family-out test indices. Train on the complement. The exporter rejects duplicate child-resolution pairs, mixed policies/schema versions, changed STEP data for the same child, and identical construction programs or STEP data across families. It cannot detect every geometrically equivalent reparameterization. Do not use row order as a feature.

The new archive format is v5. Existing v4 evidence still replays with its original rules. No model has been trained on these records; broader construction families, separately authored held-out designs, mesh-failure coverage and independent physics references remain prerequisites for scaling.