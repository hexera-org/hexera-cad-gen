# Straight tool access from a solid billet

Use this opt-in screen for one continuous solid **machined from solid stock**,
not for assemblies, plugged channels, hollow feedstock, casting or additive
processes. The final imported STEP, not the author's declared cutting tools,
determines interference. No mesh, toolpath generation or physics is involved.

## Try the example

```sh
./data-gen cad-probe examples/milling-access.json
```

The flat tool can enter from `zmax`. From `zmin` its sweep would remove about
12.57 mm³ of the pocket floor. Shorten `stickout_mm` from 6 to 4.25 and the
padded holder hits the top rim even from `zmax`. Inspect
`checks.billet_milling.targets.seat_floor.routes`, not just the overall status.

## Contract

Omit `billet_milling` for process-neutral checks. `"billet_milling":{}` only
forbids sealed cavities: require one boundary shell on the verified single
solid. A through passage is not an enclosed void. A vent can remove the
extra shell while still being far too small for a cutter.

To test particular access requirements add this field to a probe or put it
inside `private` alongside `regions` in an external task:

```json
{
  "billet_milling": {
    "max_directions": 1,
    "access": [
      {"id":"seat_floor", "tip_mm":[12,9,1], "from":["zmin","zmax"],
       "cutter_radius_mm":2, "stickout_mm":6,
       "holder_radius_mm":5, "holder_clearance_mm":0.25}
    ]
  }
}
```

* Every target must have a unique identifier, a flat tip center inside or
  on the exact envelope, and one or more distinct entry sides (`xmin`,
  `xmax`, `ymin`, `ymax`, `zmin`, `zmax`). A side names the **origin** of
  travel, not the direction vector. Up to 24 approaches total. Only the tip
  coordinates accept parameter references or formulas. Keep tooling fixed.
  For an unrestricted **interior** tip use `"from":"auto"` to try all six
  sides against the imported STEP and select a minimum joint cover from the
  clear approaches. Each auto target consumes six of the 24 routes. All six
  depths and padded sweeps must be resolvable; specify an explicit list for
  boundary tips or restricted access. This discovers sides, not tip positions.
* The cutter and shank have the same radius. Model a coaxial holder of at
  least that radius, with its nose one stickout behind the tip. Add the
  holder clearance radially and axially toward the tip. Dimensions are in
  mm; radii, positive clearance, remaining reach, approach depth and any
  nonempty holder segment must be at least 0.001 mm. Approach depth and
  padded holder radius are capped at 10000 mm.
* For each approach, the swept volume from outside the envelope to the tip
  is split into two disjoint axial intervals. From tip to padded nose use
  cutter radius. Beyond it use padded holder radius, which includes the
  shank. Clip to the envelope. If the nose remains outside, only the cutter
  is needed. The holder model conservatively extends to the entry plane.
* Each interval must have zero positive-volume intersection with retained
  material. Boundary contact is permitted, including at the flat tip. Reports
  localize the largest obstruction on failed segments. An analytical solid
  membership check can veto a false Boolean result, not establish clearance.
  Indeterminate checks cannot count as clear. Missing or inconsistent pass
  evidence blocks release. The evaluator repeats the screen at every setting.
* `max_directions` is optional (default 6, range 1–6, requires `access`).
  Enumerate the 63 nonempty subsets of sides, smallest first. `clear_sides`
  gives a minimum set of **verified** directions covering all targets, or
  null. `lower_bound` also allows unresolved approaches. If only unresolved
  approaches could meet the limit, the screen is unverified, not a pass or a
  proven obstruction. This is per setting; the selected sides may change.
  A direction count is not a fixture or machine setup count.

## Authoring and evidence

* Use `--from-goal --billet-milling` on `cad-session` or `cad-openai` to ask
  the planner for an explicit tooling requirement and require a nonempty set
  of hidden approach checks before the first build. For frozen tasks encode
  process intent in public prose and the actual checks in private JSON. Never
  substitute model-authored checks for independent benchmark requirements.
* `build`, `edit`, `inspect`, `restore`, `explore`, `repair` and `fit` can request the
  author's own `billet_milling` screen. Repair still requires region gauges.
  Lost access or a newly sealed void can veto a geometrically attractive edit.
  A sealed solid with requested access has no measured routes; repair it with
  `edit` or `build` first. `fit` ranks by regions before measuring shortlisted
  candidates, so it can miss a clearance-improving change.
* Private targets stay in session evidence, not portable STEP metadata.
  `cad-corpus add` re-evaluates the original contract. `cad-history --replay`
  alone does not recover or recheck private manufacturing requirements.

## Scope and validation

This tests specified straight approaches **only**. It does not discover every
surface requiring access, verify that a target is functional, check gouging
between targets, determine stock removal order, or model flutes, fixture
collisions, machine travel or material behavior. A failed approach doesn't
exclude machining with another tool or strategy. Construction and Boolean
inspection still share OpenCASCADE. `manufacturing_qualified` stays false.

Run `"$PYTHON" -B -m ops.milling_sweep --seed 59143` for 120 randomized
STEP checks over six entry sides. The oracle uses independent closed-form
volumes for clear, padded-holder, oversized-cutter and wrong-side cases.
These are geometry controls, not production success rates.

Research context: Mirzendehdel et al. (arXiv:2002.07627) model machining
accessibility and collisions with parts and fixtures. Harabin and Behandish
(arXiv:2205.11805) consider tool geometry and orientations in hybrid process
planning. This screen uses explicit witnesses and simple analytic envelopes,
not their full methods. For related research on intent-preserving edits, see
Intent2CAD (arXiv:2611.03449). No datasets or model scores are imported.