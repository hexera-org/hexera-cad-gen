# Cross-run retrieval and exploration

This is a local review tool, not a component library. It requires the pinned
CAD environment and Python's standard `sqlite3` with R-tree support. Use
trusted, private storage; the database contains unencrypted STEP geometry.

```sh
./data-gen cad-corpus init /private/index
./data-gen cad-corpus add /private/index /private/run-a
./data-gen cad-corpus add /private/index /private/run-b/candidate-0
./data-gen cad-corpus stats /private/index
./data-gen cad-corpus show /private/index "$DESIGN_ID"
./data-gen cad-corpus related /private/index "$DESIGN_ID"
./data-gen cad-corpus neighbors /private/index "$DESIGN_ID" --setting 0
```

Use the `design_id` from `add`. The input is a full session directory, not
the directory holding multiple candidates. The CLI rejects missing checks,
incorrect evidence, invalid histories and re-evaluation disagreements. It
replays the annotated STEP and reruns the submitted program in isolation
against the original task, including edit windows or goal challenges when
present. For scoped visual repairs the corpus also verifies the bound audit,
rebuilds the first reviewed design at each setting, and repeats the geometric
comparisons. It does not run the reviewer's Python script or certify its
judgment. This does not authenticate the author or the supplied task. Index
only operator-approved sessions. Keep scripted controls apart from real runs.

The index stores one design per ID and a separate row per tested assignment.
It stores normalized, unannotated worker solids by digest, not the task,
model messages, program text, filenames or private gauge descriptions.
Re-adding a design is idempotent if the same settings reproduce the same
geometry, even if the order of axes changed. The original report remains
the record of first insertion. A changed geometry for an existing ID fails.
Each screen and insertion is one transaction; use a single ingestion writer.
The reports are historical: later inserts do not rewrite earlier decisions.

## Geometry and structure are separate

* Each setting is checked against earlier runs, not against its own siblings.
  Equal normalized STEP digests give `same_step`. Otherwise an R-tree retrieves
  nearby solids using surface area divided by volume to the power 2/3 and
  the three principal moments divided by volume to the power 5/3. Each ratio
  must be within a factor of 1.08. The distance is the largest absolute log
  ratio. Up to eight neighbors per setting and 16 comparisons per incoming
  design are attempted. Reaching a limit with remaining candidates marks
  `truncated` and requires review, not a clean search result.
* The CAD worker compares the original frames, then centers and uniformly
  scales the stored solid to the incoming volume. It tries identity and the
  proper rotations matching ordered principal axes, without reflections.
  The best measured intersection over union (IoU) is retained. Transform
  convention: incoming XYZ = scale × rotation × stored XYZ + translation_mm.
  It checks transformed volumes against the original measurements and
  balances the intersection with both directed Boolean differences.
* Zero measured symmetric difference and signature distance below 1e-6
  gives `aligned_copy`. IoU ≥0.99 gives `near_overlap`. A signature collision,
  repeated moments or failed alignment trials without a close match give
  `uncertain`. All of these, and any single matching setting, place the
  design in `review`; the index never deletes an input. A failed worker or
  invalid measurement aborts ingestion. A zero residual is at kernel precision.
* `show` returns the insertion report. `related` finds up to 32 other designs
  sharing a nominal topology or construction signature, including later
  additions. The topology signature refines typed face neighborhoods for
  three rounds using edge kind, wire sizes, surface type and cylindrical
  orientation. The construction signature uses ordered operations, feature
  types, patterns, constraint kinds and shared parameter use, ignoring names
  and dimensions. Neither is an isomorphism test or a novelty score.
  If **both** signatures match an earlier design, the new record goes to
  review even if the dimensions differ enough to miss the geometry window.
  `structural_review_against` names the first such design. `neighbors`
  retrieves nearby settings of other designs by shape signature alone,
  including later additions. It does not run or certify a Boolean comparison.
* `stats` counts designs and settings separately. `screened` only means no
  issue found within this bounded search. Surface subdivision, tiny but
  important feature edits, nonuniform resizing, symmetric axes and shape
  changes outside the retrieval window can defeat this screen. A high overlap
  can hide a functional change. Keep related designs together for split review.

## Audit corpus diversity

```sh
./data-gen cad-corpus audit /private/index --pair-limit 8
```

This read-only snapshot checks every indexed setting and its stored STEP
digest. `exact_grids` counts distinct sorted lists of normalized STEP digests,
preserving multiplicity. `duplicate_designs` counts additional designs in
those groups. The lowest design ID represents each grid. Reordering settings
does not create a new grid. The topology and architecture counts describe
the original indexed designs, not just the representatives.

The audit compares up to `--pair-limit` representative pairs (default 8,
range 0–64) in lexicographic ID order. Use 0 for digest grouping only.
This deterministic prefix is **not a statistical sample**. Each pair has
the separate alignment budget described below. `unexamined_pairs` counts
skipped representative pairs; `unresolved_pairs` counts attempted pairs
classified uncertain or incomplete. `truncated` covers either budget.
Use `compare` on a reported pair for its detailed evidence.

Only identical digest grids are grouped. Aligned copies, near matches and
partial overlaps remain pairwise evidence, never transitive clusters.
Different STEP exports may still describe the same shape. This report
cannot count independent inventions or measure generation yield: failed
attempts are not in the index. Keep scripted controls out of production data.

## Compare two sampled designs

```sh
./data-gen cad-corpus compare /private/index "$LEFT_ID" "$RIGHT_ID"
```

Supply two different `design_id` values returned by `add`. This local,
read-only audit checks the stored STEP digests and compares settings across
the two grids, including pairs outside the intake search radius. It does
not change either insertion report. A failed measurement aborts the command.

`settings` gives the left and right counts. `copy_matching` lists zero-based
`[left, right]` pairs for a maximum one-to-one matching of `same_step` and
`aligned_copy` results. `close_matching` independently allows `near_overlap`
as well. A setting can appear only once per matching. Matching ignores axis
names and order. Inspect `pairs` for individual results, including the scale
and pose mapping the right solid into the left frame when alignment was run.

| `relation` | Evidence |
|---|---|
| `same_step_grid` | Every setting has a distinct equal-digest partner on the other side. No alignment is needed. |
| `aligned_grid` | Copies cover both grids after allowing independent proper rotations, translations and uniform scales. |
| `incomplete` | The alignment budget ran out without establishing full copy coverage. |
| `near_grid` | Full coverage requires allowing IoU ≥0.99. |
| `uncertain` | No full close matching was found and at least one comparison was inconclusive. |
| `partial_overlap` | Some settings match closely, but not both full grids. |
| `no_close_match` | No pair qualified under the tested alignments. |

All equal digests are checked first. Otherwise the audit attempts at most
64 nonidentical pairs in order of increasing signature distance. `truncated`
flags omitted comparisons when that cap is exceeded. A full copy matching
can still be witnessed with comparisons left over. Neither matching optimizes
IoU or guarantees a single common transform across settings.

`same_topology` and `same_architecture` compare the nominal signatures
separately. For example, a small new pocket can change topology even when
all settings exceed 99% overlap. These flags and sampled matches do not
prove functional equivalence or novelty. `novelty_established` stays false.

## Opt-in exploration

```sh
./data-gen cad-session examples/goal.txt /private/fresh --from-goal \
  --explore-from /private/index --candidates 2 --turns 12 --author local-v1 \
  --command /usr/bin/python3 /opt/agent/adapter.py
```

Only goal planning can use `--explore-from`. The index must have at least
one screened design. The planner prefers a least-populated cell combining
nominal boundary handles (0, 1, 2+) and planar-only vs curved surfaces.
Ties use the goal digest. The hint is advisory: the stated engineering need
takes precedence. Only a fixed phrase derived from the selected cell enters
the brief request. No prior designs, IDs, counts, paths or private checks
are supplied. The cell is logged privately in `origin.json`. With `cad-openai`
the category preference is sent to the provider under the existing opt-in;
there are no additional model calls. Do not use steering for held-out tasks.
It neither reads a previous solution into the author context nor automatically
indexes the result. Add approved runs explicitly.

For an offline stress check, run `python -B -m ops.alignment_sweep --seed 43621`.
It generates paired solids with translations, 3D rotations and uniform
scales. Half the pairs also have an intentionally changed bore. These are
geometric test cases, not independent designs or a model benchmark.

Research context: UV-Net (arXiv:2006.10211) and SO3brep (arXiv:2611.05449)
study B-rep adjacency and pose. Here descriptors and registration are
deterministic; no learned embedding, training data or model weights are used.