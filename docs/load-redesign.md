# Model-authored arm redesign

This separate experiment uses two of the original [scale](scale.md) drives:
05 and 08 passed geometry but missed the 100 N [load screen](drive-loads.md).
The original CAD and scores are immutable. This is a targeted repair experiment,
not a blind benchmark or eight new assembly designs.

## What the model controls

Four independent prompts per drive request a uniform web, a taper, a simple
profile with margin, or an open choice within the same design space. A prompt
contains only reviewed synthetic dimensions, measured arm stresses and moving
masses at both mounting pitches, the approximate stress law and the objective.
No reference solution, alternate candidate, private file or numerical width
recommendation is supplied. Requests and gates were frozen in `42b4c45`.

The response is a list of two to eight `[y, full_width]` stations. The compiler
mirrors and linearly connects them into a centered polygon. It replaces the
first additive web primitive of the lever and horn only. Both use the same
profile, offset by the ground pitch. Original bores, bosses, output tab, rod,
base, four pins and motion program are retained. `web_width` in the source
dimensions still describes the original width, including unchanged features;
the two revised profile outlines use the submitted stations directly. Only
the two specified mounting pitch configurations are tested.

## Acceptance and ranking

* Require endpoints at the two pivots, increasing stations spaced at least
  2 mm apart, a 0.1 mm grid and no redundant collinear turns. Each width
  must be between the original width and 7 mm. No substitution or rounding.
* Rebuild each pitch independently. Require the original product, journal,
  packaging and continuous motion gates, including the midpoint section
  checks. Compare both changed STEP solids by Boolean difference: no removed
  material, at least 0.01 mm³ added to each, and unchanged protected members.
* Repeat the 65-cut, 401-angle load checks at both 6 and 5.5 mm end exclusions.
  Require both directions of the 120 N tangential load under the original
  1.5 demand factor. Check the stop-angle solution independently. Compare
  measured web widths and centroid offsets with the submitted geometry.
* Between 5.5 mm and `arm − 5.5` mm, also evaluate the simplified peak web
  stress at each interval endpoint and every interior stationary point. With
  `w = m*y + b`, `L = arm` and `t = tan(25°)`, the stress is proportional to
  `t/w + 6*(L-y)/w²`. Its derivative times `w³` is linear in `y`.
  This continuous check concerns the ideal centered web only; it does not
  bound local notch stress, the bore zones or stresses on all other parts.
* Require moving mass growth ≤6% at **each** pitch. Check the mass difference
  against the independently measured added volume. Per parent, rank only
  paired passes by least worst-case added mass, then highest worst-case
  threshold, then attempt ID. Retain duplicate solutions as separate attempts,
  not evidence of distinct geometries. A failed or incomplete attempt cannot
  be replaced by a later one.

## Offline replay

Use the original private campaign, the load-study parent directory containing
the `refined` and `near` reports, and the private settled redesign directory.
The first review writes a new `review` directory. Use only the second command
for an already reviewed campaign. Neither command makes inference requests.

```sh
"$PYTHON" -B -m ops.redesign_review "$CAMPAIGN" "$LOADS" "$REDESIGN"
"$PYTHON" -B -m ops.redesign_review "$CAMPAIGN" "$LOADS" "$REDESIGN" --replay
```

Internal indices are zero-based. The launcher requires explicit paid-stage
consent, an exact cap and plan digest, and a fresh external directory. Never
restart an uncertain call or rerun a paid stage without new authorization.
No physical qualification, strength certification, fatigue life or flight
safety is implied. Read the limitations in the original load screen.

## Width reserve (unranked)

`ops.redesign_reserve` reads a pinned, completed review. For each paired
pass, subtract 0.01, 0.05 and 0.10 mm from **full** web width at every
station, preserving the centerline, and recalculate the analytical web
threshold. Bisection estimates the uniform reduction that would bring this
model to 120 N. This is a one-variable sensitivity, not a tolerance spec,
as-built geometry, regenerated CAD or a new acceptance criterion. It does
not change the ranking. The submitted station grid has 0.1 mm resolution;
smaller calculated sensitivity values are not evidence of machining precision.

```sh
"$PYTHON" -B -m ops.redesign_reserve "$CAMPAIGN" "$LOADS" "$REDESIGN" "$RESERVE" --expected "$REVIEW_ID"
```

Use a new external `RESERVE` directory and the `review_id` from the offline
review. Add `--replay` to compare the resulting report without modifying it.