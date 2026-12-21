# CAD handoff protocols

Read `manifest.json` first. All formats include `design.json`, `metadata.json`,
`verification.json`, a [history companion](history.md) per STEP, and a
manifest binding the other files by SHA-256.
Use `cad-verify DIRECTORY` to reconstruct one package, not a collection root.
Identity hashes are not signatures. Only the catalog format uses the linked
catalog metadata schema and four-view preview below.

## data-gen/program/1 — full feature programs

`cad-program` accepts one named brief and an optional closed JSON object with
one `program` array. Use the corresponding reference JSON for examples. The
brief, functional material/void fixtures, allowed parameter grid and required
step names come from the checkout, not the proposal. Noncontract names are
canonicalized. `model.step` is the first grid entry. The report includes
each assignment, effective feature history, pre-export and STEP geometry,
fixture violations and an independent constructive point comparison. A pass
requires all grid assignments to pass and distinct measurement signatures.
This is not proof of geometric uniqueness or correctness outside the grid.
Hidden fault edits are not passed to the author or scored as grid entries.
`cad-author` retains up to three trials separately, then rechecks the winner.

### Section configurations

`cad-briefs` lists the fixed section IDs accepted by `cad-program` and
`cad-author`. Each is a single-assignment `data-gen/program/1` brief: select
another ID to regenerate linked dimensions. There is no expression evaluator.

* V28A: `heat_bar`, `tie_tube`, `torsion` (round shaft) and `flexure` (T)
  plus single-axis increases of 10, 25, 50 or 100 percent. For instance,
  `flexure_web_25` widens the centred web from 3 to 3.75 mm. The sleeve bore
  stays at radius 4 mm. `section.exceeds_stock` in metadata names dimensions
  over the archived ceilings. These stress cases are retained for geometry
  testing and are not stock-qualified designs.
* V28C: `i_beam`, `channel` and `tube` (rectangular), 600 mm along +X.
  Suffixes give width along Y (16/20/24), height along Z (20/24/28) and
  uniform thickness (2/3/4), in mm. The channel opens toward +Y.

`measured_section` records area and centroidal second moment about the Y
axis derived from the imported volume and inertia. Publication checks both
against section formulas, checks the centroid and, for round sections, the
polar second moment. These are geometric quantities only. The historical
material, load and response models are not part of these packages.

## data-gen/carrier/1 — coordinated assembly

`cad-carrier --od N` accepts integer bearing outer diameters 28–34 mm.
Housing, bearing envelope, cover and shaft have separate STEP files in one
assembled frame. The V20 construction updates the seat, boss, ribs, pilot
pattern and cover together. Metadata records component roles, circular rims
as [x,y,z,radius] in mm, interface checks and all six pairwise common volumes.
Gaps are radial. These checks describe nominal geometry, not tolerance stacks,
preload, physical contacts or a fully detailed rolling bearing.

## data-gen/cad/1 — dimensional catalog

Target: one editable component per package. No mesh, solver input or implied
physical qualification. V29 evidence and V26 accounting are separate contracts.

Before accepting a design, freeze the family requirements, editable ranges,
datum frame and interface selectors. Build nominal and one-at-a-time lower and
upper edits in isolation. Require effective features, a single closed shell,
expected topology, analytic volume agreement and unique functional surfaces
on both native and STEP geometry. Check that edits change the part. These are
sampled challenges, not proof over a continuous parameter space.

Generate the reference set twice in independent directories. Compare all bytes
except the exporter clock (normalize only this field), replay each package,
and challenge tampering including rehashed metadata. Keep rejected proposals
for diagnosis outside accepted packages. Do not register generated examples
as historical evidence or count parameter variants as new parent designs.

## Reproduction and editing

Use the pinned checkout and sandbox described in the README. Commands resolve
relative destinations against the caller, require an existing parent directory
and never replace a package. Try these from the repository root:

```sh
./data-gen cad-list
./data-gen cad-collection artifacts/catalog-a
./data-gen cad-collection artifacts/catalog-b
diff -qr artifacts/catalog-a artifacts/catalog-b
./data-gen cad-verify artifacts/catalog-a/clevis
./data-gen cad-build clevis artifacts/wider --parameters '{"gap":21}'
./data-gen cad-verify artifacts/wider
```

`cad-list` reports `[minimum, default, maximum]` inclusive. All parameters
are integers in millimetres except `fins`, a count. Copy the complete
`parameters` object from `design.json`, change the desired values and pass it
to `--parameters` to derive a variant. Omitted values use catalog defaults.
Do not edit the exported STEP or restamp the manifest. Parametric editing
requires this version of the catalog, not just a STEP viewer. The ordered
features are resolved construction operations, not native CAD system sketches.

### Piloted bearing housing

`housing` is a standalone component, not a replacement part for the V20
assembly. `seat` is the nominal bearing outside diameter, `depth` includes
the 1 mm lead, and `pcd` is the bolt circle diameter. The 4 mm radial shoulder
and 6 mm hub wall follow the seat. The flange radius follows half the bolt
circle plus 11 mm. Six holes start on +X and advance 60° toward +Y.

The worker checks axial and radial dimensions from matched STEP faces,
including each head seat, hole alignment, rim and groove clearances. It
intersects that same imported solid with Y=0 through bolts 0 and 3 and
compares the four island areas with independent axial layer calculations.
`section.svg` hatches the nominal cut. These are local checks, not a global
minimum-wall search. The groove is nominal geometry; no seal, bolt, bearing
fit, retention method or tolerance class has been qualified.

## Consumer contract

Validate `metadata.json` against the [consumer schema](cad-metadata.schema.json)
after checking `manifest.json` for `data-gen/cad/1`. Reject duplicate JSON
keys and non-finite numbers. Confirm a one-to-one match between selector IDs
and measured region keys. Structural validation alone cannot establish that
the package matches the exported solid; use `cad-verify` for replay.
`bounds` lists XYZ minima then XYZ maxima in mm. `inertia_mm5` is geometric
inertia, not a mass tensor for the proposed material.

- `manifest.json` is written last. It identifies the version, family, design
  input identity and SHA-256 of every other file. Identity is not a signature.
  `cad-verify` rebuilds from the family and parameters rather than trusting
  hashes, labels or imported third-party files. The housing requires an extra
  file, `section.svg`, alongside the seven standard catalog files. Byte replay
  assumes the same CAD runtime and platform.
  STEP FILE_NAME uses a fixed 2000 epoch for reproducibility, not provenance.
- `design.json` carries family requirements, editable values, resolved feature
  order and direct parameter dependencies. The kernel accepts only the
  existing bounded constructive language. No executable model output.
- `metadata.json` separates authored purpose, right-handed datum description
  and service context from proposed materials/processes, unknowns, intended
  region selectors and actual STEP measurements. No implied fits, physical
  properties, load magnitudes, fixtures, mesh or solver instructions.
- Match selectors by analytic type, trimmed centroid, area and axis. Planes
  have negligible axial span; full cylindrical walls require transverse
  diameters and axial length consistent with area and radius. Reject missing,
  ambiguous or reused faces. No kernel face numbers cross the contract.
  Fin IDs are ordered from negative X; a count change adds or removes
  slots. Do not infer material-point correspondence across revisions.
- `verification.json` carries the operation history, nominal measurements,
  family-specific dimensional screens and independent low/high challenges
  (skip an endpoint if already nominal). The clevis gap must change inertia
  while preserving volume. Challenges include the re-resolved interfaces.
  These checks do not certify machining, strength, tolerance or assembly fit.
- `views.svg` projects sampled re-imported edges into four views. Hidden
  edges are included. This is a wireframe, not a dimensioned drawing.

## Offline agent boundary

`data_gen.cad.agent.attempt` accepts a trusted callback returning a bounded
JSON byte string containing only `parameters`. It supplies a strict schema
and catalog context, with at most three turns. Malformed or out-of-range
proposals receive controlled reason codes; kernel failures halt, not retry.
The collection uses nominal scripted responses, writes `attempts.jsonl`
outside individual packages and finishes with `collection.json`. No raw
responses are retained. A partial directory is not a completed collection.

The four families exercise turned, milled and extruded design intent.
One parent per family plus an exact measured-signature check is not a general
near-duplicate detector. Live model feature authoring, paid accounting,
visual review, broader family coverage and multi-part qualification remain
separate milestones. No network transport, paid calls, training or private
CAD inputs are enabled by these commands.