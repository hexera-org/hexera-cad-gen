# Portable parametric history (`data-gen/history/1`)

Each newly released `.step` has a sibling `<filename>.json` and an embedded
copy of the history. Only successful offline or online session submissions
are releases. Internal worker files, failed candidates and diagnostic previews
are not releases.

## Legacy exports

The fixed design library and package commands were removed after commit
`0c5209bf96955a1aaac95768ede10edb57e9117a`. Existing STEP files are not
changed. Self-contained `data-gen/program/1` and `data-gen/features/2`
histories remain replayable. For `data-gen/cad/1` and `data-gen/carrier/1`,
`cad-history` can read embedded records in the supported history format,
but cannot authenticate the old recipe ranges or regenerate the part.
Use the original checkout for legacy editing, replay and package verification.

## Read, verify and edit

* `cad-history STEP` prints the [companion JSON](history.schema.json), even
  after copying or renaming the STEP alone. If a companion exists it must match
  exactly. Checks include bounded decoding, checksums, declared grid coverage,
  closed edge walks, reciprocal face/edge references, surface and curve counts,
  Euler characteristic, face area sum and sampled attribution indices.
* `cad-history STEP --replay` additionally reconstructs **every recorded setting**
  in an isolated CAD worker. For nominal, it compares normalized STEP bytes,
  the operation trace, properties, construction graph and topology, then reads
  the annotated file back again. For each edit it exports and reimports a fresh
  STEP and compares the recorded measurements. All rows must pass the default
  wall screen and structural checks. Session and program axes require the full
  Cartesian product. The worker has
  a 120-second limit for the complete replay. Use the same pinned runtime.
  This does **not** authenticate authorship, certify intent, rerun private
  requirements or verify assemblies.
* `cad-history STEP --probe --parameters '{"bore":18}'` emits input for
  `cad-probe`. Omit the override to recover nominal input. `--replay` can be
  combined with `--probe` to check the original first. Programs and sessions
  keep parameter references; sessions also retain formulas and repetitions.
  A probe is not approval of the edit.

## Data for downstream consumers

* `source` records recipe, construction type, ordered program, nominal values
  and explicit axes. `intent` contains the public brief, bounds and unknowns.
* `construction_graph` maps each source feature to its parameter names, prior
  body and zero-based expanded operation indices. These are ordered Boolean
  operations, **not** inferred sketch constraints. `operations`
  records literal tools, effectiveness, prefix solid counts, volume and signed
  volume change;
  no executable Python source is embedded.
* For [constrained sketches](session.md#constrained-sketches), the source
  retains literal seed vertices, plane directions and driving constraints.
  The nominal `operations` contain solved coordinates. Constrained graph nodes
  also carry `solutions` per setting and repeated instance. `setting_index`
  indexes `tested_settings`; `operation_index` is local to that expansion,
  so changing a repeat count can shift later indices. Each entry records
  equation count, rank, remaining degrees of freedom, redundancy, maximum
  residual, row-normalized condition number and iteration count. Replay
  solves the original constraints again, not just the final coordinates.
* Each session fillet, internal fillet or chamfer stores `selected_edges` in the nominal
  trace. Its construction node stores `finishes` in setting order. Each row
  includes the resolved selector, sharp endpoints, midpoint, length, inward
  local axes and verification (matched face count, predicted and measured
  addition or removal, and two residual volumes). For a sequence, each stage
  also records its source name, expanded index and normalized STEP digest.
  The corresponding intermediate `part-finish-N.step` files belong with the
  private session evidence for corpus import. Standalone replay regenerates
  them from the original program. When replaying multiple settings in one
  process, only freshly regenerated edit files have their auto-numbered
  OpenCASCADE PRODUCT labels reset to the per-setting export order. Supplied
  STEP files are never renumbered. Internal edges carry `concave:true`. For
  internal or sequential finishes `peer_rank` gives the like-oriented edge
  count followed by counts on the negative then positive sides of the local
  U, V and rail axes (1e-6 mm tie allowance). Replay reselects on each rebuilt prefix
  and rechecks the exported solid. The selections describe the **pre-finish**
  body, not indices into the final graph. Private finish requirements stay out.
* `tested_settings` reports measurements at each tested assignment. `edit_effects`
  contrasts single-axis changes with nominal volume, area, face count and
  boundary Euler characteristic. New exports also preserve the center of
  volume and 3×3 geometric inertia tensor at each setting and their deltas.
  The tensor is about each solid's own centroid in common XYZ directions,
  in mm⁵ (not material mass inertia). These are differences, not derivatives.
  Earlier histories without these two fields still replay their recorded
  measurements. Keep the original checkout for exact legacy package bytes.
* `measured_step` is the nominal STEP readback. `brep` is a geometry graph:
  `faces[].loops` lists edge indices per wire; `edges[].vertices` references
  `vertices_mm`. `face_uses` records both incident uses, including twice on
  the same face for a periodic seam. Indices are local to this artifact, not
  persistent topology names or oriented half-edges. Face records include
  area, surface type, centroid, OCC bounds, available sampled normals and
  cylinder data. Bounding boxes can overestimate trimmed extents.
  For designs using `arcprofile` or `arcprofile3d`, every nominal STEP
  `Circle` edge also stores `circle`: center, unit axis, midpoint, radius
  and unsigned sweep in degrees. Measurements come from the trimmed STEP
  curve, not the sketch bulges. A Boolean can split or erase source arcs,
  and the axis follows curve parameterization, not wire orientation. The
  original sketch and its signed bulges are retained separately. Histories
  without arc sketches keep the earlier edge representation for byte replay.
* `sampled_support` compares up to five on-face samples with analytical tools
  on both sides of the local normal. Each candidate references `operations`
  and reports how many samples support it. There can be zero or several; this
  is **not** exact face ownership. `faces_with_support` measures coverage.
  Neither a match nor a missing label changes the geometric acceptance gates.
* `qualification` explicitly disclaims manufacturing qualification and novelty.
  Measurements are geometric, not material mass or performance. The geometry
  writer and reader share the same CAD kernel.

## Routed sections

Each expanded `sweep` operation records the nominal analytical `sweep`
properties: centerline length, straight lengths, bend centers, plane normals,
angles and radii, section area, volume, surface area and envelope. These are
tool properties **before** combination with other material. Routed B-reps
include circular edge supports and torus center, axis, major/minor radii and
inward orientation where applicable. The attachment checks these records;
replay reconstructs geometry for every tested assignment. Standalone sweeps
also require the [full face correspondence check](sweeps.md). Approval of
private bend or edit requirements is not embedded in the portable STEP.

## Ruled lofts

An expanded `loft` operation records section areas in ascending station
order, span volumes and the panel areas (span order, closing edge first,
then successive edges). `volume_mm3`, `area_mm2`, `center_mm` and `bounds`
inside the `loft` object describe the isolated tool, not the post-Boolean
part. The reader recomputes them from resolved coordinates. Standalone
replay additionally verifies the imported caps and ruled panels against
the [station geometry](lofts.md). Private section targets and edit policies
are not stored in the STEP history.

## Inward shells

For [rational lofts](nurbs.md), `operations[i].shape` retains the original
knots, weights and controls, and `operations[i].loft` stores the integrated
properties. The STEP represents the spans as separate patches. On standalone
solids each edge's `nurbs_samples` has nine rows of XYZ and derivatives with
respect to the normalized trim parameter. Portable validation checks unique
endpoint correspondence and these measurements in either traversal direction.
The private panel-radius threshold stays in the evaluation, not the STEP.

For a [guided skin](skin.md), `operations[i].loft` records the station areas,
span volumes, panel areas, center, area, bounds and volume. The resolved
shape retains correspondence codes, heights, handles and guide slopes.
For standalone skins, portable checks bind imported cubic edge controls to
the expected anchor pairs. Replay reconstructs and inspects the panels at
each recorded setting. Full sampled surface evidence stays in the individual
verification reports rather than in the STEP header.

For [Bézier tools](bezier.md), `operations[i].bezier` stores section area,
perimeter, volume, surface area, centroid, bounds and numerical peak curvature
per cubic. The solved shape retains the handles. In programs with such tools,
`BSpline` edges carry `cubic_controls_mm` reconstructed from the imported trim,
or null when the sampled trim is inconsistent with a single cubic. This does
not identify an original feature after a Boolean. Standalone profiles require
every expected rim or seam to match. Replay rechecks each setting; private
curve requirements stay outside the portable record.

For a [shell](shells.md), `operations[1].shell` records the nominal cavity,
outer and inner support targets, thickness, opened roles, removed volume
and expected remaining volume. `construction_graph[1].shells` records one
resolved stock and verification per tested assignment. Each verification
includes the shell-stage STEP digest, paired face measurements, measured
normal thicknesses, shape facts and both Boolean residuals. With subsequent
operations this is an intermediate digest, not the released model digest.
Replay rebuilds these stages and compares the evidence. A private wall
requirement on the final part is not part of the exported history.

## Storage and confidentiality

The companion holds `step_sha256`, `history_sha256` and `history`. The latter
is sorted compact JSON, ASCII escaped, no non-finite numbers. A Part 21 header
comment carries its digest and a zlib-compressed base64 copy. The inner
`geometry_step_sha256` covers the timestamp-normalized STEP without the
comment. The outer digest covers the exact annotated file. Both file types
and decoded histories are bounded to 4,000,000 bytes. Hashes are not signatures.
Treat incoming data as untrusted. Do not execute embedded content.

The comment does not convert the file to AP242 PMI or a commercial CAD
system's native history. Other readers may discard comments on import or
rewrite the STEP. Preserve the original file, companion and package manifest.
The embedded information is **not encrypted**. The public session brief,
design dimensions and feature identifiers are visible. No private session
fixtures, rejected branches, adapter identity, credentials or conversation
are copied by the exporter. Keep the rest of the session private. The local
revision log records accepted state transitions, including restored branches;
invalid proposals and unsuccessful search trials remain in the turn folders.

Research context: CADIR (arXiv:2608.00891) motivates explicit parameter and
feature dependencies; A2Z-10M+ (arXiv:2603.12605) motivates geometric and
topological annotations. Intent2CAD (arXiv:2611.03449) studies recovering
reusable parameters for later edits. This implementation uses the existing
bounded language and sampled attribution, not those projects' datasets or models.