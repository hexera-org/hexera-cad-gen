"""Run separate specification, CAD author and challenger adapters with frozen roles."""

import argparse
from copy import deepcopy
from functools import partial
from itertools import product
from math import prod
from pathlib import Path

from designs import key

from .author import PRIMITIVES, adapter, iterate
from .cases import variants
from .inspect import requirements
from .program import identifier, number
from .run import campaign, write
from .strict import loads

ROLES = ("requirements", "author", "challenger")


def freeze(brief, propose):
    """Request geometry tests before there is a reference construction to inspect."""
    if not isinstance(brief, dict) or set(brief) != {"family", "brief", "parameters"}:
        raise ValueError("provide only family, engineering brief and parameters")
    identifier(brief["family"])
    if not isinstance(brief["brief"], str) or not brief["brief"].strip():
        raise ValueError("empty engineering brief")
    params = brief["parameters"]
    if not isinstance(params, dict) or not 1 <= len(params) <= 6:
        raise ValueError("need 1..6 axes")
    for name, values in params.items():
        identifier(name)
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 8
            or len(set(map(number, values))) != len(values)
        ):
            raise ValueError("invalid parameter axis")
    settings = product(*params.values())
    size = prod(map(len, params.values()))
    if not 2 <= size <= 64:
        raise ValueError("need 2..64 parameter settings")
    request = {
        "brief": brief["brief"],
        "parameters": params,
        "instructions": 'Return ONLY {"spec":...,"interfaces":[step names]}. No construction. '
        + "Define numeric bounds [xmin,ymin,zmin,xmax,ymax,zmax], regions and parameter_regions "
        'in spec. Each region: {"id":name,"expect":"material" or "void","shape":primitive, '
        'optional "except":[primitives]}. Include both keep-in and keep-out requirements. '
        "Use each $parameter in a parameter-specific fixture. Interfaces name required editable "
        "features, not a recipe. Primitive syntax: " + PRIMITIVES,
    }
    answer = propose(deepcopy(request))
    if not isinstance(answer, dict) or set(answer) != {"spec", "interfaces"}:
        raise ValueError("requirements agent cannot supply a program or edits")
    frozen = deepcopy(answer)
    names = frozen["interfaces"]
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 64
        or len(set(map(identifier, names))) != len(names)
    ):
        raise ValueError("invalid interface list")
    spec = deepcopy(frozen["spec"])
    if not isinstance(spec, dict):
        raise TypeError("expected specification object")
    if "cad_only" in spec:
        raise ValueError("functional constraints cannot be CAD-only")
    extra = spec.pop("parameter_regions", None)
    if not isinstance(extra, list) or not extra:
        raise ValueError("no parameter witnesses")
    for point in settings:
        values = dict(zip(params, point, strict=True))
        requirements(spec, values)
        simple = [{k: v for k, v in r.items() if k != "cad_only"} for r in extra]
        if any(type(r.get("cad_only", False)) is not bool for r in extra):
            raise ValueError("invalid fixture scope")
        requirements({**spec, "regions": spec["regions"] + simple}, values)
    if {r["expect"] for r in spec["regions"]} != {"void", "material"}:
        raise ValueError("need both material and void fixtures")
    referenced = {
        v
        for r in extra
        for s in [r["shape"], *r.get("except", [])]
        for v in s
        if isinstance(v, str)
    }
    if any("$" + k not in referenced for k in params):
        raise ValueError("unverified parameter")
    return frozen


def studio(brief, root, agents, identities, *, rounds=3, workers=1):
    if (
        set(agents) != set(ROLES)
        or set(identities) != set(ROLES)
        or not all(isinstance(x, str) and x.strip() for x in identities.values())
    ):
        raise ValueError("three named roles required")
    root.mkdir(parents=True, exist_ok=False)
    brief = deepcopy(brief)
    write(root / "brief.json", brief)
    frozen = freeze(brief, agents["requirements"])
    write(root / "frozen.json", frozen)
    provenance = {"agents": identities, "contract": key([brief, frozen])}
    write(root / "provenance.json", provenance)
    doc = {**brief, "spec": frozen["spec"], "edits": []}
    passed = iterate(
        doc,
        root / "design",
        agents["author"],
        author=identities["author"],
        rounds=rounds,
        required_ids=frozen["interfaces"],
    )
    if not passed:
        return {"status": "no_candidate"}
    candidate = loads((root / "design" / "candidate.json").read_text())
    challenge = {
        "brief": brief["brief"],
        "parameters": brief["parameters"],
        "spec": frozen["spec"],
        "program": candidate["program"],
        "instructions": "Return a JSON array of at least one valid control and two distinct faulty replacements. "
        'Each object: {"id":name,"kind":"control" or "mutant","step":existing id, '
        '"replace":primitive array or null to remove step,"target":null for control or '
        '"region:<id>" for a violated functional region}. Do not target parameter_regions. '
        "Include two distinct target requirements. Do not change the spec or program.",
    }
    write(root / "challenge.json", challenge)
    edits = agents["challenger"](deepcopy(challenge))
    candidate["edits"] = edits
    cases = list(variants(candidate))
    if len({c["target"] for c in cases if c["kind"] == "mutant"}) < 2 or not any(
        c["kind"] == "control" for c in cases
    ):
        raise ValueError("insufficient independent challenges")
    write(root / "challenged.json", candidate)
    report = campaign([candidate], root / "qualification", workers=workers)
    group = report["families"][brief["family"]]
    return {
        "status": "qualified" if group["qualified"] else "review",
        "evidence": group,
    }


def configured(config):
    if set(config) != set(ROLES):
        raise ValueError("expected requirements, author and challenger adapters")
    agents = {}
    names = {}
    for role, item in config.items():
        cmd = item["command"]
        if (
            not isinstance(cmd, list)
            or not cmd
            or not all(isinstance(x, str) for x in cmd)
            or not Path(cmd[0]).is_absolute()
        ):
            raise ValueError("use absolute executable and argv list")
        agents[role] = partial(adapter, cmd, timeout=120)
        names[role] = item["identity"]
    return agents, names


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("brief", type=Path)
    parser.add_argument(
        "config", type=Path, help="trusted operator-owned adapter commands"
    )
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    result = studio(
        loads(args.brief.read_text()),
        args.output,
        *configured(loads(args.config.read_text())),
        rounds=args.rounds,
        workers=args.workers,
    )
    write(args.output / "report.json", result)
    print(result["status"])
    raise SystemExit(int(result["status"] != "qualified"))
