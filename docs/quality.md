# What a CAD pass means

Goal-only sessions test whether the hidden gauges actually distinguish
parameter edits. This is evidence of functional sensitivity to those gauges,
not of task quality, originality or generalization. The same model may have
proposed the problem and the checks in separate calls. To measure transfer,
freeze an external task set before generation, hold out whole interface and
construction families, report failures as well as successes, and audit for
geometric duplicates across splits. Never split parameter siblings between
training and evaluation.

## What is measured

A passing session checks every declared setting against frozen gauges. Each
STEP must round-trip, match the analytical membership samples, pass the
structural and wall screens and reproduce its nominal history. Construction
and readback share OpenCASCADE. A passing program is one candidate, not one
independent design per parameter value. Different programs can produce
identical material. See [competing starts](session.md#competing-starts).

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
* Programs containing a [round sweep](sweeps.md) also include toroidal
  faces in this screen. They bypass the bounding-box shortcut for pairs
  involving a torus and check additional locations for concentric elbows.
  A local flat cut can thin a bend while leaving both straight legs intact.
* Programs containing a [loft](lofts.md), [skin](skin.md) or [rational
  loft](nurbs.md) also include imported B-spline
  surfaces. `spline_faces` counts those separately from `analytic_faces`.
  In addition to the kernel's closest pair, project a 3×3 grid from each
  spline onto the other face. The same trim, distance, normal, material and
  segment tests apply. A narrow wedge need not have opposing normals; this
  is not a minimum-thickness guarantee.
* `minimum_panel_radius_mm` is an optional full-domain screen on the
  prescribed side patches of a standalone rational loft. It is not a radius
  check on arbitrary imported surfaces. STEP correspondence is sampled;
  neither joins nor global tool access are certified.
* [Cubic profiles](bezier.md) include extruded and revolved sides in the
  wall screen using trimmed distance, normal and material queries. The
  `spline_faces` bucket includes generic extrusion supports reported as
  `Unknown` by the pinned importer. This is not a surface type certificate.
  A requested curve radius is not a global tool-access or wall guarantee.
* [Shell](shells.md) programs include conical faces in the final wall
  screen and separately enforce the minimum on all measured pairs at the
  shell stage. Further cuts and additions can change the final thickness.
  `required_walls` checks selected local normal intervals on any final part.
* The default 0.5 mm limit is a project screen, not a universal shop rule.
  Distances within 1e-6 mm of zero or the limit are not classified as thin.
  Counts of supported/other faces, distance queries and candidate intervals
  describe coverage. More than 512 supported faces, 8192 distance queries,
  or a kernel error blocks a pass. This is not exhaustive: curved surfaces
  outside the supported set, nonparallel wedges, blends, tiny patches, trimmed
  edges and interrupted walls can evade it. This is not process qualification.

## Reproduce the wall stress sweep

From the checkout, run `"$PYTHON" -B -m ops.wall_sweep --seed 55219`.
This uses four concurrent sandboxed workers at most, without network access.
It builds 60 sub-threshold cases and 60 controls across six constructions.
It checks actual witness lengths on rejected parts, not just failure status.
Any disagreement, unrelated failure or missing wall evidence exits nonzero.
Change the seed to vary angles, lengths, offsets, thicknesses and radii.
These synthetic cases measure regression coverage, not field error rates.

## Mixed edge finishes

The [edge protocol](session.md#edge-selection-and-finishing) checks the
shape after each finish and the survival of every requested face in the
final solid. For rotated parts, `"$PYTHON" -B -m ops.sequence_sweep --seed 49139`
checks support bounds, volume, area, face count and Euler characteristic
against a separate mathematical construction. Change the seed for new frames.
The signed material check is important for machining: increasing an internal
pocket radius can reduce tool clearance even when exterior dimensions and
the number of faces do not change.

Research context: Lambourne et al., B-rep Matching for Collaborating Across CAD
Systems (arXiv:2306.03169), study correspondence under geometry and topology
changes. CADIR (arXiv:2608.00891) records topology selections in a construction
graph. Here edit-time selection is checked separately from final geometry.
Relative edge ranks are a local heuristic, not construction provenance or a
general naming solution. Interacting blends remain unsupported.

## Release evaluation — no autonomous results yet

The [blind evaluation harness](benchmark.md) implements the single-suite
freeze, independent starts, hidden checks, controls and measurement steps.
External authorship, split adjudication, prior-exposure audits, comparisons
against other suites, and independent CAD review remain operator obligations.

1. Freeze independent engineering requirements before generation. Group all
   variants, mirrors, related templates and derived assemblies by lineage.
   Reserve entire lineages and functional families, not random parameter rows.
   Do not treat the public examples or scripted adapters as a blind evaluation.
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

Research context: BenchCAD (arXiv:2605.10865v2) distinguishes transfer to new
part families from in-distribution performance. Text-to-CAD Evaluation with
CADTests (arXiv:2605.07807v2) explores executable checks both for evaluation
and for guiding generation; here only the author's own probes guide repair.
CADBench (arXiv:2605.10873v2) studies reconstruction across input modalities
and metrics, a different task from reference-free synthesis. No benchmark
data or reported model scores are imported here.