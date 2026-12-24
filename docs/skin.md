# Guided curved lofts

`skin` interpolates a closed line/cubic outline through two to five parallel
sections. Unlike the polygon `loft`, the sides can curve both around the
profile and along its length. To run the [example](../examples/skin.json):

```sh
./data-gen cad-probe examples/skin.json --sheet /tmp/skin.png
"$PYTHON" -B -m ops.skin_sweep --seed 83621
```

The example has three sections at 0, 18 and 36 mm. `inset` changes the
middle width. `slope` changes the guides at the lower corners while keeping
every prescribed section fixed. At nominal dimensions the areas are 792,
420.6 and 264 mm², the enclosed volume is approximately 16,636.485 mm³, and
the STEP has two caps and eight side faces. `required_cubics` checks the
middle crown and its curve radius. `required_sections` measures the area,
centroid and topology of the waist on the final part.

## Encoding and editing

```text
["skin", x,y,z, nx,ny,nz, ux,uy,uz, N,K,
 code0,...,codeN-1,
 h0, u0,v0, ..., uN-1,vN-1,
 ... K rows in all ...,
 station_index,point_index,du_dh,dv_dh, ...]
```

Use the [loft frame](lofts.md#shape-array): origin, axis and projected U
hint. Heights are local axial coordinates, increasing by at least 0.001 mm.
`N` (5–24) counts anchors **and handles**, `K` (2–5) counts sections.
Construction permits up to 313 entries (including up to eight guide rows);
region gauges still have an 86-item limit. Share one [Bézier code](bezier.md)
list across all rows: `1` starts a line, `3,0,0` starts a cubic and supplies
two handles. End at the next anchor, wrapping to the first. Supply at least
three anchors and one cubic. There is no automatic matching or reordering.
Each counterclockwise loop must remain star-shaped about the arithmetic
mean of its anchors. Handles are not included in this mean.

After the last station, optionally append up to eight groups of four
numbers. Both indices are zero-based integers; specify each pair only once.
The last two numbers are the transverse derivatives per mm of axial travel,
with vector length at most 10. An anchor guide is on the surface. A handle
guide moves a control point, not necessarily a point on the surface.
The default slopes are endpoint secants and derivatives of local quadratic
interpolants at internal stations, accounting for uneven spacing. A guide
overrides both components at its station. Use `$name` or session expressions
for dimensions. `fit` can vary station coordinates, heights and slopes. It
requires literal counts and cannot vary codes or guide references. This is
not a constrained-sketch solver operation. Use `skin` as an add, cut or
region gauge, not as shell stock.

## Geometry and limits

* For each corresponding point pair P,Q with derivatives A,B and span H,
  the rail controls are P, P+HA/3, Q−HB/3, Q in the section coordinates.
  Axial position is linear. The resulting native Bézier patches have degree
  (3,3) for cubics or (1,3) for lines. Sharing slopes makes them C1 in
  physical height across stations, not necessarily C2. Corners around the
  outline are allowed; a tangent join at one station does not force one
  everywhere. There is no support here for rational weights, nonparallel
  sections, changing edge layouts, holes within a row or general guide networks.
* Reject invalid input loops with the Bézier sketch checks. For each span,
  subtract the moving mean anchor and bound the signed cross product of
  radial position with the transverse derivative. Pairwise control-vector
  cross products bound the full tensor polynomial by convexity. Subdivide
  ambiguous patches and reject unresolved cases. Positive angular motion
  preserves one winding from the simple starting section; each edge must
  also stay within a sector narrower than half a turn. Combined with
  strictly increasing height, this excludes folds and intersections under
  the stated restrictions. These are floating-point sufficient tests,
  not exact arithmetic. Some valid shapes will be rejected.
* Membership reconstructs the section at the query height and finds the
  angular crossing analytically for lines or by bisection for cubics. The
  scaled radial gap is not a Euclidean distance. Support bounds subdivide
  control nets until the gap between surface witnesses and hull bounds is
  at most 1e−8 mm. Interior extrema can exceed every input section.
* Green's theorem gives section area and first moments. Their degrees in
  axial fraction are at most six and nine, respectively, so five-node
  Gaussian integration suffices for volume and centroid. Panel area uses
  converged tensor quadrature. Unresolved convergence blocks construction.

## STEP evidence

Standalone skins require one distinct imported vertex per anchor and the
expected section edges and rails. Match panels by corners rather than tags,
recover the UV direction from the corners, and compare a 5×5 position grid.
Check trim membership at nine interior points per panel. Each stored
`loft_geometry.faces[].samples` row is XYZ, outward unit normal and the two
principal curvatures in inverse mm. Compare them with the first and second
fundamental forms of the prescribed patch. The preview summarizes the
sample count and maximum sampled absolute curvature, **not** a surface-wide
minimum radius or cutter-access certificate.

Retain the raw kernel `area_mm2` and compare it against the converged area
or the pinned kernel's low-order estimate. Separately integrate the imported
STEP derivatives over the full rectangular chart and require that converged
`integrated_area_mm2` to agree with the model. Total measured surface area
must still pass the loft checks. Measurements and replay are never rounded.
After Booleans do not expect intact panels. Use final-part requirements
for surviving curves, wall intervals and cross sections. Construction and
STEP readback still share OpenCASCADE.

The stress command uses uneven heights, rotations, translations and varying
parabolic crowns. It checks against separate strip integrals and tries a
folded companion for each solid. These are scripted controls, not a count
of novel designs.

## Research context

* Chuanzhao Li et al., *An efficient T-spline surface skinning method via
  the inverse Bézier extraction*, Computer-Aided Design 199 (2026),
  DOI 10.1016/j.cad.2026.104137. Here Hermite interpolation ends at explicit
  Bézier patches; no T-spline reconstruction is performed.
* Hu et al., *An Algorithm to Generate Extended Coons Surface with Guide
  Curves* (2025), DOI 10.3724/SP.J.1089.2025-00140. Rather than fitting
  external guide curves, this operation edits the slopes of indexed rails.
* Jia-Xuan Li et al., *Bijectivity analysis of rational T-spline surfaces
  via Bernstein representations*, preprint arXiv:2608.09838. The present
  subdivision screen bounds angular motion, not a general Gram determinant.