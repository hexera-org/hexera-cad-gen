# Offline STEP inspection

Use the existing pinned interpreter and Linux sandbox. No graphics driver or API
credentials are required. Choose new output paths in a private directory.

```sh
./data-gen cad-view /private/part.step /private/sheet.png
./data-gen cad-view /private/part.step /private/detail.png --camera '{"direction":[1,-1,1],"focus_mm":[15,10,3],"zoom":3,"edges":false}'
./data-gen cad-view /private/part.step /private/full.png --camera '{"preset":"full"}'
./data-gen cad-view /private/part.step /private/compare.png --camera '{"direction":[0,0,1],"mode":"compare"}'
./data-gen cad-view /private/part.step /private/cut.png --camera '{"direction":[1,1,-1],"mode":"depth","cutaway":true,"detail":true}'
```

The first command writes a 3 by 2 contact sheet (front, right, top; isometric,
opposite azimuth, bottom). `direction` selects a single 321 pixel square;
it points **from the part towards the camera**. `focus_mm` defaults to the
bounding box midpoint. Width is 1.05 times the 3D diagonal divided by `zoom`
(0.25 to 32). The JSON report records the raw STEP and PNG digests, camera
basis (right, down, toward camera), width, focus and covered pixel counts.
Pixel coordinates relative to the panel center (160, 160) scale by
width / 321. Zero covered pixels means the panel missed the part. Camera
focus alone does not clip occluding material. With `cutaway:true` only mesh
fragments on the far side of the focus plane normal to `direction` remain.
This is an uncapped display clip, NOT a measured intersection or material
map. Confirm with STEP sections and probes. `detail:true` requests a 641-square
image (center 320, pitch width / 641) and finer curvature tessellation.
Both options require a single direction, mutually exclusive with `preset`.

`preset` selects `legacy` (default layout), `axis` (front/right/top then
left/back/bottom), `oblique` (eight diagonals from above and below) or `full`
(six sides plus the eight diagonals, two rows of seven). See `panel_order`
for row-major order. For critical reviews prefer full, not just the six sides.
`mode` selects studio shading (default), legacy lighting, grazing light from
left/right/above/below in image coordinates, `normals` (camera-facing triangle
normals in RGB), `depth` (nearer is brighter, normalized per panel) or `faces`
(categorical colors that can repeat). Compare opposite grazing lights at the
same pose with edges off for shallow features. A dark line is not proof of a cut.

`mode: "compare"` requires a direction. It reuses one projection for six
panels (left, right, normals; above, below, depth) with outlines off by default.
This counts as one pose, not a multi-view overview. Parallel recess floors can
look identical to stock even under all four lights. Compare depth as well;
its full contrast can represent a tiny change. Multiply `depth_range_px` by
`width_mm / side` for the visible mesh depth span, not a wall measurement.

For curved parts, try `"cad_normals":true` with a direction. This interpolates
CAD normals within a face for lighting only. It never averages across CAD face
boundaries or changes depth, silhouettes, outlines or coverage. Compare with
the default raw facets before interpreting a shading artifact as a defect.

## What the coverage numbers mean

`coverage` counts STEP-local faces that win the depth test. `resolved_faces`
requires at least 16 non-outline pixels with absolute view-normal cosine >=0.25
in one panel. Weak faces appeared but did not reach that threshold. Unseen
faces can be occluded, internal, out of frame or too small. Up to 512 IDs per
list are returned, with explicit truncation. `followups` suggests up to three
closeups aimed at triangles of unresolved faces. These can still be occluded;
try an opposite direction or a section. Never compare face IDs across edits.

Warnings include empty or <1% occupancy, cropped mesh, no resolved face, and
flat tone (pre-outline mean RGB range below 10 levels, normal for a flat plate).
Only flat tone alone is advisory. A cutaway, other warnings or unresolved faces
produce `incomplete`. `sampled` means only that the sampling checks passed:
one patch is not a whole face, and this does not establish defect recognition.
`omitted_hits` counts clustered or budget-limited topology hits, not defects.

Run `python -B -m ops.view_sweep /private/new-sweep /private/parts/*.step`
in the pinned environment to compare camera layouts with the same studio
lighting. Only combine results on identical STEP, triangle and face-order
digests. Unavailable or truncated cases make the command exit nonzero.

This is a software depth buffer over a Gmsh surface mesh, not a CAD drawing.
Dark outlines are estimated from depth and normal changes, not exact edges.
Fine details may be invisible; zoom alone does not refine the mesh. Inputs
over 32 MiB, more than 50,000 entities, more than 100,000 triangles or workers
exceeding 40 seconds are unsupported. If the requested fine mesh exceeds
100,000 triangles, the worker tries once at standard mesh density, retaining
641 pixels. `detail_limited` flags this downgrade and forces `incomplete`.
A failed view is never a clean result.

## Author feedback

On `cad-session` with a single supplied task, put `--visual-feedback` before
`--command`. The offline adapter can include `"camera":{}` or the options
above in a build, inspect or edit. Decode `feedback.viewport.png_hex` with
`bytes.fromhex` and provide that PNG to the local vision model, not its hex
representation as text. The turn retains `view.png` and `view.json`. If
`feedback.viewport.status` is `unavailable`, no image was obtained. Inspect
the observations, check measurements and request an edit or restore before
submitting. This protocol supplies evidence, not an automatic vision model.
No paid transfer, batch images, generated briefs or competing starts in this
mode. `visual_evidence` records the latest request's assignment, revision and
preview digests when available. Editing without a fresh view marks the evidence
`reinspection_required`. This is advisory, not approval of all parameter settings
or of the final annotated export. Existing hidden checks and release criteria are unchanged.

For an additional offline submission gate use `--require-visual-sample` (implies
`--visual-feedback`). The latest camera request must be a `sampled` multi-view
overview of the active revision at the first value of each public parameter.
Otherwise submission stops with `visual_sample_required`. Request the overview
again after a detail view or edit. A part with internal faces may never meet
this strict exterior-only policy. It cannot certify suitability for manufacturing.

## External localization audit

```sh
./data-gen cad-defect-audit /private/dataset/answers/CAMPAIGN/manifest.json /private/new-audit
```

Use a trusted external campaign outside the checkout and shared runtimes.
Do not import its source or install its dependencies. Each fresh worker sees
only one anonymous STEP in its working directory. It ranks small entities
by characteristic length divided by the bounding diagonal and a kind-specific
threshold (1.5% for cube root of volume, 1% for square root of area, 0.4%
for edge length). Up to eight centers of mass, spaced by more than 0.4% of
the diagonal, direct inspection. These points need not lie on material.

The evaluator hashes inputs and closes `predictions.jsonl` before opening
answer files. A failed import or integrity check prevents a complete score.
`score.json` reports one-to-one maximum matching of points to labeled boxes,
not operator classification. `by_operator` is [localized, labels]. Review
`findings` and `controls_flagged` alongside recall. Controls are unique
reference files, not certified good designs. Separately, `paired_*` removes
same-kind findings within 0.00001 mm of a reference finding, assuming a shared
frame. This comparison is not blind; coincident edits could be suppressed.
Neither mode establishes manufacturing suitability or visual critic accuracy.

### Optional extended screen

Use `--extended` on `cad-defect-audit` or `"extended":true` in a camera.
The unmodified baseline stays in `findings`. `extended.review` prioritizes up to
four enclosed shell bounding-box centers per file, then the first verified
thin material interval, then baseline locations. It merges locations within
0.00001 mm so coincident evidence cannot stand for two defects. The separate
`nearby` list revisits up to four small features using half the smaller local
feature size as a spacing limit, capped at the baseline spacing. It is not
included in the primary score. `files_with_omissions` counts files with hits
outside the primary queue, including clustered hits. `review_budgets` reports
both one-to-one localization and the number of candidate points reviewed at
each per-design limit. Those limits are not universal guarantees.

The wall screen checks a single body's planar, cylindrical, toroidal and conical
supports below 0.5 mm. It tests opposing normals and intervening solid material,
not merely face separation. It stops on the first witness, not necessarily the
thinnest wall. Other supports can be skipped; check `other_faces`. Multi-solid
wall checks and kernel failures are unverified. An ambiguous shell result has
`inner_shell_count:null`, not zero. Enclosed shells may be intentional and a
box center need not lie in a void. These signals are independent of the visual
sampling status and do not replace the task-specific engineering requirements.