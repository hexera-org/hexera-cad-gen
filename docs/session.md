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
* `inspect` remeasures the current program.
* `restore` with `turn` remeasures an earlier build/edit, defaulting to nominal
  values. Feedback lists restorable turns and summarizes six recent attempts.
  Source indices in diagnostics and expansion maps are zero-based; turns start at 1.
* `submit` alone freezes the current design and ends the adapter loop. No
  private verdict returns to the agent. A fresh worker checks each assignment
  until failure, including distinct measurement signatures. Only a pass writes
  the top-level nominal model.step. This is not a cad-verify package.

All actions except `submit` take optional `values` (complete assignment,
defaults to nominal), `regions` (up to 16 self-chosen gauges) and `faces`
(query object). Observations include STEP facts, volume changes in expanded
order, ineffective indices and gauge violations. `source_indices[i]` identifies
the source feature responsible for expanded operation `i`. Invalid actions
cost a turn and preserve the previous program. A valid build or edit that
fails geometry checks is still editable and restorable.

Standalone probe input uses `program`, `bounds`, optional `values`, `faces` and `regions`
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

## Session feature language (`data-gen/features/2`)

Use a literal, `$name`, or an `=` formula for shape coordinates and dimensions.
Inside a formula use plain names, parentheses, unary minus, `+ - * /`, and
`sin` or `cos` of degrees. Use compact division like `=diameter/2` to avoid
path-like strings. Each formula is capped at 128 characters and 48 syntax nodes;
intermediates must stay within ±10000. No executable Python, attribute lookup,
imports, indexing or arbitrary function calls.

`repeat` expands one feature in order. Use a positive JSON integer or a
reference like `$count` to an integer parameter, not a formula. Within a
repeated feature `idx` starts at zero; avoid naming a parameter `idx`.
The program is limited to 64 operations after expansion. Repeated IDs
gain `_0`, `_1`, etc.; expanded names must remain unique within 48 characters.
Use the original ID for edits. An executable `cad-probe` input:

```json
{"bounds":[-40,-40,0,40,40,8],"values":{"count":6,"pitch":50,"diameter":4},"program":[
  {"id":"disk","op":"add","shape":["z",0,0,0,8,40]},
  {"id":"ports","op":"cut","repeat":"$count","shape":["z","=pitch/2*cos(360/count*idx)","=pitch/2*sin(360/count*idx)",-1,10,"=diameter/2"]}
],"faces":{"kind":"Cylinder","near":[25,0,4],"within":0.01}}
```

Preview and private regions also accept `repeat`. Each region has its own
`idx`, shared by its shape and any `except` shapes. Limits after expansion:
16 preview gauges, 64 private gauges. For example, use this region to check
every through hole in the example, going clockwise from positive X:

```json
{"id":"pin","expect":"void","repeat":"$count","shape":["z","=0.5*pitch*sin(90+idx/count*360)","=0.5*pitch*cos(90+idx/count*360)",0,8,"=0.5*diameter"]}
```

Checks report `region:pin_0`, `region:pin_1`, etc. Private patterns use the
task values, not candidate feature locations. Checking one position can miss
distortion elsewhere. Void gauges alone cannot rule out oversized or extra
holes; specify required material and topology where appropriate.

All measurement actions accept `faces:{}` or filters as above. Centroid distance
is not point-to-face distance. Results from the reimported STEP include area,
surface centroid and OCC bounding boxes (not precise support limits). Use
`offset` for pages of 12. Queries are read-only and recomputed each build;
no stable topology IDs or construction references are implied. Source formulas
survive in submission.json; each case records literal expanded worker inputs.
The older catalog and fixed-brief authoring dialects are unchanged.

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