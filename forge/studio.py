"""Run separate specification, CAD author and challenger adapters with frozen roles."""

import argparse
import json
from copy import deepcopy
from functools import partial
from hashlib import sha256
from math import prod
from pathlib import Path

from designs import key

from .author import PRIMITIVES, adapter, iterate
from .cases import variants
from .invariants import contract, verify
from .isolation import ROOT
from .ledger import Halt, durable, session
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
    size = prod(map(len, params.values()))
    if not 2 <= size <= 64:
        raise ValueError("need 2..64 parameter settings")
    policy = contract(brief)
    request = {
        "brief": brief["brief"],
        "parameters": params,
        "instructions": 'Return ONLY {"spec":...,"interfaces":[step names]}. No construction. '
        + "Define numeric bounds [xmin,ymin,zmin,xmax,ymax,zmax], regions and parameter_regions "
        'in spec. Each region: {"id":name,"expect":"material" or "void","shape":primitive, '
        'optional "except":[primitives]}. Include both keep-in and keep-out requirements. '
        "Use each $parameter in a parameter-specific fixture. Include topology with integer handles and cavities. Interfaces name required editable "
        "features, not a recipe. Primitive syntax: "
        + PRIMITIVES
        + " Include these mandatory public fixtures unchanged (IDs may change): "
        + json.dumps(policy, sort_keys=True),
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
    spec = frozen["spec"]
    if not isinstance(spec, dict):
        raise TypeError("expected specification object")
    verify({**brief, "spec": spec}, policy)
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
    provenance = {
        "agents": identities,
        "contract": key([brief, frozen]),
        "invariants": key(contract(brief)),
    }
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
        last = loads((root / "design" / "history.json").read_bytes())[-1]
        if "adapter_error" in last or "worker_error" in last:
            raise Halt(
                "adapter or probe worker failed; resume without redispatching settled calls"
            )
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
        "Include two distinct mandatory targets, physically distinct faults and at least one "
        "control different from every parameter case. Do not change the spec or program.",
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
    if group["mesh_outcomes"].get("worker_error"):
        raise Halt("qualification worker failed; resume from ledger")
    return {
        "status": "qualified" if group["qualified"] else "review",
        "evidence": group,
    }


def configured(config, ledger):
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
        agents[role] = partial(ledger.dispatch, role, partial(send, cmd))
        names[role] = item["identity"]
    return agents, names


def send(cmd, request, maximum):
    return adapter(cmd, request, 120, maximum=maximum, metered=True)


def pilot(
    brief, root, config, *, rounds=3, workers=1, resume=False, retry_unknown=False
):
    if (
        set(config) != {"roles", "limits"}
        or type(rounds) is not int
        or type(workers) is not int
        or not 1 <= rounds <= 10
        or not 1 <= workers <= 16
    ):
        raise ValueError("expected roles, limits, 1..10 rounds and 1..16 workers")
    files = {
        arg: sha256(Path(arg).read_bytes()).hexdigest()
        for item in config["roles"].values()
        for arg in item["command"]
        if isinstance(arg, str) and Path(arg).is_absolute() and Path(arg).is_file()
    }
    plan = {
        **config,
        "code": {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in (ROOT / "forge").glob("*.py")
        },
        "brief": brief,
        "invariants": contract(brief),
        "files": files,
        "rounds": rounds,
        "workers": workers,
    }
    with session(root, plan, resume=resume, retry_unknown=retry_unknown) as ledger:
        if ledger.state["result"] is None:
            # Recompute deterministic kernel work in a new directory. Never
            # reuse a partial STEP or overwrite evidence of an interrupted run.
            index = len(list(root.glob("execution-*")))
            path = root / f"execution-{index:04d}"
            result = studio(
                brief,
                path,
                *configured(config["roles"], ledger),
                rounds=rounds,
                workers=workers,
            )
            ledger.finish(
                {**result, "execution": path.name, "evidence_hash": evidence_hash(path)}
            )
        result = ledger.state["result"]
        if evidence_hash(root / result["execution"]) != result["evidence_hash"]:
            raise Halt("completed execution evidence changed")
        durable(root / "report.json", result)
        return result


def evidence_hash(folder):
    return key(
        {
            str(p.relative_to(folder)): sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*")
            if p.is_file() and p.suffix in (".json", ".jsonl", ".step")
        }
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("brief", type=Path)
    parser.add_argument(
        "config", type=Path, help="trusted operator-owned adapter commands"
    )
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--retry-unknown",
        action="store_true",
        help="reserve another call without refunding an interrupted dispatch",
    )
    args = parser.parse_args()
    result = pilot(
        loads(args.brief.read_text()),
        args.output,
        loads(args.config.read_text()),
        resume=args.resume,
        retry_unknown=args.retry_unknown,
        rounds=args.rounds,
        workers=args.workers,
    )
    print(result["status"])
    raise SystemExit(int(result["status"] != "qualified"))
