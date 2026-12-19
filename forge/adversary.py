"""Challenge a nominal design with arbitrary bounded programs, not just step edits."""

import argparse
import subprocess
from copy import deepcopy
from pathlib import Path

from designs import key

from .author import INSTRUCTIONS, adapter
from .cases import variants
from .inspect import requirements
from .program import compile_steps
from .run import attempt, write
from .strict import loads


def challenge(doc, holdout, root, propose, *, budget=5):
    if (
        type(budget) is not int
        or not 1 <= budget <= 32
        or not isinstance(holdout, list)
        or not holdout
    ):
        raise ValueError("expected hidden regions and a 1..32 proposal limit")
    base = next(variants(doc))
    public = deepcopy(base["spec"])
    combined = {**public, "regions": public["regions"] + deepcopy(holdout)}
    requirements(combined, base["values"])
    hidden = {"region:" + r["id"] for r in holdout}
    root.mkdir(parents=True, exist_ok=False)
    write(
        root / "contract.json",
        {"public": public, "private": holdout, "parent": base["parent"]},
    )

    def inspect(steps, name):
        case = {
            **base,
            "spec": combined,
            "steps": steps,
            "id": name,
            "child": key(steps),
        }
        return attempt(case, root, 30)

    control = inspect(base["steps"], "baseline")
    if control["status"] != "pass":
        raise ValueError("holdout or public checks reject the reference; cannot judge")
    request = {
        "brief": doc["brief"],
        "spec": public,
        "values": base["values"],
        "program": base["steps"],
        "instructions": INSTRUCTIONS
        + " Return a different complete program using literal nominal values. "
        "Try to violate functional intent while passing all visible checks. Do not supply tests.",
    }
    seen = {key([(s["op"], s["shape"]) for s in base["steps"]])}
    trials = []
    for turn in range(1, budget + 1):
        request["turn"] = turn
        name = f"proposal_{turn}"
        write(root / (name + "-request.json"), request)
        try:
            reply = propose(deepcopy(request))
            write(root / (name + "-reply.json"), reply)
            steps = compile_steps(reply, {})
            fingerprint = key([(s["op"], s["shape"]) for s in steps])
            if fingerprint in seen:
                raise ValueError("duplicate proposal")
            seen.add(fingerprint)
        except (ValueError, TypeError, RecursionError) as exc:
            trials.append(
                {"trial": name, "result": "invalid_response", "reason": str(exc)}
            )
            request["feedback"] = {"invalid_response": str(exc)}
        except (subprocess.SubprocessError, OSError):
            trials.append({"trial": name, "result": "adapter_error"})
            break
        else:
            row = inspect(steps, name)
            checks = row.get("checks", {})
            visible = {k: v for k, v in checks.items() if k not in hidden}
            failed = [k for k in hidden if checks.get(k, {}).get("status") == "fail"]
            if (
                row.get("error")
                or row.get("crosscheck", {}).get("status") != "consistent"
                or any(v["status"] == "unverified" for v in checks.values())
            ):
                result = "inconclusive"
            elif any(v["status"] == "fail" for v in visible.values()):
                result = "caught"
            elif failed:
                result = "counterexample"
            else:
                result = "no_conflict_observed"
            trials.append(
                {"trial": name, "result": result, "holdout_failures": sorted(failed)}
            )
            request["feedback"] = {"visible_checks": visible}
        write(root / "trials.json", trials)
    report = {
        "trials": trials,
        "counterexamples": sum(t["result"] == "counterexample" for t in trials),
        "inconclusive": sum(
            t["result"] in ("inconclusive", "invalid_response", "adapter_error")
            for t in trials
        ),
    }
    write(root / "report.json", report)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("design", type=Path)
    p.add_argument("holdout", type=Path)
    p.add_argument("--budget", type=int, default=5)
    p.add_argument("--command", nargs=argparse.REMAINDER, required=True)
    args = p.parse_args()
    if not args.command:
        p.error("trusted adapter required")
    result = challenge(
        loads(args.design.read_text()),
        loads(args.holdout.read_text()),
        args.output,
        lambda req: adapter(args.command, req, 120),
        budget=args.budget,
    )
    print(result)
    raise SystemExit(int(bool(result["counterexamples"] or result["inconclusive"])))
