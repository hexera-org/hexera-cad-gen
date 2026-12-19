# Forge V8 — engineering labels before paid inference

**Offline development only.** Do not provide credentials. This is neither a live provider test nor evidence that generated CAD is fit for manufacture. The V7 protocol, ledgers and negative benchmark are unchanged. The eight development families are still related to their hand-specified gauges and are not a blind evaluation.

## Measurement and decision

* A void fails on any positive-volume intersection of the imported STEP body with the gauge inside the declared envelope. A material gauge fails if subtracting the body leaves a solid. This avoids volume dilution and subtracting nearly equal masses. Relative occupancy is descriptive only. Unmeasurable gauges, invalid masses or analytical disagreement cannot earn approval. Boolean failure and sub-kernel features remain risks. This is not a general minimum-wall algorithm: only specified volumes are checked.
* The shoe requires the full 3 mm floor, not 2.99 mm. The guide sliver reaches the centreline even though its occupancy is under one part per million. Tests cover the sliver, a broad 2.991 mm cut, a small nick, the entirely absent 0.168 mm³ rim patch, two competing public specifications and a removed cable witness. All use disposable evidence from original programs.
* Local mesh evidence includes tetrahedral projections for clear bores, surface and cell samples, and a reverse check. A connected open material or void gauge is classified using a seed and a boundary-crossing test. Supported reverse cases include boxes, rotated boxes, certain strictly interior convex exclusions, axial cylinders and axial rings. Unsupported shapes or work limits cannot clear the mesh. A known problem takes precedence over unknown coverage for review. A missing measurement is not zero. `no_witness` alone no longer suffices.
* Distinguish functional limits (the gauge itself), numerical contact (1e-7 mm on the linear mesh), the independent analytical membership exclusion band (1e-5 mm) and experimental global review thresholds (1% volume and 0.5% centroid displacement relative to the bounding diagonal). These are not manufacturing allowances or physics error bounds. CAD-only dimensional gauges are not mesh clearance requirements.
* Schema 6 exports resolved public regions and mesh scope in order, with physical observations separately aligned in `measurements.regions`. Grader targets, case names and observations are not input features. The number of active requirements can still correlate with intervention type: parameter studies and deliberate edits have different tasks. Test that shortcut before drawing model conclusions. No change to frozen V7 features or scores.

## Archive boundary

The publication and read paths require a fresh isolated reconstruction of current evidence, not just consistent checksums and summaries. Match regenerated STEP bytes except for the export timestamp, exact MSH bytes, and reloaded measurements including local witnesses, coverage and overlap. Timing is checked for stage membership, type, finiteness and sign; it cannot be authenticated by replay. An interrupted mesh with a CAD checkpoint gets CAD-only replay. A worker loss with no evidence remains censored. The same kernel and implementation are used; this detects edited records, **not** common-mode bugs. Differences in native meshing are a reason to quarantine, not to select a favourable replay. Old archive schemas cannot be republished. Only byte-pinned historical mesh ZIPs are readable for legacy comparisons.

## Offline results and reproduction

At 3, 6 and 15 mm, 84 cases each: 63 positive CAD cases passed and all 21 intended faults failed their targets per size. Of 252 attempts, 230 meshes completed audit, 18 failed generation and four failed audit. These stage totals are distinct from the mutually exclusive policy outcomes below; research mode also attempts CAD rejects.

| Mesh setting | Screened | Review | CAD rejected | Unverified |
| --- | ---: | ---: | ---: | ---: |
| 3 mm | 25 | 36 | 21 | 2 |
| 6 mm | 15 | 43 | 21 | 5 |
| 15 mm | 14 | 42 | 21 | 7 |

Two 15 mm rotor band crossings were missed by the sampled screen; global review already blocked both. Do not treat repeat resolution measurements as new independent designs. The dry-run archives and exports stay outside the training corpus. From the repository root with the pinned environment active:

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d)
for h in 3 6 15; do
  python -B -m forge.run "$work/run-$h" studio/*.json pilot/*.json --workers 4 --research --mesh-mm "$h" || test -s "$work/run-$h/summary.json" || exit 1
  python -B -m forge.archive "$work/run-$h" "$work/run-$h.zip" || exit 1
done
python -B -m forge.transitions "$work/export" "$work/run-3.zip" "$work/run-6.zip" "$work/run-15.zip"
```

## OpenAI Responses rehearsal, not a transport

```bash
work=$(mktemp -d)
python -B examples/studio_replay.py setup "$work/fixtures"
python -B -m forge.rehearse init "$work/account" examples/account.json --responses
python -B -m forge.rehearse run "$work/account" "$work/fixtures" "$work/run"
python -B -m forge.rehearse run "$work/account" "$work/fixtures" "$work/run" --resume
python -B -m forge.rehearse pause "$work/account"
python -B -m forge.rehearse status "$work/account"
```

This mode builds Responses-style strict JSON schemas for requirements, program and edits; it requests no tools, streaming or storage. The sandbox still executes **only** local scripts. The scripted guide has one wrong proposal and one repair; four simulated calls including requirements and challenger. Resume adds no calls. Reject incomplete answers, refusals, tool calls, malformed JSON and unexpected schemas. A valid simulated bill is recorded before parsing; reasoning and cached tokens are subsets, not extra tokens. Unknown bills keep their reservations. The tokenizer, response IDs, rates and receipt store are synthetic. No claim of HTTP interoperability, provider acceptance, token equivalence or actual cost.

`pause` stops new dispatches after the lock is acquired; it cannot revoke in-flight work. Use `reconcile` before `unpause` if a reservation remains. Device/inode binding rejects ordinary copied accounts, not in-place restores, coordinated changes or a second authority. Old unbound simulator directories fail closed; preserve them for historical inspection. Never use the example limits as a live tariff.

Before a supervised one-request canary: require a separate authoritative spending service, a pinned model and conservative token/price bound, restricted dedicated project and verified provider limits with overshoot headroom, no implicit retries, fault-tested transport and unknown-debit recovery. Review the provider's Structured Outputs, Responses and spend limits documentation at that point. Keep any canary output quarantined. Before scale: independent blind designs, transformation/mesher replicates, shared-mesh convergence, independent physics checks and verified cost per usable trajectory. No credentials belong in this tree.