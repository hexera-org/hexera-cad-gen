"""Check candidate specifications against a precommitted, non-agent registry."""

import json
import math
import subprocess
import tempfile
from itertools import combinations, product
from pathlib import Path

import gmsh

from designs import key

from .inspect import fixture_volume, requirements
from .isolation import ENV, ROOT, kernel
from .program import identifier, volume
from .strict import loads


def contract(brief):
    path = ROOT / "invariants" / (identifier(brief["family"]) + ".json")
    if not path.is_file():
        raise ValueError("no independent engineering contract for this family")
    policy = loads(path.read_bytes())
    if policy.pop("brief_sha256") != key(
        {k: brief[k] for k in ("family", "brief", "parameters")}
    ):
        raise ValueError("engineering contract does not match brief and axes")
    for scope in ("regions", "parameter_regions"):
        for i, region in enumerate(policy[scope]):
            region["id"] = f"{scope}_{i}"
    return policy


def qualify(doc):
    # Replays of pre-studio experiments may subset the grid or replace an
    # optional parameter study. Never allow a renamed brief to use this path.
    family = identifier(doc["family"])
    if family in ("manifold", "clevis", "flange"):
        original = loads((ROOT / "briefs" / (family + ".json")).read_bytes())

        def core(d):
            return {k: v for k, v in d["spec"].items() if k != "parameter_regions"}

        if original["brief"] != doc["brief"] or core(original) != core(doc):
            raise ValueError("altered legacy engineering contract")
        return
    verify(doc, contract(doc), challenges=bool(doc["edits"]))


def resolved(spec, values):
    extra = spec.get("parameter_regions", [])
    if not isinstance(extra, list) or not all(isinstance(r, dict) for r in extra):
        raise ValueError("invalid parameter fixtures")
    if "cad_only" in spec or any(
        type(r.get("cad_only", False)) is not bool for r in extra
    ):
        raise ValueError("invalid fixture scope")
    public = {k: v for k, v in spec.items() if k != "parameter_regions"}
    requirements(public, values)
    simple = [{k: v for k, v in r.items() if k != "cad_only"} for r in extra]
    _, probes = requirements({**public, "regions": public["regions"] + simple}, values)
    scopes = {r["id"]: "cad" if r.get("cad_only") else "parameter" for r in extra}
    return {
        name: (
            scopes.get(name, "functional"),
            want,
            tuple(shape),
            frozenset(map(tuple, holes)),
        )
        for name, (want, shape, holes) in probes.items()
    }


def verify(doc, policy, *, challenges=False):
    spec, params = doc["spec"], doc["parameters"]
    if not isinstance(spec.get("openings", {}), dict):
        raise TypeError("invalid openings")
    if (
        any(spec.get(k) != policy[k] for k in ("bounds", "topology"))
        or spec.get("rectangular_pocket") != policy.get("rectangular_pocket")
        or spec.get("coaxial_taper") != policy.get("coaxial_taper")
        or not policy.get("openings", {}).items() <= spec.get("openings", {}).items()
    ):
        raise ValueError("missing mandatory envelope, topology or opening")
    # Compare entire parameter trajectories, not the union of matching settings.
    # A witness cannot change names between settings or move into CAD-only scope.
    actual, mandatory = {}, {}
    grid = []
    for point in product(*params.values()):
        values = dict(zip(params, point, strict=True))
        grid.append(values)
        for proposal, index in ((spec, actual), (policy, mandatory)):
            probes = resolved(proposal, values)
            for name, signature in probes.items():
                index.setdefault(name, []).append(signature)
    required = {tuple(v) for v in mandatory.values()}
    if not required <= {tuple(v) for v in actual.values()}:
        raise ValueError("missing mandatory engineering fixture or scope")
    if challenges:
        valid = {
            "region:" + name
            for name, v in actual.items()
            if v[0][0] == "functional" and tuple(v) in required
        }
        targets = {e["target"] for e in doc["edits"] if e["kind"] == "mutant"}
        if (
            len(targets & valid) < 2
            or not targets <= valid
            or not any(e["kind"] == "control" for e in doc["edits"])
        ):
            raise ValueError("need a control and distinct mandatory challenge targets")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "input.json").write_text(json.dumps([spec, grid], allow_nan=False))
        subprocess.run(
            kernel(work, "invariants"),
            env=ENV,
            check=True,
            timeout=45,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        issue = loads((work / "report.json").read_bytes())
        if issue is not None:
            raise ValueError(issue)


def check_geometry(spec, grid):
    """Compare effective solids, including exclusions, aliases and void clipping."""
    occ = gmsh.model.occ
    for values in grid:
        gmsh.clear()
        gmsh.model.add("contract")
        fixtures = []
        for name, (_, want, shape, holes) in resolved(spec, values).items():
            parts, size = fixture_volume(
                shape,
                sorted(holes),
                void_bounds=spec["bounds"] if want == "void" else None,
            )
            fixtures.append((name, want, parts, size))
        for (a, x, left, m), (b, y, right, n) in combinations(fixtures, 2):
            tolerance = min(m, n) * 1e-7
            if x == y and abs(m - n) > tolerance:
                continue
            common, _ = occ.intersect(occ.copy(left), occ.copy(right))
            overlap = volume(common)
            if not math.isfinite(overlap) or not 0 <= overlap <= min(m, n) + tolerance:
                return f"inconsistent fixture intersection {a} and {b}"
            if x != y and overlap > tolerance:
                return f"contradictory regions {a} and {b}"
            if x == y and max(m, n) - overlap <= tolerance:
                return f"duplicate effective regions {a} and {b}"
    return None


if __name__ == "__main__":
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        try:
            result = check_geometry(*loads(Path("/work/input.json").read_bytes()))
        except Exception as exc:  # noqa: BLE001 - kernel failure is never a pass
            result = f"unverifiable fixture: {exc}"
        Path("/work/report.json").write_text(json.dumps(result))
    finally:
        gmsh.finalize()
