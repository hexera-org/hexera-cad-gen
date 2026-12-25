# Matched screw motion on generated STEP geometry

The [bolted cartridge](bolted.md) is the source for this **offline** study.
The original model-authored housing and sleeve are unchanged. Threads are a
separate engineering fixture, not an inference result. The standard product
compiler, existing fit gates and original scores are unchanged.

## Reproduce

Use the original private bolt study directory, the `study_id` recorded at its
creation, and a new external output directory. The gallery archive is not a
substitute for the source directory. Allow about 600 MiB per rebuild.

```sh
"$PYTHON" -B -m ops.thread_study "$BOLTED" "$THREADS" --expected "$BOLT_STUDY_ID"
"$PYTHON" -B -m ops.thread_study "$BOLTED" "$THREADS" --expected "$BOLT_STUDY_ID" --replay
```

For one pair only, no campaign data is needed:

```python
from pathlib import Path
from data_gen.cad import thread

out = Path("/tmp/hexera-thread-example")  # must not exist
pair = thread.Pair(hand=-1)
print(thread.run(out, pair))
print(thread.run(out, pair, replay=True))
```

`pair.json` contains the dimensions for `thread.Pair(**dimensions)`, not a
generic feature-history attachment. Edit the inputs and use a new directory.
Each pair has bolt and nut STEP files plus installed, partially withdrawn and
fully separated assemblies. Only the right-hand 1 mm pitch pair is installed
on the cartridges. Left-hand and 1.25 mm pitch pairs are standalone controls.
Replay regenerates every STEP and measurement, ignoring only exporter clock
differences normalized by the existing STEP writer.

## Geometry and verification

The bolt tip is Z=0, the head underside Z=24. The threaded end spans Z=0–8
and the installed nut Z=1.8–6.8. The thread is a synthetic single-start
trapezoidal **radial** wave with a flat crest, two linear flanks and a flat
root, each one quarter cycle. Its crest radius is 2.95 mm, depth 0.40 mm,
and mating radial relief 0.10 mm. It has a square-ended start and a small
shoulder, not a manufactured lead-in or runout.

For hand `h` (+1 or −1), pitch `p` and azimuth `theta` in radians, the phase
in turns is `theta/(2*pi) - h*z/p`. A nut displacement `dz` with rotation
`h*360*dz/p` degrees preserves this phase throughout axial overlap. Reverse
the motion to insert. The source surfaces use tensor products of cubic Hermite
interpolants of the polar profile and the rotating axial rail, each subdivided
at most every sixteenth turn. Four sewn B-spline faces form each helical skin.

The separate STEP reader checks the generated non-rational bicubic knot layout,
locates each quarter by measured phase, checks its radial normal sign and
recovers signed lead from the unwrapped rail. It compares a 4×4 grid on every
polynomial patch (sharing boundary samples) against an independently evaluated
Hermite basis. The inverse cubic Bernstein evaluation matrix at thirds has
infinity norm below 6. The tensor coefficient error is therefore bounded by
36 times the largest sample residual; the acceptance budget is 1e−7 mm. This
test is specific to this writer and the stated knot/trim assumptions, not a
general STEP verifier.

The motion bound is analytical, not a Boolean sweep. The per-coordinate cubic
Hermite remainder on a unit interval is at most `max |f''''| / 384`. The
clearance calculation combines the radial and rotation interpolation errors,
the surface comparison budget, and phase error due to angular and Z deviation.
After subtracting both surfaces' radial error and any specified allowances,
divide the remaining radial difference by a bound on the gradient of the
radial residual. With `d` the depth and `r` half the minor radius, that bound
is `hypot(1, 4*d/p, 4*d/(2*pi*r))`. Short segments from the nut bore stay
outside `r`; longer segments are covered by capping the reported bound at
`r`. Also cap it at the axial gap to the plain shank. This is a floating-point
engineering bound for coaxial rigid motion, not an exact kernel distance.

The additional screen assumes 0.015 mm adverse radial error per member and
0.010 mm **total** relative phase error expressed as axial displacement, not
an error per turn. These do not include eccentricity, tilt or deformation.
Two negative controls put a point inside both imported solids: pure translation
by half a pitch and wrong-hand rotation by 90° over a quarter pitch. These
are specific interference witnesses, not measurements of holding force.

## Scope of the installed check

Each original compound is identified by digest and mass properties. Bolt and
nut bodies are replaced at their measured locations, then the reimported
assembly is checked for body correspondence, all threaded flanks and both
washer bearing areas at every station. The bolt stays inside the old shank
envelope and the nut opening stays inside the washer ID. Other clearances
rely on the prior static study; the original all-pairs Boolean test is **not**
repeated on the threaded compound. Motion is evaluated on the isolated pair,
not as a tool or assembly sequence. Thread loading, tightening, self-locking,
strength, fatigue, wear and actual manufacturability remain unqualified.