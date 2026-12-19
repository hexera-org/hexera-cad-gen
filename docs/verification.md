# Forge V11 — datum fidelity and structural cross-verification

Development experiments only. No new external designs, provider calls or training authorization. The eight CAD families and the six structural families remain distinct populations.

## A larger pocket can hide a misalignment

At `98adc0e`, replacing the shoe's positive control with `["rotbox",22,14,3,15,6.4,7,30]` produced seven screened positives, three detected faults and full qualification at 3 mm. The loose functional gauges allowed the 30° recess to contain the smaller 25° seat. Passing a fit check did not establish the requested angular datum. The adversarial example is now a temporary regression, not an extra training observation.

The registered public contract requires the long axis at 25° modulo 180°, XY centre (22,14) and floor Z=3 mm for every action, including controls. This interpretation uses the existing centre and floor datum from the shoe design. The parameter grid still controls exact insert size separately. Rebuild earlier schema 6 shoe runs: the old contract is not interchangeable. The offline role schema represents this requirement as an object or null; requirements proposals cannot drop or alter a registered datum.

The STEP check finds one intermediate horizontal floor, follows its four straight edges to planar vertical walls and verifies that they join the same top rim. It measures side lengths, centre, height and direction from the reimported geometry, not the tool instruction. Ambiguous, split, square or otherwise unsupported pockets cannot pass this predicate. This is **not** a general feature recognizer. Comparing the oriented MSH skin against the measured rectangle separately checks four wall areas and the floor. It relies on the existing manifold and overlap screens and does not certify arbitrary surface intersections. Numerical thresholds of 1e-7 mm, 1e-7 degrees and 1e-7 relative area are not manufacturing tolerances.

The STEP and mesh questions differ: a faithful mesh of the wrong pocket still fails CAD. In particular, the checks retain contradictions between analytical gauges and Boolean measurements even when the STEP floor itself fails. Those observations now stay `unverified` even in research mode; do not learn an incorrect missing volume from a genuine rejection.

The [updated placement study](../data/v11/placements/report.json) covers 84 children at three mesh sizes in four conditions. The 30 shoe case/size contracts changed. All 1,008 original mesh hashes (including missing values), raw eligibility decisions and all 252 panel outcomes matched V10. The 120 shoe trials retained 600 patch measurements. Under the original population 50 case/size panels replicated a screen, 116 needed review, 63 rejected CAD, seven were sensitive and 16 unverified. Do not count transformed replicas as independent designs.

## A separate calculation, not physical validation

Multiplying compliance, strain energy and maximum displacement by ten in a disposable copy of every V9 focused record left the ratio-based refinement statuses unchanged. This is a limitation of consistency checks, not evidence of archive tampering. The original screen still describes discretization sensitivity. Use the separate verification command to check absolute magnitudes against the pinned V9 plans and observations.

The [plan](../data/v11/verification/plan.json) specifies a proper rotation and a translation of (100,−50,70) mm. Each isolated job regenerates the original partition from the family, size and sizing policy, without receiving stored observations. Mesh, common stock and end-facet hashes must match before accepting a comparison. The second implementation uses Gmsh reference basis functions and quadrature, independent edge numbering, Kelvin strains, component-major unknowns, boundary extraction by facet counts, integrated vector traction, and diagonally preconditioned conjugate gradients. It transforms the load and support planes with the geometry. The fixed material is E=70,000 N/mm² and ν=0.33, matching the pinned problems. The first solver uses node-major assembly and direct sparse solves. The original geometry and meshing routines and numerical libraries are shared.

All 144 comparisons (36 shared pairs × two actions × two displacement degrees) passed a relative difference threshold of 1e-7. Maximum relative differences: compliance 1.19e-11, strain energy 2.11e-11, maximum nodal displacement 1.20e-11, integrated volume 1.44e-15. The largest recomputed relative residual was 9.50e-10. See [measurements](../data/v11/verification/measurements.json) and [report](../data/v11/verification/report.json). Missing jobs and disagreements cannot earn a consistent result. The tenfold scaling regression produces 36 mismatched pairs.

This is a cross-check of discrete problems in the existing toolchain. Both implementations can share a wrong load model, boundary idealization or mesh approximation. It does **not** establish agreement with physical hardware or a separate commercial solver. It does not resolve the rib, rail or notch convergence ambiguity, validate stresses or turn these observations into engineering ground truth. Next: coupled local/global refinement and an independently validated referent before quantitative labels.

## Reproduce

From the repository root in the pinned Linux environment, use fresh output directories:

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
work=$(mktemp -d)
python -B -m forge.verification "$work/verification" --workers 4
python -B -m forge.replication "$work/placements" --workers 6
python -B -m forge.recovery "$work/placements"
python -B -m unittest test_datum test_engineering test_reference test_replication
```

Repeat the three research archive runs in [V8](reliability.md) using the current documents, then the export and cohort audit in [V10](audit-v10.md). The placement join is pinned to V11. STEP headers contain timestamps; compare measurements and geometry rather than expecting identical file hashes across new runs. V7 through V10 evidence remains unchanged.

Method references: Gmsh reference manual, model boundary/adjacency and mesh integration/basis APIs; SciPy 1.14.1 `sparse.linalg.cg`; NASA-STD-7009B §§4.2.3–4.2.4 and Appendix E. The implementation uses the repository's pinned Gmsh 4.15.2, not an upgraded kernel.