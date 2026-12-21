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
  exactly. The command checks bounded decoding, record structure and checksums.
* `cad-history STEP --replay` additionally rebuilds the nominal program in a
  disposable CAD worker. It compares normalized STEP bytes, the operation trace,
  nominal properties, the construction graph and measured topology. The worker
  reads the annotated STEP back again. Use the same pinned runtime. This does
  **not** authenticate authorship, repeat other settings, certify declared
  intent or reconstruct hidden requirements. For packages use `cad-verify`
  for all member bytes, other settings and assembly checks.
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
* `tested_settings` reports measurements at each tested assignment. For catalog
  parts these are nominal plus individual endpoint challenges. `edit_effects`
  contrasts single-axis changes with nominal volume, area, face count and
  boundary Euler characteristic. They are measured differences, not derivatives.
* `measured_step` is the nominal STEP readback. `brep` is a geometry graph:
  `faces[].loops` lists edge indices per wire; `edges[].vertices` references
  `vertices_mm`. `face_uses` records both incident uses, including twice on
  the same face for a periodic seam. Indices are local to this artifact, not
  persistent topology names or oriented half-edges. Face records include
  area, surface type, centroid, OCC bounds, available sampled normals and
  cylinder data. Bounding boxes can overestimate trimmed extents.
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