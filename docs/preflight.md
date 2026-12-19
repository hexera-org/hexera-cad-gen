# Forge V6: offline pilot rehearsal

For the newer shared-account simulator, corrected control diversity screen and unconditional benchmark, see [V7](rehearsal.md). The V6 byte-meter CLI remains a separate regression harness.

**No live inference or paid authorization.** All examples are original AI-authored constructions and synthetic measurements. No external parts, production code or inherited labels. Use the environment from the README. Run from the checkout root. Linux needs working user, mount, PID and network namespaces, `/usr/bin/bwrap`, `/usr/bin/prlimit`, merged `/usr` libraries and the dynamic linker cache. There is no unrestricted fallback.

## Rehearse and resume

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -B -m unittest test_isolation test_ledger test_invariants
python -B examples/studio_replay.py setup artifacts/replay6
python -B -m forge.studio artifacts/session6 artifacts/replay6/brief.json artifacts/replay6/config.json --workers 4
python -B -m forge.studio artifacts/session6 artifacts/replay6/brief.json artifacts/replay6/config.json --workers 4 --resume
```

The setup writes `roles` (each identity and absolute executable argv) and `limits` (positive integer calls, tokens, micro_usd, input_rate, output_rate, max_output). The three offline scripts each receive only their role fixture plus their JSON message. One bad proposal, one repair: four calls in total. The CLI uses a fresh private run directory, an exclusive writer lock and an atomic, file- and directory-synced ledger. The `execution` in `report.json` locates the completed evidence, including `challenged.json` for successful designs. `qualified` is CAD-only.

**Accounting is synthetic.** One input/output byte is one simulated token; rates are integer micro-USD per such unit, not provider prices. Before each dispatch reserve the complete serialized input and maximum allowed response (at most 64 KiB). A valid reply settles to actual bytes. Loss of the process, missing/oversized output or malformed JSON leaves the full reservation charged. Resume refuses an uncertain call unless explicitly given `--retry-unknown`, which must fit a second reservation. Do not use this to bypass a provider reconciliation. A rejected but valid JSON proposal is still a settled call. A worker failure does not spend an author repair.

Resume in the same directory with identical configuration, code and fixtures. The ledger binds the brief, invariants, adapter file hashes, role identities, worker count, rounds and limits. Recovery replays settled responses by ordered request digest, reruns local CAD work in a new execution directory, and preserves interrupted evidence. Completed retries verify the evidence digest without dispatching. Do not edit the ledger or budget; checksums detect accidental corruption, not a malicious operator. Budgets are per run, not a global account limit. Legacy author/adversary tools and in-process test callbacks are not metered pilot entry points.

**Trust boundary.** Operator-owned adapter executables, their explicitly passed absolute file arguments, runtime trees and the Forge checkout must be trusted and free of secrets. Never pass a credential in argv, fixtures, the brief or a runtime directory. Workers get a minimal environment, private namespaces, temporary storage, read-only runtimes and one writable working directory. Kernel workers additionally see Forge source modules, not the checkout's data or contracts. Limits include wall time, CPU, open files, address space and individual file size, not aggregate disk or process-tree quotas. This is not a hostile-code VM. Model replies remain data; no model-written Python executes. Never mount private grading files in adapters.

## Engineering checks

The legacy regression deliberately omits topology and shortens the guide's clearance fixture. A blocked construction then passes seven positive STEP round trips and the grader catches both remaining mutants. All 144 nominal membership checks agree: they measure program/STEP agreement, not intent. Checking the full path measures 25% obstruction. The current guide requires the full 3 mm radius, not the old 2.95 mm gauge.

Before introducing a studio family, an operator must freeze a separate JSON policy in `invariants/` with `brief_sha256` (`designs.key` over family, brief and parameter grid), bounds, topology, required openings if applicable, functional and parameter fixtures. No construction or outcomes belong there. The requirements adapter sees these public minimums and can add tests, not remove or narrow them. This tests compliance with the explicit contract, not independent discovery of engineering intent from prose. V6 policies were authored in this project, not reviewed by a third party.

Compare resolved fixture trajectories on the complete grid, including scope, expectation and exclusions. Names and exclusion ordering are immaterial. Mandatory forms must match; not every equivalent construction is accepted. In a separate process OCC intersects effective fixtures after exclusions and void clipping. Reject empty, contradictory or duplicate fixtures (relative overlap tolerance 1e-7 of the smaller volume). Challenges need a control and at least two distinct mandatory functional targets. Legacy pre-studio replay is restricted to the original brief and functional core. Low-level `attempt` and `summarize` alone are **not** contract qualification. Existing archives keep their original rules.

## Development evidence and reproduction

The [four new studies](../pilot) are a ribbed axle saddle, twin-port rotor, eccentric bleed coupon and two-circuit return line. Near-breakout and narrow passage features were deliberately searched for after observing the earlier data. These are stress cases, not a prevalence sample or a blind test. The rotor and bleed coupon share circular stock, and the return line and axle share horizontal cylinder motifs. Treat those pairs as related when designing future splits. The eight parent IDs are not eight independently sourced design populations. Do not pool V5 with V6: many siblings are repeated.

| Requested size | CAD-approved measured | Local review | Approved generation errors | Approved audit errors |
| --- | ---: | ---: | ---: | ---: |
| 3 mm | 61 | 34 | 2 | 0 |
| 6 mm | 58 | 43 | 3 | 2 |
| 15 mm | 56 | 37 | 7 | 0 |

Each resolution covers 63 positives and 21 deliberate CAD faults. All positives passed CAD and all faults failed their targets. Across all 252 attempts, 230 meshes completed audit, 18 failed generation and four failed audit. [Verified diagnostics](../data/diagnostics-v6.json) separate CAD-approved and rejected experiments. Generation failures include segment/facet intersections on the bleed coupon and overlapping facets on the return line. Orphan-node audit failures are not generation failures. Missing local labels remain null. The [transition export](../data/transitions-v6) has 84 child graphs at three sizes; V6 names the study, not a change to archive schema 5.

The [V5 post-hoc rule](../data/decisions-v5.json) flags oblique/tapered cuts, accepts non-round cuts and otherwise thresholds largest radius at 3.3 mm for size 6 or 2.5 mm elsewhere. It matches 96/96 measured approved V5 local labels and 130/175 in [V6](../data/decisions-v6.json). A single DSL threshold fitted without each test family gets 110/175. Neither proves a graph is needed. Five families have both local verdicts within a size. Nine family-size groups have both screened and unscreened CAD-approved actions. Among those nine, the largest-radius rule picks a screened action five times; maximizing the worst projected clearance does so seven times. Both use an edit digest for ties; counts of feasible ties are reported. A null excess means the chosen action was not screened, not zero regret. These are conditional development diagnostics, not an end-to-end model evaluation.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
for h in 3 6 15; do
  python -B -m forge.run "artifacts/measure-$h" studio/*.json pilot/*.json --workers 4 --mesh-mm "$h" --research || test -s "artifacts/measure-$h/summary.json" || exit 1
  python -B -m forge.archive "artifacts/measure-$h" "artifacts/measure-$h.zip" || exit 1
done
python -B -m forge.diagnostics data/forge-v6-3.zip data/forge-v6-6.zip data/forge-v6-15.zip
python -B -m forge.decisions data/forge-v6-3.zip data/forge-v6-6.zip data/forge-v6-15.zip
python -B -m forge.transitions artifacts/export6 data/forge-v6-3.zip data/forge-v6-6.zip data/forge-v6-15.zip --workers 4
diff -qr data/transitions-v6 artifacts/export6
```

Meshed campaigns return nonzero when review is required; always inspect the summary. Repeat export from the same archives is byte-identical here. Fresh measurements have new clocks, STEP headers and possibly numerical variation.

## Acceptance and blind evaluation

1. Development coverage only: at least four families with both local labels at fixed size, two families with CAD-approved generation errors, and three families offering both screened and unscreened approved actions at fixed size. `forge.decisions` reports each check. This is not a generalization result.
2. Before requesting credentials require green full tests, reproducible archive export, no hidden-file or credential leakage and no unexplained debits in the rehearsal. **Still required:** a separately restricted provider broker, verified provider token counts and billing bounds, no implicit retries, aggregate provider limit, reconciliation of ambiguous calls, and outage tests against a provider-compatible simulator. The offline byte meter cannot authorize payment.
3. Before any blind run, a different reviewer freezes at least four previously unseen parent groups, reference checks, valid alternatives and private faults. Group related recipes, stock derivatives, equivalent solids, siblings and all resolutions together. Commit hashes, split, model and baselines, seeds, budget and thresholds before results. Exclude all published families and adaptive search findings. The reviewer alone holds private artifacts. Do not expose child graph, labels, lineage, IDs, ordering or grader metadata to predictors. Randomize candidate order. No holdout feedback or re-tuning; changes require a fresh holdout.
4. Require all positive controls accepted, all private faults detected at their intended checks, and zero unverified observations counted as successes. Score generation failure separately from audit failure, conditional local verdicts and screened top-one choice. Report every attempted action, abstentions, ties, per-parent counts, and excess elements only for feasible choices. Compare to constant, size, largest bore and minimum-clearance policies, and a DSL-only fitted baseline. Require at least 10 percentage points higher macro parent top-one feasibility than the strongest baseline without greater median feasible excess elements before expanding; inconclusive or missing comparisons block expansion. No physics labels from this study. The earlier ambiguous refinement results remain excluded pending independent convergence evidence.