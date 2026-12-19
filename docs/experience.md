# Synthetic experience contract

An episode is a rooted graph of interventions. One row records a directed edge: `parent state + action + experiment setup → child state + observations`. Two meshing setups applied to the same CAD are different experiments, not different solids. The first pilot uses depth one. Future edges can use previously measured children as parents.

| Field | Meaning | Visible before the edit? |
| --- | --- | --- |
| `schema`, `source`, `family`, `parent`, `child`, `group` | Recipe revision, AI provenance and join keys. Split on family; never train on IDs. | Metadata only |
| `state` | Original dimensions, authored features and intended use. Coordinates in mm. | Yes |
| `action` | Identity, translation or suppression of the tagged relief. | Yes |
| `setup` | Target size, algorithm, element order, thread count, seed, material in MPa, distributed resultant in N and support. | Yes |
| `geometry` | Measured child volume, area, topology. | No |
| `mesh` | Nodes, volume elements, quality tail and discretized volume. | No |
| `physics` | Compliance (N mm), displacement (mm), energy (N mm), equilibrium diagnostics. | No |
| `seconds` | Stage durations, not queue or cloud cost. | No |
| `status`, `error` | Furthest outcome and failure evidence. | No |

Missing results are null, not zero. A stage error is not automatically evidence of an unmeshable solid. Never infer a solver failure from a skipped solve. Capture raw evidence before deciding eligibility. Reject duplicate action IDs within a group, changed setups between siblings, nonfinite values and inconsistent ancestry. Preserve parallel actions even if the chosen action succeeded.

Compare compliance against the no-op **at the same resolution and load**. Cross-resolution disagreement is evidence of sensitivity, not a rigorous error bar. Count, solver response, material change and mesh quality are separate targets. Store the observed winner only as a derived evaluation, never an input.

For expansion: keep generation prompt/version, construction DAG, protected semantic references, operation parameters and correspondence, tool versions, attempt IDs, resource limits, censored times, failure stage and reason, artifact hashes, selection probability, and a replay command. Distinguish proposed, filtered, skipped for budget, kernel refusal, invalid result, mesh failure, resource exhaustion, solver nonconvergence and infrastructure failure. A run ledger must record a planned action before launching its worker so a process crash is not silently discarded.