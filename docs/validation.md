# V3: when a positive element score is not enough

All experiments here use Forge-generated designs. Sources below inform the tests, not the datasets. This is a development campaign on three families of single solids. It is not a blind test, a solver accuracy study or a certification.

## Evidence from the audit

1. **Empty probes.** A void completely outside the bounding box, and a fixture whose exclusions removed the entire relevant part, both passed before this audit. An overlong clearance tool even hid a real 0.021 mm bolt offset. V3 intersects the void fixture with the prescribed envelope, not the candidate solid, before computing its occupied fraction. Material obligations are deliberately not clipped. An empty domain is unverified. Stored fixture volumes make the denominator visible. This catches out-of-envelope probes, not every poorly designed requirement inside the box.
2. **Exchange.** Compare the centroidal inertia tensor in the same coordinates before and after STEP export at a tolerance of 1e-7 times its largest absolute component, with a 1e-8 mm^5 floor. This supplements volume, area, centroid, extents and topology. A handful of moments cannot uniquely determine a solid.
3. **Serialized mesh.** Reload the actual MSH file. Match node tags and coordinates, element connectivity, counts, and minimum and first-percentile SICN against the generated mesh. Recompute signed volumes from coordinates. Require one face-connected volume, no duplicate or collapsed elements or orphan vertices, opposite orientations on internal faces and exact agreement between the oriented tetrahedral boundary and surface triangles. Require two opposite uses per surface edge, one cycle around each surface vertex, matching shell count and Euler characteristic, and containment within CAD bounds. A structural failure is a mesh-stage error. Only linear tetrahedra with triangular boundary elements are supported.
4. **Fidelity, not certification.** A verified mesh goes to `review` if absolute relative volume discrepancy exceeds 1% or centroid displacement exceeds 0.5% of the CAD diagonal. These are **local pilot policies**, not published standards. They withhold family qualification while preserving the mesh, metrics and CAD verdict. They cannot establish accuracy of local stresses, gap resolution or flow. A mesh gate is only run with `--mesh-mm`.
5. **Evidence.** A validator once accepted contradictory fixture labels, zeroed operation deltas and Boolean element counts. V3 archive creation reconciles numeric evidence with the recorded verdicts. Existing v2 archives do not acquire new assurance through replay.

### Repeat the measurements

Run from the repository root, using a fresh destination per invocation:

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m unittest -v
python -m forge.run artifacts/v3-fine briefs/*.json --mesh-mm 3 --workers 4
python -m forge.archive artifacts/v3-fine artifacts/v3-fine.zip
python -m forge.run artifacts/v3-coarse briefs/*.json --mesh-mm 15 --workers 4
# The preceding command returns 1 for review on the measured setup. Inspect summary.json.
python -m forge.archive artifacts/v3-coarse artifacts/v3-coarse.zip
python -m forge.equivalence artifacts/v3-pairs --all-probes --workers 4
python -m forge.stress artifacts/v3-stress --seed 98011 --workers 6 --clean 8 --limit 10
```

Both size settings yielded 54 meshes and 19 targeted CAD rejections. At 3 mm all 54 meshes passed. At 15 mm, all 18 flange and 18 manifold cases went to review, despite positive minimum element quality. The nominal manifold had 3.42% volume discrepancy at 15 mm versus 0.69% at 3 mm. [Paired evidence](../data/fidelity-v3.json) is joined on the same construction and contract at each size. The [separate seeded screen](../data/stress-v3.json) exercised 136 geometry-only checks, including 48 controls, without a new discrepancy.

### Equivalent geometry is not an identical label

For each of 48 parent configurations, reorder two operations known to commute in that program and extend a through-cut beyond both ends. As a negative control, shift the bore by 0.35 mm. Compare the reimported STEP files using both directed Boolean differences. The sum of added and lost volume divided by the original volume must be at most 1e-7 for each equivalent control and larger for the shifted part. The shift must also fail the intended clearance check. A Boolean error is not a pass. These operations are not presumed interchangeable for other programs.

All 48 groups passed. The kernel measured zero difference for the equivalent pairs. In 32 groups, at least one equivalent variant produced a different tetrahedron count. Maximum observed `(max−min)/original` was 2.91%. [Per-group observations](../data/equivalence-v3.json) include actual counts; this is construction sensitivity, not a universal error bar or proof of randomness. Keep equivalent histories in one split. To claim an improvement, run matched controls on the specific part and compare with the local variation.

## Research basis and unresolved risks

- [NIST STEP File Analyzer and Viewer](https://www.nist.gov/services-resources/software/step-file-analyzer-and-viewer): exchange validation properties. Forge compares its own measurements; it does not implement an AP242 conformance tester.
- [Open CASCADE shape analysis](https://dev.opencascade.org/doc/refman/html/class_b_rep_check___analyzer.html): native geometry and topology validity is broader than Forge's incidence checks. A separate full B-rep and self-interference audit is still needed. Gmsh's OCC Boolean comparisons share a kernel with generation.
- [Gmsh API](https://gmsh.info/doc/texinfo/gmsh.html) and [CGAL polygon mesh processing](https://doc.cgal.org/latest/Polygon_mesh_processing/index.html): orientation, manifoldness and intersections are different properties. This implementation does **not** test every pair of nonadjacent triangles or tetrahedra for intersection. It does not use CGAL.
- [CADTests](https://arxiv.org/abs/2605.07807) and [metamorphic testing for numerical simulation](https://arxiv.org/abs/1808.01132): test relationships across equivalent inputs rather than requiring one privileged construction history. Forge's paired tests are original and selected for its three designs.

No new provider calls, external designs or additional runtime dependencies. Do not use the measurements as a production threshold without independent validation on new families, another kernel or checker, and converged physical responses.