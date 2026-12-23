# Offline STEP inspection

Use the existing pinned interpreter and Linux sandbox. No graphics driver or API
credentials are required. Choose new output paths in a private directory.

```sh
./data-gen cad-view /private/part.step /private/sheet.png
./data-gen cad-view /private/part.step /private/detail.png --camera '{"direction":[1,-1,1],"focus_mm":[15,10,3],"zoom":3,"edges":false}'
```

The first command writes a 3 by 2 contact sheet (front, right, top; isometric,
opposite azimuth, bottom). `direction` selects a single 321 pixel square;
it points **from the part towards the camera**. `focus_mm` defaults to the
bounding box midpoint. Width is 1.05 times the 3D diagonal divided by `zoom`
(0.25 to 32). The JSON report records the raw STEP and PNG digests, camera
basis (right, down, toward camera), width, focus and covered pixel counts.
Pixel coordinates relative to the panel center (160, 160) scale by
width / 321. Zero covered pixels means the panel missed the part. Camera
focus does not clip occluding material; request sections for hidden features.

This is a software depth buffer over a Gmsh surface mesh, not a CAD drawing.
Dark outlines are estimated from depth and normal changes, not exact edges.
Fine details may be invisible; zoom does not improve mesh resolution. Inputs
over 32 MiB, more than 50,000 entities, more than 100,000 triangles or workers
exceeding 40 seconds are unsupported. A failed view is never a clean result.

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
mode. Existing hidden checks and release criteria are unchanged.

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