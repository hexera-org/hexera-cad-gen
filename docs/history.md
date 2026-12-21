# Portable parametric history (`data-gen/history/1`)

Each newly released `.step` has a sibling `<filename>.json` and an embedded
copy of the history. This includes catalog, program, author, library and
collection exports, the four carrier components, and successful offline or
online session submissions. Internal worker files, failed candidates and
diagnostic previews are not releases. Earlier exports are not modified;
rebuild from source into a new directory for the new format. Older packages
need their original checkout for exact byte replay.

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
  Cartesian product, catalog parts require the individual range endpoints, and
  carrier components record the supplied assembly diameter only. The worker has
  a 120-second limit for the complete replay. Use the same pinned runtime.
  This does **not** authenticate authorship, certify intent, rerun private
  requirements or verify the complete assembly. Use `cad-verify` for whole
  packages and their additional checks.
* `cad-history STEP --probe --parameters '{"bore":18}'` emits input for
  `cad-probe`. Omit the override to recover nominal input. `--replay` can be
  combined with `--probe` to check the original first. Programs and sessions
  keep parameter references; sessions also retain formulas and repetitions.
  For catalog parts and carrier roles, data-gen resolves the parameter edit
  with the matching built-in recipe, remeasures the envelope and emits literal
  operations. Regenerate the **whole** carrier with `cad-carrier` for release.
  A probe is not approval of the edit. Fixed recipes have no editable axes.

## Data for downstream consumers

* `source` records recipe, construction type, ordered program, nominal values
  and either explicit axes or `[minimum, default, maximum]` ranges. `intent`
  contains the brief or role, available catalog interfaces, proposed choices,
  unknowns, and applicable measurements. Carrier roles share `design_id` and
  the assembly frame. Use the role and file digest to identify one component.
* `construction_graph` maps each source feature to its parameter names, prior
  body and zero-based expanded operation indices. These are ordered Boolean
  operations, **not** inferred sketch constraints. Carrier parameter influence
  is derived by comparing the two supported diameter endpoints. `operations`
  records literal tools, effectiveness, prefix solid counts, volume and signed
  volume change. Catalog and carrier formulas live in versioned Python recipes;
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
* A terminal session fillet or chamfer stores `selected_edges` in the nominal
  trace. Its construction node stores `finishes` in setting order. Each row
  includes the resolved selector, sharp endpoints, midpoint, length, inward
  local axes and verification (matched face count, predicted and measured
  removal, and two residual volumes). Replay reselects on each rebuilt prefix
  and rechecks the exported solid. The selections describe the **pre-finish**
  body, not indices into the final graph. Private finish requirements stay out.
* `tested_settings` reports measurements at each tested assignment. For catalog
  parts these are nominal plus individual endpoint challenges. `edit_effects`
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

## Storage and confidentiality

The companion holds `step_sha256`, `history_sha256` and `history`. The latter
is sorted compact JSON, ASCII escaped, no non-finite numbers. A Part 21 header
comment carries its digest and a zlib-compressed base64 copy. The inner
`geometry_step_sha256` covers the timestamp-normalized STEP without the
comment. The outer digest covers the exact annotated file. Both file types
and decoded histories are bounded to 4,000,000 bytes. Hashes are not signatures.
Keep `cad-metadata.schema.json` alongside `history.schema.json` for its relative
reference. Treat incoming data as untrusted. Do not execute embedded content.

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