# First-pass scale screen

This is a balanced stress test of the authoring and CAD pipeline, not a random
sample of industrial work. Ten rounds each contain one new synthetic drawing
request from each family. Each request asks for the complete program, without
an example solution or a previous drawing. Dimensions change within a common
family template. Ten successful answers to one template would not establish
reliability on ten unrelated architectures.

## Unit of observation

One request, one response, one opportunity to pass. The plan, synthetic prompts,
edit challenges and acceptance code were frozen in `3c3cbed` before inference.
No automatic retries or paid corrections. Incomplete and invalid responses
remain in the denominator. Private ledgers retain receipt, digest and disposition;
only complete privacy-checked JSON can become a recipe. Never use raw prefixes
as programs. An uncertain reservation stops dispatch; do not restart the pilot.

| Family | What changes | Examples of independent STEP checks |
| --- | --- | --- |
| Drive | Ground pitch | Four-bar closure, swept box, signed output, annular stock, pin engagement, nominal radial headroom and midpoint sections |
| Bellcrank | Arm reach | Pin journals, linkage bores, shaped profile, stock and signed corner travel |
| Rotor | Vane count | Turned tracks, mount register, vane locations, open radial corridors |
| Caliper | Guide offset and stroke | Matched bores and pins, service window, engagement, swept translation |
| Panel | Rib count and span | Spar clearance, rib stations, contour samples, hole web and lightening area |
| Housing | Journal radius and bolt count | Sleeve dimensions, through walls, running fit, annular flange material and bolt tool access |

The cassette gate now requires nominal gaps of 0.19–0.21 mm. Independent
±0.015 mm radius errors give a worst-case gap change of ±0.03 mm by arithmetic.
This is not a rebuild at tolerance corners or a tolerance analysis of the whole
assembly. The midpoint of each moving plate must have a single transverse
section of area ≥12 mm² and centroidal second moment about Z ≥9 mm⁴. This
is a geometric screen, not a lower bound along the member or a strength test.

## Reading a run

`nominal_built` counts exported baseline products even if checks subsequently
reject them. `nominal` and `edit` are the separate pass counts. **Primary yield
is `both` / 60** for a complete run. An edited pass cannot rescue a bad nominal.
`stage_pairs` gives nominal/edit outcomes. `failure_cases` counts a given reason
at most once per submission; reasons can overlap. `schema`, `build` and `checks`
locate the first failed step of each setting, not necessarily its underlying
cause. A worker failure is not proof of an infeasible design. Inspect evidence
before attributing failures to the author. `distinct_recipes` compares JSON
digests, not geometric novelty. `products` and `histories` are workload counts.

Latency runs from input preflight through metered response settlement, excluding
CAD work. The p95 is nearest rank. Metered cost per paired pass includes failed
attempts, excludes local compute and is undefined if none pass. Inference runs
serially, not as a test of provider concurrency. The evaluator uses at most four
simultaneous settings per round. Offline CAD review and replay send no requests.

```sh
# Use an existing private campaign. First review creates new directories.
"$PYTHON" -B -m ops.scale_review "$CAMPAIGN"
# For a campaign already reviewed one round at a time, run only the replay.
"$PYTHON" -B -m ops.scale_review "$CAMPAIGN" --replay
# Summarize already scored rounds without rebuilding all products.
"$PYTHON" -B -m ops.scale_report "$CAMPAIGN"
```

`--round-index 0` through `--round-index 9` restricts either operation to one
settled round. Full replay verifies the ledger chain of request identities,
rebuilds exported products and checks the stored STEP files, histories, motion
evidence and review bytes. Unbuildable answers are re-evaluated in scratch
space. Summary data, private inference evidence and CAD packages stay outside
the repository. Passing does not establish flight safety, brake safety, torque
transfer, retention, load capacity, fatigue life, machinability or qualification.

## Diagnostic review (not scored)

The frozen rotor checker requires the literal member name `rotor`. The frozen
cartridge checker counts all intact inward axial walls, including any extra
lightening apertures. Both can reject plausible designs for reasons unrelated
to the performance of the requested interfaces. `ops.scale_report` investigates
these two rejection labels only. It rechecks a single rotor regardless of name
and distinguishes holes of other radii from the required housing bores. It
retains the tool, stock, registration and fit gates. This is not a general
validation of extra apertures. A `geometry_only` result neither modifies the
recipe nor changes the original verdict. `--rounds N` reports a partial prefix
without writing a final summary. Aggregation is not replay: check the independent
replay exit status before using the summary as reproduced evidence.

## Compiler experiment (not scored)

`ops.scale_derived` selects only original schema failures with string-valued
shared dimensions and passes the unchanged answers to the newer compiler at
both settings. It requires a new external output directory separate from the
campaign. Use `"$PYTHON" -B -m ops.scale_derived "$CAMPAIGN" "$STUDY"`.
Successful exports are rebuilt and byte-compared. This checks whether derived
dimensions remove a real compiler limitation, not whether the model followed
the original schema. `ops.scale_review` retains the literal-only boundary for
the frozen scores. Neither experiment sends corrections or repairs recipes.