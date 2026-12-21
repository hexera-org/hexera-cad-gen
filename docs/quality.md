# What a CAD pass means

`cad-inventory` counts program recipes, not learned outputs. Historical source
labels are declarations, not authenticated model traces. Catalog builders and
the four-component assembly are outside this inventory. One operation can
encode a complex profile; operation counts are not quality scores.

The extended regression archive includes 117 fixed configurations across
seven section families (148 recipes overall, 324 tested assignments, 146
packages covering 314 assignments after withholding two families). None
of these counts estimates the number of original designs. These programs
are not inputs to `cad-session` or `cad-openai`.

Goal-only sessions test whether the hidden gauges actually distinguish
parameter edits. This is evidence of functional sensitivity to those gauges,
not of task quality, originality or generalization. The same model may have
proposed the problem and the checks in separate calls. To measure transfer,
freeze an external task set before generation, hold out whole interface and
construction families, report failures as well as successes, and audit for
geometric duplicates across splits. Never split parameter siblings between
training and evaluation.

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
* The program worker screens the imported solid for thin material between
  opposing planar and cylindrical faces, including parallel inclined planes,
  bore-to-wall and bore-to-bore ligaments and tube walls. OCC minimum-distance
  points can land on an end rim. The screen samples along the shared axis or
  projected face overlap, including near curved trims on pocket floors. It
  checks trim membership, opposing normals and material transitions, then
  intersects an extended segment with a copy of the STEP body. A single common
  edge must reproduce the candidate's length and midpoint. A narrow empty slot
  is not a thin wall. Failure evidence includes the first confirmed interval's
  endpoints and length, **not** a global thickness minimum.
* The default 0.5 mm limit is a project screen, not a universal shop rule.
  Distances within 1e-6 mm of zero or the limit are not classified as thin.
  Counts of supported/other faces, distance queries and candidate intervals
  describe coverage. More than 512 supported faces, 8192 distance queries,
  or a kernel error blocks a pass. This is not exhaustive: curved surfaces
  other than cylinders, nonparallel wedges, blends, tiny patches, trimmed
  edges and interrupted walls can evade it. The screen also runs on catalog
  regenerations and individual carrier components, not across mating gaps.
  A failed wall can still yield assembly diagnostics but cannot qualify the
  assembly. A pass cannot establish process capability.
* `cad-library` checks every assignment. A demonstrated failure withholds
  that entire family, including passing siblings. `collection.json` separates
  `tested_grid_cases`, published `grid_cases`, `parents` and `withheld`.
  Infrastructure errors and indeterminate evidence abort collection. Inspect
  `complete_population` before requiring a full set. The unchanged `bleed`
  and `return_line` studies intentionally exercise thin stock. Their six
  failing configurations have approximately 0.05–0.35 mm of material. No
  historical content is grandfathered in. Regenerate in a new destination:
  new reports include wall coverage and STEP/input digests, so prior packages
  require the original checkout for exact byte replay.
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

## Reproduce the wall stress sweep

From the checkout, run `"$PYTHON" -B -m ops.wall_sweep --seed 55219`.
This uses four concurrent sandboxed workers at most, without network access.
It builds 60 sub-threshold cases and 60 controls across six constructions.
It checks actual witness lengths on rejected parts, not just failure status.
Any disagreement, unrelated failure or missing wall evidence exits nonzero.
Change the seed to vary angles, lengths, offsets, thicknesses and radii.
These synthetic cases measure regression coverage, not field error rates.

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