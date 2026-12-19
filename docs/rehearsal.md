# Forge V7: rehearsal, not authorization

V7 tests bookkeeping and prediction on local fixtures and original AI-authored data. No external CAD, customer jobs, production code, real API keys or provider calls. The [V6 environment and trust assumptions](preflight.md) still apply. Use Python 3.11 with the pinned dependencies on Linux. Use new directories, not old ledgers. All commands run from the repository root.

## Offline account

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -B examples/studio_replay.py setup artifacts/fixtures7
python -B -m forge.rehearse init artifacts/account7 examples/account.json
python -B -m forge.rehearse run artifacts/account7 artifacts/fixtures7 artifacts/trial7
python -B -m forge.rehearse run artifacts/account7 artifacts/fixtures7 artifacts/trial7 --resume
python -B -m forge.rehearse status artifacts/account7
python -B -m forge.rehearse reconcile artifacts/account7
```

`forge.rehearse` does not execute the commands in the fixture config. The fixed local simulator returns one deliberately incorrect guide and a repair. The broker is invoked in a separate namespace with no external network, stripped environment, only selected Python files, one role fixture and the private account directory. The simulator-only canary is generated inside the broker and never passed to the CAD kernel. The simulator and the broker share a trusted process. This tests the software boundary, not separate host identities or real provider authentication. No user-supplied keys or network endpoints are accepted. Keep accounts outside shared runtime/source paths, excluded from version control and separate from run and role directories.

The account book is authoritative across **all runs using that account**. The run ledger pins the code, contract, model, rate policy, fixture digests, run ID and completed evidence; its legacy `calls` list is unused in this mode. The broker counts tokens over the canonical JSON text with a synthetic vocabulary of word runs and single punctuation marks. These are neither vendor tokens nor prices. Rates in the example are integer simulated micro-USD per token. Unlike the old byte meter, the broker requires a matching provider-style completion ID, model, status, output, input/output counts and total. Compare the stored simulator receipt before releasing unused capacity. A valid bill and invalid model answer do not cancel one another.

Under a process lock, reserve one call, the full input and the maximum output against both run and account caps before invoking the simulator. Receipts and the book are separately persisted by atomic replacement and fsync. Replay of the same run/position returns the same receipt without another invocation. A different role, input, fixture, plan or limit is not a retry. Any outstanding reservation stops dispatch across the account. `reconcile` checks the complete receipt inventory and settles acknowledged calls after interruption. No receipt means no refund and no automatic retry. Preserve the directory for investigation. Never recreate a real account to bypass a limit. Local checksums do not protect against coordinated alteration by the host operator.

Tests cover contention for a last call, duplicate concurrent requests, lost acknowledgements, absent or changed receipts, incorrect token totals and types, conflicting requests, interrupted CAD workers and resumed evidence. The example permits two four-call rehearsals; a third is denied. Scope is a small serial account, not a distributed quota service. A live broker would still need independent credentials, a pinned real tokenizer and billing contract, provider-side caps, transport-specific timeout and failure tests and authoritative reconciliation. Do not supply credentials to this build.

## Qualification and evaluation

A control created by extending a cutter past the stock reproduced the nominal STEP measurements but previously qualified on its own. The campaign now requires at least one passing control with measurements distinct from every passing parameter case. Equivalent controls are still useful as additional consistency checks. Duplicate single-body fault measurements block qualification. The comparison uses rounded mass properties, area and bounds, not proof of geometric equivalence. The historical V4 clevis and flange each contain an equivalent tool-length control plus a distinct control. No such measured collision was found in the V5 or V6 archives.

```sh
python -B -m forge.ranking data/transitions-v6 > artifacts/ranking7.json
cmp artifacts/ranking7.json data/ranking-v7.json
```

The [protocol](../data/protocol-v7.json) was committed before V7 scoring. The existing V6 outcomes were already known: **not a blind test**. Pin the manifest and all three transition tables. Keep every action (including 63 CAD failures), all mesh failures and groups without a feasible choice. Six development splits hold related horizontal designs together and the two disc studies together. All siblings and resolutions remain in their fold. No selection by actual CAD acceptance, child graph or failure labels. The earlier V6 score was conditional on known CAD approval and the existence of both screened and unscreened alternatives.

The learned policies use training-only standardization and multi-output ridge regression with fixed penalty 10. Targets: screened outcome, CAD rejection, generation error and audit error. Score raw screening predictions for ranking, clip to [0,1] only for squared probability error. These are uncalibrated experimental scores. DSL features use proposed round cuts, clearance, size and edit counts. The incidence and proximity variants add pooled parent features and interactions with the action. This is not a graph neural network. Parent-only scores must tie all siblings. Ties are broken by a fixed digest of the seed and edit; order is never a feature.

| Policy | Screened first / 24 | Screened in top three / 24 |
| --- | ---: | ---: |
| Keep / parent only / constant | 3 | 8 |
| Largest bore | 6 | 12 |
| Projected clearance | 7 | 12 |
| DSL ridge | 10 | 11 |
| DSL + incidence | 10 | 12 |
| DSL + proximity | 7 | 11 |
| DSL + both | 7 | 10 |

The [report](../data/ranking-v7.json) counts attempts through first success or exhaustion, distinguishes mesh failures from CAD rejections and leaves element regret null for unscreened choices. Only 12 groups have any screened action. Even an oracle gains just 8.33 percentage points over the DSL baseline; the 10-point preflight margin cannot be reached on this cohort. The combined model trails by 12.5 points. Do not lower the criterion, discard impossible groups, infer runtime savings or promote a model from these results. New independently authored groups and a reviewer-held blind test are required.

## Structural checks and six-level replay

Duplicating one triangle instead of applying load to its equal-area neighbor changed unit-cube compliance from 0.10000 to 0.12144 N mm while equilibrium and end-area checks passed. The solver now compares the clamped and loaded triangle sets to the actual tetrahedral boundary, rejects duplicate elements, checks moment balance and verifies compliance against twice the strain energy. Tests also compare a skew solid under affine displacement to the analytic isotropic energy and check rigid motion. The normalized moment residual uses the nodal centroid as origin and the product of force norm and bounding-box diagonal as scale. The threshold is 1e-7, like force balance. These checks verify discrete mechanics, not convergence.

```sh
python -B -m forge.refinement artifacts/structural7 --extended
python -B -m unittest test_generate test_diagnostics
```

The [108 measured solves](../data/physics-v7.jsonl) use the six original loaded designs only. The first three levels reproduce the earlier [three-level screen](../data/refinement-v4.json); the remaining sizes are 1.2, 1.0 and 0.85 mm. The [six-level assessment](../data/refinement-v7.json) preserves both three-level windows and reports the full range. All 108 solved; the largest relative moment imbalance was below 1.6e-11. Six of twelve comparisons remain ambiguous across all six levels. Three change sign, including the rail translation which did not reverse at the original three levels. Do not turn `stable_screen` into a validated continuum label. These are not physics observations for V6 parts.

The lowest observed minimum SICN was 0.000187 for rail suppression at 1.5 mm. The rib control at 2 mm also had a low minimum (0.0204). Both are retained as sensitivity evidence, not certified mesh quality. The residual alone does not establish reliable response. No claim of solver independence is made for these repeated solves.