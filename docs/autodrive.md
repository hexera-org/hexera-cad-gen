# Model-authored control drive competition

Two independent synthetic prompts asked for an eight-part aileron drive
cassette. The input shaft and horn hole represent the boundary with the
external servo and control surface. No STEP files, previous designs or
component programs were supplied. The brief **did** restrict topology to
the [four-bar solver](fourbar.md), name the four plate roles and require four
separate plain pins. The model chose the moving axes, dimensions, stacking,
feature programs, shaft groups, gauges and output vertex. Both submissions
used open parallelograms. These are different drawings, not independent
discoveries of different mechanism families.

## Frozen checks and comparison

`ops.autodrive_pilot.plan()` binds the request digests, external requirements,
ranking rule and stage limits before dispatch. One prompt emphasized minimum
moving volume; one emphasized play and transmission. No implicit dispatch or
automatic retry. Only synthetic payloads use the existing metered transport.
The correction entry point requires separate explicit invocation using the
same campaign cap, a settled first round and the reviewed report digest. It
only accepts a shorter arm dimension for the identified failed case. The
repair scope and prompt were operator-selected; the replacement value came
from the model. No edit to the passing case or new construction program is
permitted. Replaying either round never sends a request.

The first-round failures remain in `initial`; `revised` rebuilds both designs
at both 120 and 132 mm pitch. Require a signed 22–29° output at each ±25°
input stop, no reversal, at least 45° acute transmission angles, at least
0.1 mm swept separation, 4 mm engagement, 0.16–0.24 mm radial running gap,
0.5 mm axial protrusion, and 2 mm of radial material around each required
opening. The checker measures the required bores on the imported plates and
subtracts the actual material from full-thickness annular gauges. It checks
neutral and stop fits as well as the solver's continuous coverage. Fixed
relative poses within each rigid group need only static fit measurements.

Installation clearance is **not** just a check at the endpoints: transform
all corners of the neutral member boxes and bound their travel between the
512 cell midpoints and each cell edge using the four-bar rate bounds. This
deliberately includes empty box corners. A negative conservative margin alone
is not evidence of physical interference. A separate analytical diagnostic
enumerates the rocker corner extrema on its monotone angular stroke.

Rank only complete passes. At each pitch add non-ground volume (mm³) to
10,000 times the sum of four isolated joint play proxies in degrees. For
each pin the proxy is `4 asin((gap1 + gap2)/(2 r))`, converted to degrees;
`r` is AB at A and B, CD at C and D. Minimize the larger score of the two
pitches, then break ties by submission index. This is a weighting choice,
not loaded backlash, a global optimum, or a material mass measurement.

| Submission | Arm | Moving volume at 132 mm | Sum of proxies | Worst score |
| --- | ---: | ---: | ---: | ---: |
| Material priority | 32 mm | 2,397.20 mm³ | 4.584° | 48,234.02 |
| Play priority, first round | 48 mm | 4,307.26 mm³ | 3.056° | Not eligible |
| Play priority, corrected | 38.3 mm | 4,074.46 mm³ | 3.830° | 42,371.49 |

The 48 mm design cleared its neighbors but its horn box exceeded the bay by
3.836 mm. The correction leaves 0.263 mm analytically, versus 0.240 mm proved
by the generic conservative check. The 0.25 mm extra margin requested during
repair is achieved by the exact box calculation, not by the coarse bound.

## Post-ranking diagnostics

At midspan the transverse sections of the lever, rod and horn have areas 4
and 12 mm² respectively for the two designs. Their centroidal second moments
about Z are 0.333 and 9 mm⁴. These are local geometric properties, not a
prediction of deflection, buckling or strength. Both designs chose a nominal
0.16 mm radial gap, at the tight limit with **no tolerance allowance**.

`ops.autodrive_fits` applies explicit engineering overrides to the reviewed
winner **outside the ranking**. Nominal pin and bore radii are 2.52 and
2.72 mm; bosses use 4.80 mm radius. Build nominal and all four independent
±0.015 mm pin/bore radius corners at each pitch. Each radius edit is shared
across its feature family. This is not independent variation of every pin,
hole position, alignment, or axial dimension. It is not manufacturing or
flight qualification. Retention, fasteners, actuator torque coupling,
physical loading and serviceability remain outside this study.

With private campaign evidence, reproduce offline from a configured checkout:

```sh
"$PYTHON" -B -m ops.autodrive_review "$CAMPAIGN" --replay
"$PYTHON" -B -m ops.autodrive_review "$CAMPAIGN" --corrected --replay
"$PYTHON" -B -m ops.autodrive_audit "$CAMPAIGN" --replay
"$PYTHON" -B -m ops.autodrive_fits "$CAMPAIGN" --replay
```

For a standalone exported design, use `./data-gen cad-product NEW_DIRECTORY
RECIPE.json --dimensions CHANGES.json` without any inference evidence.