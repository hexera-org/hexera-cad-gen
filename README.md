# data-gen · editable engineering CAD

Generate parametric CAD, inspect the actual exported STEP geometry, and hand
off design intent and measured facts. This repository does not configure
analyses, generate meshes or run solvers. Physical performance and manufacturing
qualification are outside the scope of a CAD pass.

**Offline by default.** Only `cad-openai` enables a paid network session; see
[consent, limits and data transfer](docs/session.md#paid-pilot). The example
adapter is scripted. A replay pass is not a claim of AI authorship, novelty,
generalization or manufacturability. Run `./data-gen cad-inventory` for the
recipe breakdown. See [quality evidence and limitations](docs/quality.md).

![Section through the housing seat, face groove and two counterbored mounting holes](docs/housing-section.svg)

This section comes from a plane cut through the exported STEP solid, not the
feature sketch. Change the bearing seat diameter, depth or bolt circle and
rebuild to inspect how the shoulder, register and mounting pattern move.

## Recover and edit a STEP export

Every newly released STEP carries its accepted construction history and a
measured face/edge graph, including individual assembly components. A matching
`.step.json` companion is written alongside it. With the offline environment
below, try copying **just the STEP** to a new location:

```sh
mkdir -p artifacts
./data-gen cad-build bushing artifacts/original
cp artifacts/original/model.step artifacts/copied.step
./data-gen cad-history artifacts/copied.step --replay > artifacts/history.json
./data-gen cad-history artifacts/copied.step --probe --parameters '{"bore":18,"length":32}' > artifacts/edit.json
./data-gen cad-probe artifacts/edit.json
```

The attachment is a data-gen extension, not a vendor-native feature tree.
Keep the companion: other tools can strip STEP comments. The accepted program
and public design intent travel with the file; review them before sharing.
See [history format and replay limits](docs/history.md).

## Compare two STEP revisions

`cad-diff` compares single solids in the same coordinate frame. It reports
added and removed volume separately, overlap and the largest residual's
location. Without a policy, a pass means the measurement succeeded, not
that the designs match. To check that a larger bore removes material only
inside a specified cylinder, try:

```sh
./data-gen cad-build bushing artifacts/larger --parameters '{"bore":18}'
./data-gen cad-diff artifacts/original/model.step artifacts/larger/model.step \
  --policy '{"windows":[["z",0,0,-29,34,10]],"mode":"remove","minimum_change_mm3":1}'
```

With windows, reported residual locations refer to material **outside** them.
A failed policy or unverified comparison exits nonzero. The same rules can
protect [unrelated geometry across parameter edits](docs/session.md#check-which-material-an-edit-may-change).

## Reference-free agent sessions

`cad-session` accepts an external task, not a catalog key. An operator-supplied
offline adapter chooses the construction, measurements, edits and submission.
`cad-probe` is the standalone measurement tool. See [protocol](docs/session.md).
Neither command includes a model or contacts a provider.

For a bored plate with editable edge fillets, try
`./data-gen cad-probe examples/finished-plate.json --sheet /tmp/plate.png`.
See [edge selection and finishing](docs/session.md#edge-selection-and-finishing)
for the supported geometry, independent finish requirements and limits.

For a constrained round-ended slot, run
`./data-gen cad-probe examples/arc-slot.json --sheet /tmp/slot.png`.
The [curved sketch](docs/session.md#circular-arc-sketches) uses a driving
radius and tangent joins; separate box and cylinder gauges check the cut.

With `data-gen/features/2`, a single named cut can describe a row or bolt
circle. Change the count, pitch or hole diameter without rewriting individual
cuts. The [runnable probe](docs/session.md#session-feature-language-data-genfeatures2)
uses degree-based formulas and `repeat`, then locates a cylindrical face on
the reimported STEP by its centroid.

Sessions map expanded operations back to source features, report invalid
feature indices and let the agent restore earlier builds or edits. Submission
preserves the editable program. Only then does the evaluator rebuild the
parameter grid against private gauges; a preview pass is not acceptance.

### Constrained sketches on arbitrary planes

```sh
mkdir -p artifacts
./data-gen cad-probe examples/constrained-slot.json --sheet artifacts/window.png
"$PYTHON" -B -m ops.sketch_sweep --seed 47831
```

The example solves a rectangular window centered on a side plane. Change
`width` or `height` to resize it symmetrically without moving the center.
The solid is checked using separate material and clearance gauges. The
[constraint protocol](docs/session.md#constrained-sketches) also supports
inclined planes and full-turn radial sections. The offline sweep compares 64
randomly oriented solids with independent rotation matrices and analytic
volume, surface area, center, topology and bounding-box expectations.

### Inspect and repair a real STEP export

```sh
mkdir -p artifacts
./data-gen cad-probe examples/offset-bore.json --sheet artifacts/offset-bore.png
```

![Three measured sections of a blind, offset hole](docs/offset-bore.png)

This intentionally fails. Left to right: X, Y and Z cuts. Navy is material;
red obstructs the requested bore; cyan marks material missing from its rim.
The central section shows the blind floor. These are plane intersections
with the reimported solid, not projections of the construction tools.

In a session, `repair` compares proposed edits, while `fit` searches up to
512 combinations of dimensions or formulas. Only actual STEP measurements
can promote a shortlisted candidate; neither pixels nor sampled points can.
See [search protocol, evidence and limits](docs/session.md#measured-repair).

## Run offline

Use Linux with Python 3.11, the pinned `requirements.txt`, Gmsh runtime libraries,
Ruff, `/usr/bin/prlimit` and `/usr/bin/bwrap` with namespace isolation enabled.
Set `PYTHON` to the absolute interpreter in your environment. From the checkout:

```sh
mkdir -p artifacts
./data-gen cad-program manifold artifacts/manifold
./data-gen cad-verify artifacts/manifold
./data-gen cad-carrier artifacts/bearing --od 34
./data-gen cad-verify artifacts/bearing
./data-gen cad-build sink artifacts/sink --parameters '{"fins":10}'
./data-gen cad-build housing artifacts/housing --parameters '{"seat":48,"depth":20,"pcd":84}'
./data-gen cad-verify artifacts/housing
./data-gen cad-library artifacts/library
./ops/ci.sh
```

After publishing a reviewed commit, run `./ops/verify-main.sh` from a clean
checkout. It checks GitHub's HEAD and main against local HEAD, clones the
published revision, runs CI locally in that clone and checks the remote again.
It needs GitHub read access and the same absolute `PYTHON` path as CI. This is
not a server-side required status check.

Use new destinations. `cad-library` checks 31 archived design briefs in
`briefs`, `studio` and `pilot` (207 total parameter combinations, **not** 207
distinct designs). Only complete passing families are exported. The current
wall screen withholds `bleed` and `return_line` (29 packages, 197 published
assignments). See `withheld` in `collection.json` for measurements. The
library also rejects matching nominal measurement signatures.
`cad-collection` separately exercises four dimensional recipes.
The carrier is a coordinated four-component assembly. These are synthetic
references, not a general manufacturability or model-performance benchmark.

## Rebuild archived sections

```sh
./data-gen cad-briefs
./data-gen cad-program channel_20_24_3 artifacts/channel
./data-gen cad-verify artifacts/channel
./data-gen cad-library artifacts/extended --include-sections
```

The extended library adds 117 fixed configurations across seven section
families (148 recipes, 324 tested assignments, 146 packages covering 314
assignments after withholding two families). These are variants,
not 117 independent design concepts. Use `cad-briefs` to see dimensions and
which historical edits exceed the original stock limits. The default library
is unchanged. See [section conventions](docs/cad.md#section-configurations).

## Author a complete program

```sh
./data-gen cad-author manifold artifacts/repair --author scripted-v1 \
  --command "$PYTHON" "$PWD/examples/manifold_replay.py"
./data-gen cad-verify artifacts/repair/accepted
```

The example intentionally drills a blind outlet, reads the measured violation
and replaces its program. `--command` is an operator-trusted offline adapter,
not model input. The isolated adapter receives the fixed requirements but not
the reference program. It returns `{"program":[...]}`. The checked language in
`data_gen/program.py` supports up to 64 named additive/subtractive features,
parameter references, profile extrusions and revolutions. No model code runs.
Only the successfully rebuilt package belongs in a dataset; keep `attempts/`
private. To check one proposal without an adapter, use `cad-program` with
`--proposal FILE`. These offline commands do not call the API.

Use `data_gen` for Python imports. See [exchange contracts](docs/cad.md).
The offline broker's `simulator.py` is a fixture provider for agent
accounting tests, not an engineering simulator.