# What a CAD pass means

`cad-inventory` counts program recipes, not learned outputs. Historical source
labels are declarations, not authenticated model traces. Catalog builders and
the four-component assembly are outside this inventory. One operation can
encode a complex profile; operation counts are not quality scores.

## Nominal CAD handoff (`data-gen/handoff/1`)

Run `./data-gen cad-handoff DIRECTORY` on a manifold, rectangular tube or
channel program package. This requires full byte replay, then runs a separate
sandbox on the matching nominal STEP and brief ID. Save stdout outside the
package. The result binds the design ID and STEP SHA-256. Unsupported profiles
and mismatches fail. Ordinary `cad-verify` does not require this extra check.

* Manifold: match three full circular rims by center, plane and radius. Cap
  just those openings outside the part and subtract material and caps from
  a larger box. Require exactly one enclosed region besides the exterior,
  with a witness 1 mm inside each port in that same region. Report its volume.
* Rectangular sections: distinguish open and closed sides with a material
  witness. Match the expected wall planes and sample each trimmed face at
  quarter, half and three-quarter length on its centerline. Report separation
  and midpoint coordinates, not a joined surface model.

Distances use 1e-6 mm numerical matching, not production tolerances. These
fixed-frame tests do not certify all cross sections, wall continuity, joint
geometry, manufacturability or downstream analysis suitability. They use the
same CAD kernel, are public, and do not constitute blind evaluation. Derived
reports never count as additional designs.

## Implemented checks for full programs

* `cad-verify` reconstructs the package using the current checkout. Both the
  builder and STEP reader use OpenCASCADE. Reimport exercises exchange, but
  is not cross-kernel interoperability. Distinct IDs do not imply distinct parts.
* After structural and fixture checks, the worker searches the imported solid
  for thin material between axis-aligned planar faces. It samples up to nine
  positions per overlapping face pair, testing both trimmed faces, three
  interior points and two exterior points. A witness below 0.5 mm (1e-6 mm
  numerical guard) rejects the trial and returns endpoints to the adapter.
  This project screen is not a universal shop rule. It can miss curved,
  inclined, tiny or unsampled webs; interrupted intervals can mislead it.
  It does not apply to catalog or assembly packages.
* Changed canonical programs are compared with the brief's reference solid
  in the same frame at **every** assignment, after authoring. Each grid row
  records Boolean intersection-over-union and added/removed volume. Failure
  to establish a positive, bounded common volume blocks publication. An
  unchanged canonical program is labeled `reference_program` without an
  extra intersection. This compares geometry, not provenance.
* Symmetric difference at most 1e-6 mm³ on every assignment is labeled
  `same_solid_within_tolerance`. Otherwise minimum IoU at least 0.99 means
  `near_reference_review`; the rest are `different_geometry_review`.
  These are triage labels, not novelty decisions. A missing critical hole
  can have high IoU. No alignment, scale normalization or corpus search is
  performed. The CLI never grants novelty or manufacturing qualification.
* Earlier alternative programs without overlap reports must be regenerated
  into a fresh directory for current byte replay. Keep their original checkout
  for historical replay. Never restamp the old manifest.

## Proposed release evaluation — not run

1. Freeze independent engineering requirements before generation. Group all
   variants, mirrors, related templates and derived assemblies by lineage.
   Reserve entire lineages and functional families, not random parameter rows.
   Do not treat the public fixtures or example adapter as a blind evaluation.
2. Provide functional intent and mating constraints without reference programs
   or acceptance probes. Freeze hidden witnesses, negative controls and edit
   tasks outside the agent's context. Do not feed their results into retries.
3. Separate exact reproduction from open-ended synthesis. For each, compare
   against a scripted baseline, report first-pass and fixed-budget success by
   family, and count malformed output, timeouts and rejected attempts. Record
   model revision, prompt and tool versions and costs privately. Never infer
   model identity from operator-supplied labels.
4. Test unseen compound edits, preservation of unrelated interfaces and
   expected changes to dependent features. Measure false accepts on deliberately
   broken parts and false rejects on alternate valid constructions.
5. Require a second CAD reader, process-specific tool access and tolerance
   review, and independent human review of sections and feature histories.
   Compare against the entire corpus for near duplicates before counting a
   distinct design. Quarantine missing evidence rather than assigning a pass.

Research context: BenchCAD (arXiv:2605.10865), Text-to-CAD Evaluation with
CADTests (arXiv:2605.07807), and CADBench (arXiv:2605.10873). No benchmark
data or reported model scores are imported here.