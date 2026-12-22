# Blind engineering evaluation

`cad-benchmark` measures one pre-registered suite. It does not generate tasks,
provide a library of solutions, or train on results. Have independent engineers
write functional requirements and private witnesses before the author sees any
tasks. Use other people to review feasibility, exclusions, dimension ranges,
control labels and possible prior exposure. Retire the holdout after use.

## Prepare and freeze

Use a trusted Linux host with the pinned CAD environment. Store all inputs and
results outside the checkout and shared runtimes. With an offline budget:

```sh
./data-gen cad-benchmark freeze /private/suite.json /private/trial \
  --adapter /private/author.py
```

Save the returned `freeze_id` separately **before** generating anything. Review
the frozen case order, attempts, `max_calls`, transport, code and total cap.
Then run once, substituting the recorded digest in `FREEZE_ID`:

```sh
./data-gen cad-benchmark run /private/trial --freeze-id "$FREEZE_ID"
```

The offline author is one reviewed, standalone Python file (≤1 MB). It runs
with isolated Python in a fresh networkless [adapter sandbox](session.md) per
turn. Read one session request on stdin and write one JSON action on stdout.
No custom arguments, mounts, planning stage, corpus, candidate hints or
reference programs. The frozen copy, not the original file, is used. Audit the
author and shared runtimes separately for embedded answers or access to tasks.

## Manifest contract

Supply a strict JSON object (≤4 MB), no additional fields:

* `schema`: `data-gen/benchmark/1`.
* `budget`: e.g. `{"turns":6,"repeats":2,"timeout_seconds":120,"cents":0}`.
  Integers only. Each held-out task gets 1–8 fresh starts with the same 2–24
  turns each, including submission. No unused turns transfer. Timeout is per
  author call (1–120 seconds); existing CAD subprocess and tool limits also
  apply. This is not a wall-clock deadline for the suite. A [batch](session.md#parallel-previews)
  uses one author turn. `batch_calls` separately counts requested child calls
  in processed batches, including invalid children. A turn containing any
  invalid child counts once toward `invalid_turns`. Previews see public
  settings only and do not replace the first build or the submitted program.
  `explore` and `promote` each cost one author turn. `explored_programs`
  counts all processed candidate slots, including invalid ones. An invalid
  candidate counts once per affected turn. `exploration_measurements` counts
  dispatched comparison cases; `exploration_reuses` counts avoided dispatches.
  Neither includes promotion or release workers. Opening with `explore`
  earns no first-build credit, even if a later promotion passes.
* `cases`: 2–256 objects. Include at least one `heldout` case and one
  `calibration` case. All have a unique `id`, `split`, `family`, `lineage`, and
  `task`. Identifiers are lowercase letters, digits or underscores, start with a
  letter, and are at most 48 characters. Use the existing `data-gen/task/1`
  [session contract](session.md) inline (≤64 KiB encoded). Give functional
  prose (≤4096 characters), exact bounds, parameter axes and private checks.
  Optional `hidden_values` maps existing axes to additional nonempty lists,
  e.g. `{"travel":[4.5,7]}`. Their full Cartesian product with public settings
  must fit the usual eight values per axis and 64 settings in total. Keep the
  nominal first. State operating ranges in prose without pointing out probes.
  For editable cases supply distinct region checks at every assignment and
  `private.edit_scopes` where unrelated interfaces must be protected.

For **continuous** axes bounded by exactly two public endpoints, a held-out
or calibration case can instead request e.g.
`"sample_edits":{"seed":7163751,"axes":{"travel":4,"offset":1}}`.
Each count (1–6) includes the midpoint. For the remaining values divide
the interval into equal-width strata and sample once inside each. A fixed
digest of the schema, private unsigned 64-bit seed, case ID, axis and stratum
determines the offset, independent of declaration order. Use a fresh private
seed per evaluation. Freeze records the exact coordinates in `sampled_values`;
claim recomputes and checks them before dispatch. The designer sees only the
original public axes. Sampled and explicit hidden edits can coexist on
different axes. Duplicate values, invalid assignments or grids above the
existing limits reject the plan, not individual rows. Use explicit values
for categorical, integer or count axes. Testing interior points does **not**
prove correct behavior over the full interval.

The three splits have different roles:

1. `development` registers already exposed tasks for overlap checks only.
2. `calibration` additionally requires `controls`: 2–16 objects, each with
   `expected` (`accept` or `reject`) and `program` (the session feature array).
   Include both labels, independent acceptable alternatives and deliberately
   broken but compilable solids. Duplicate lowered programs with renamed steps
   are rejected. These programs are never passed to an author or counted as
   designs. Calibration measures the verifier on these labels, **not** the
   false acceptance rate on unlabeled generated designs.
3. `heldout` has no solutions or controls. Only these cases are authored.

Use the same lineage for siblings, derivatives, mirrors and parameter variants;
use a common family for related functions and interfaces. Neither grouping
may cross splits. The validator also blocks identical public tasks, cross-split
normalized briefs, repeated region definitions and matching region patterns
after removing names and dimensions. These conservative screens can collide
on unrelated tasks or miss paraphrases. Review groups manually; do not relabel
to evade a conflict. Closed fields and prose filters reject common accidental
solution uploads, not arbitrary hints in natural language. A complete **test
fixture only** is in `tests/test_benchmark.py`; never score it as unseen.

## Blindness, authorizations and evidence

Freeze pins the suite including hidden settings, controls and budgets, code
and prompt digests, directory identity, and adapter bytes or model and ledger
limits. Run recomputes the plan, checks the externally recorded digest and
claims the directory exclusively. No resume, repeat, or replacement attempts,
even on interruption. This guards against accidents, not privileged tampering,
host rollback or an operator freezing another copy. Keep a separate registry
of suite exposure and publish the original commitment with any results.

Each start receives only the public session view, with an empty program and
fresh feedback history. Submit closes that slot. **All authoring stops before
any private scoring**. Hidden values are added only then. Every varying axis
must pass wrong-setting substitution challenges: at every combination of
other settings, a material or void region must detect at least one direction
of each nominal-to-alternative swap. This intentionally excludes tasks whose
edits are witnessed only by other checks. A final pass also requires history
replay, private re-evaluation and indexing in an initially empty, suite-local
[corpus](corpus.md). Never feed that index back into exploration.

`cents:0` forbids network dispatch. To pre-register a paid evaluation only,
omit the adapter, set 2–8 turns, 120 seconds and a **suite-wide** cap up to
100 cents, sufficient for at least one full reservation. Freezing does not
authorize spending. Run additionally requires both `--send-public-design`
and `--approve-cents` equal to the frozen cap. The [paid pilot](session.md#paid-pilot)
text-only transport, rates and credential rules apply. Review rates and get
explicit approval before use. All attempts share one ledger. Charge uncertainty,
insufficient reserve or a transport error stops further dispatch. Consult the
ledger, not the last results checkpoint, after a crash. No account-wide guard.

## Reading results

The CLI prints aggregates only. Under the trial directory `run/results.json`
is a private checksummed checkpoint containing all scheduled slots, controls,
and final family breakdowns. Keep **everything** private, including STEPs:
evaluation histories include the expanded axes. `complete` means the run
finished and calibration agreed, not that designs passed. `halted` and
`calibration_failed` exit nonzero. Never report a partial run as complete.

* Rates include numerator and denominator; no denominator gives `null`. All
  scheduled slots count toward first-turn and final success, including invalid
  actions, timeouts, missing submissions and slots skipped after a halt.
  `first_attempt` scores the turn-one build even if later abandoned; no valid
  first build means no credit. `verified` requires an explicit final submit.
  `repair_success` counts final passes among definitively broken first builds;
  `recovered_after_first_failure` includes every nonpassing first slot in the
  denominator. Neither implies a particular tool caused the recovery.
* `family_balanced_verified_rate` first averages verification across all slots
  for each lineage within each family, then averages lineage rates within each
  family, then gives each family equal weight. Compare this to the raw attempt
  rate so a long series of related tasks does not dominate the result.
* `nominal`, `edit_grid`, `hidden_edit_grid` and `interface_preservation` are
  successive geometric checks on submissions, not release certificates. The
  latter three use all scheduled slots with varying settings, hidden edits, or
  protected windows respectively. A pass at one stage can still fail later.
* `milling_screen` uses all scheduled slots with a private
  [billet milling contract](milling.md). It counts submissions that passed
  the individual geometric checks and distinctness test over the entire
  grid, before substitution, edit locality and replay. It is not an isolated
  estimate of machinability or a qualification rate.
* `false_accept` and `false_reject` count explicit opposite verdicts over all
  negative and positive controls respectively. Inconclusive controls are shown
  separately and invalidate calibration rather than counting as correct.
* `architectures` and `topologies` count distinct dimension-free signatures
  among verified submissions. `duplicate_hits` counts verified submissions
  repeating a design ID or matching **any** earlier setting by exact STEP or
  aligned copy, divided by verified submissions. Order matters. Review and
  truncation counts expose incomplete screens. Neither distinct signatures nor
  geometric differences prove distinct functions or novelty.
* `micro_usd_per_verified` divides conservative settled usage, including failed
  calls, by verified submissions, not unique designs. Offline, unsettled or
  zero-success costs are `null`. Compute and engineering labor are excluded.