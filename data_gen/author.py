"""Ask a trusted JSON adapter for a CAD program. Do not run model-written code."""

import argparse
import json
import os
import subprocess
from copy import deepcopy
from pathlib import Path

from . import privacy
from .cases import measurement_key, variants
from .isolation import ENV, sandbox
from .program import identifier
from .run import attempt, write
from .strict import key, loads

PRIMITIVES = (
    'Use mm. A box is ["box",x,y,z,dx,dy,dz]. '
    'Positive-axis cylinders are ["x" or "y" or "z",x,y,z,length,radius]. '
    "Tubes use ring_x, ring_y or ring_z and end with length,inner_radius,outer_radius. "
    "Use [cylinder,x,y,z,dx,dy,dz,r] for an arbitrary axis vector, or frustum with two "
    "distinct positive end radii instead of r. [rotbox,cx,cy,z,w,h,depth,degrees] "
    "rotates about the base centre around Z (degrees from -180 to 180). "
    "Use [sphere,cx,cy,cz,r], [torus,cx,cy,cz,major,minor] about Z with major > minor, "
    "or [prism,cx,cy,z,circumradius,height,sides,degrees] for a regular polygon "
    "extruded along +Z (3..16 integer sides, degrees from +X to first vertex). "
    "[profile,x,y,z,height,n,u1,v1,...,un,vn] extrudes a simple CCW local XY outline "
    "along +Z. Append up to two CW interior loops, each prefixed by its integer count. "
    "3..24 vertices per loop, 24 total; close implicitly. No touching, crossings or collinear turns. "
    "For exact line/arc extrusions use arcprofile or arcprofile3d with the corresponding profile header and triples u,v,bulge per vertex. Bulge controls the edge to the next vertex: 0 line, 1 CCW semicircle, -1 CW semicircle, 0.414213562373095 CCW quarter circle. Require at least one arc; abs(bulge)<=1. "
    "[revolve,cx,cy,z,360,n,r1,h1,...,rn,hn] turns one such CCW loop in radius and "
    "local height about Z at (cx,cy); radii >= 0.001 mm. No holes or partial turns. "
    "Use every parameter by exact string reference $name. No expressions. "
)

INSTRUCTIONS = (
    "Return ONLY a JSON array of 1 to 64 construction steps, starting with add. "
    'Each step is {"id":"unique_name","op":"add" or "cut","shape":[...]}. '
    "Use required IDs exactly; other IDs become step_0, step_1, ... by position (skipping reserved IDs). "
    + PRIMITIVES
    + "Treat bounds as [xmin,ymin,zmin,xmax,ymax,zmax]. Region fixtures describe "
    "required volumes. Topology specifies enclosed cavities and total boundary handles. "
    "Openings count interior loops on a single planar envelope face. "
    "A coaxial_taper requires a single expanding conical through bore along +Z centered "
    "on the given XY datum in cylindrical stock, with planar annular ends. "
    "A rectangular_pocket, if specified, requires a single vertical rectangular recess from the top plane, "
    "with the given XY center, floor Z and long axis counterclockwise from +X modulo 180 degrees. Regions are "
    "required material or empty space minus any listed 'except' shapes, not construction tools. Meet all bounds, "
    "regions and parameter_regions for each parameter combination with one solid and no ineffective steps. "
    "Use the required step IDs for the described features. If feedback is supplied, "
    "return a complete replacement program, not a diff."
)


def request_for(doc):
    return {
        "instructions": INSTRUCTIONS,
        "brief": doc["brief"],
        "parameters": doc["parameters"],
        "spec": doc["spec"],
        "required_step_ids": sorted({e["step"] for e in doc["edits"]}),
    }


def adapter(argv, request, timeout, *, maximum=65536, metered=False):
    privacy.check_payload(request)
    # argv comes exclusively from the operator. The response is untrusted data.
    if not argv or not Path(argv[0]).is_absolute():
        raise ValueError("absolute adapter executable required")
    files = [
        (Path(p), p) for p in argv[1:] if Path(p).is_absolute() and Path(p).is_file()
    ]
    # Linux anonymous RAM-backed file: retain the sandbox's file size limit
    # without staging untrusted model text in a filesystem temporary file.
    with os.fdopen(os.memfd_create("adapter"), "w+b") as output:
        process = subprocess.run(
            [
                *sandbox(None, files=files, output_limit=maximum + 1),
                "--",
                os.path.normpath(argv[0]),
                *argv[1:],
            ],
            env=ENV,
            check=False,
            input=json.dumps(request, allow_nan=False).encode(),
            stdout=output,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
        output.seek(0)
        raw = output.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("response exceeds 64 KiB or configured output cap")
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, "isolated adapter")
    reply = loads(raw.decode("utf-8"))
    return (reply, len(raw)) if metered else reply


def named_steps(program, required):
    """Keep only contract references. Number new operations in construction order."""
    if not isinstance(program, list) or not 1 <= len(program) <= 64:
        raise ValueError("expected step array")
    reserved = set(map(identifier, required))
    names = [identifier(s["id"]) for s in program]
    if len(set(names)) != len(names) or not reserved.issubset(names):
        raise ValueError("duplicate or missing step IDs")
    slots = (f"step_{i}" for i in range(128) if f"step_{i}" not in reserved)
    return [
        {**s, "id": name if name in reserved else next(slots)}
        for s, name in zip(program, names, strict=True)
    ]


def iterate(doc, root, propose, *, author, rounds=3, timeout=30, required_ids=None):
    """Only expose non-mutated probe feedback. Hidden qualification is separate."""
    if not (1 <= rounds <= 10 and 0 < timeout <= 600 and author.strip()):
        raise ValueError("expected 1..10 rounds, bounded timeout and named author")
    doc = deepcopy(doc)
    root.mkdir(parents=True, exist_ok=False)
    request = request_for(doc)
    if required_ids is not None:
        request["required_step_ids"] = list(required_ids)
    privacy.check_request("author", request)
    write(
        root / "contract.json",
        {k: v for k, v in request.items() if k != "instructions"},
    )
    protected = {k: doc[k] for k in ("family", "brief", "parameters", "spec")}
    seen = set()
    ledger = []
    for turn in range(rounds):
        work = root / f"round-{turn + 1}"
        work.mkdir()
        privacy.check_request("author", request)
        feedback = {}
        try:
            program = named_steps(
                propose(deepcopy(request)), request["required_step_ids"]
            )
            draft = {**protected, "source": author, "program": program, "edits": []}
            cases = list(variants(draft))
            fingerprint = key(program)
            if fingerprint in seen:
                raise ValueError("duplicate attempt; change the construction")
            seen.add(fingerprint)
        except (subprocess.SubprocessError, OSError) as exc:
            ledger.append(
                {
                    "turn": turn + 1,
                    "adapter_error": type(exc).__name__,
                    "passed_probes": False,
                }
            )
            write(root / "history.json", ledger)
            return False
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
            feedback = {"invalid_response": type(exc).__name__}
            request.pop("previous", None)
        else:
            request["previous"] = program
            write(work / "plan.json", cases)
            observed = {}
            for case in cases:
                row = attempt(case, work, timeout)
                if row.get("error", {}).get("stage") == "worker":
                    ledger.append(
                        {
                            "turn": turn + 1,
                            "worker_error": privacy.observations(row["error"]),
                            "passed_probes": False,
                        }
                    )
                    write(root / "history.json", ledger)
                    return False
                if row["status"] != "pass":
                    feedback = {
                        "parameters": case["values"],
                        "status": row["status"],
                        "facts": privacy.observations(row.get("facts")),
                        "error": privacy.observations(row.get("error")),
                        "violations": {
                            k: privacy.observations(v)
                            for k, v in row.get("checks", {}).items()
                            if v["status"] != "pass"
                        },
                    }
                    break
                signature = measurement_key(row["facts"])
                if signature in observed:
                    feedback = {
                        "indistinguishable_parameters": [
                            observed[signature],
                            case["values"],
                        ]
                    }
                    break
                observed[signature] = case["values"]
            if not feedback:
                # No claim about hidden mutants or control programs here.
                write(root / "candidate.json", {**draft, "edits": doc["edits"]})
        ledger.append(
            {"turn": turn + 1, "feedback": feedback, "passed_probes": not feedback}
        )
        write(root / "history.json", ledger)
        if not feedback:
            return True
        request["feedback"] = feedback
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("brief", type=Path)
    parser.add_argument(
        "--author", required=True, help="provider, model and version for the run record"
    )
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument(
        "--command",
        nargs=argparse.REMAINDER,
        required=True,
        help="trusted operator adapter, last flag",
    )
    args = parser.parse_args()
    if not args.command:
        parser.error("supply a JSON stdin/stdout adapter")
    doc = loads(args.brief.read_text())
    passed = iterate(
        doc,
        args.output,
        lambda req: adapter(args.command, req, 120),
        author=args.author,
        rounds=args.rounds,
    )
    print(
        "Candidate passed CAD probes; hidden edits not scored."
        if passed
        else "No candidate passed all probes."
    )
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
