# Reference-free design sessions

Run from the checkout with the normal offline environment:

```sh
./data-gen cad-session /private/task.json /private/fresh-run --author local-v1 --turns 10 --command /usr/bin/python3 /opt/agent/adapter.py
./data-gen cad-probe /private/probe.json
```

Supply your own trusted offline adapter. The task is operator-authored JSON:

```json
{"schema":"data-gen/task/1","public":{"brief":"30 by 20 plate, 6 thick, centered through hole with editable radius in mm.","bounds":[0,0,0,30,20,6],"parameters":{"radius":[2,3]}},"private":{"regions":[{"id":"through","expect":"void","shape":["z",15,10,0,6,"$radius"]},{"id":"rim","expect":"material","shape":["ring_z",15,10,0,6,"$radius",6]}]}}
```

Bounds are exact. First values are nominal. Up to 6 axes, 8 values each,
64 combinations total. Private regions are required; optional topology,
openings, rectangular_pocket and coaxial_taper use the existing inspector.
No solution program, family label or required feature IDs are supplied.

Each call starts a fresh sandbox with a JSON request on stdin: instructions
including primitive syntax, brief, parameters, spec (bounds only), previous
program and feedback including calls_remaining. Emit one JSON object on stdout:

* `build` with `program` replaces the current program. Use unique IDs.
* `edit` with `steps` replaces matching IDs in place and appends new IDs.
* `inspect` remeasures the current program. All three actions take optional
  `values` (complete assignment, defaults to nominal) and `regions` (up to 16
  self-chosen gauges). Observations include STEP facts, volume changes in
  program order, ineffective indices and gauge violations. A failed measurement
  can be edited. Invalid actions cost a turn and preserve the previous program.
* `submit` alone freezes the current design and ends the adapter loop. No
  private verdict returns to the agent. A fresh worker checks each assignment
  until failure, including distinct measurement signatures. Only a pass writes
  the top-level nominal model.step. This is not a cad-verify package.

Standalone probe input uses `program`, `bounds`, optional `values` and `regions`
as above, without `tool`. Read the JSON status, not just the process exit code.

Each session costs 2–24 calls maximum (120 seconds per adapter, 30 per CAD
case). Session failures exit nonzero. Keep the entire run private: task,
requests, actions, observations, submission, worker reports and result.json
include evaluation data. Count incomplete, exhausted and failed trials too.
Only mount trusted adapter dependencies (absolute file arguments are mounted
read-only); keep private data outside runtime trees and never embed it in argv.
The adapter must not share secrets or prior evaluations across trials. The
task digest is not authentication. Tests are only as good as the supplied
requirements; passing is not evidence of novelty, generalization or production
qualification. The Python callback used by tests is trusted, not a sandbox.

## Paid pilot

Only `cad-openai TASK NEW_DIRECTORY --turns 6 --approve-cents 50 --send-public-design`
opts into one online design session. Keep both paths outside the repository.
The trusted host reads OPENAI_API_KEY from the parent directory's .env, not
from shell arguments. It sends OpenAI the public brief, dimensions, generated
program and preview observations as text with store=false. No STEP files,
private fixtures or final evaluation results are included. Use only approved
nonconfidential tasks. Geometry workers remain network isolated.

This is a per-invocation local token-cost guard, not an account limit. The
fixed GPT-5.4 mini snapshot uses default tier. Recheck rates before use:
the ledger budgets 1 and 5 micro-USD per input and output token respectively.
Each call requires 420,480 micro-USD remaining (400k context plus 4096 output
tokens); lower budgets cannot dispatch. Settled calls use reported usage at
those conservative rates. No retries or resume. On an uncertain charge retain
the ledger and reconcile manually before another run. The design subdirectory
contains the private session. Never publish this directory or the ledger.