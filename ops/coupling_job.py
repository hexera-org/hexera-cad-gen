"""User-facing cross-drive screen. No campaign, model, or credential dependency."""

from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import attachment, coupling, critic, recipes
from data_gen.strict import key, loads

from . import coupling_review, keeper_margin
from .vehicle_checks import require


def require_keeper(folder, case, dims, load, change):
    if "audit" not in case:
        return case
    sensitivity = keeper_margin.challenge(folder, case, dims, load, change)
    failures = list(case["failures"])
    if not sensitivity["meets_shift_control"]:
        failures.append("keeper_play")
    return {
        **case,
        "keeper_margin": sensitivity,
        "status": "reject" if failures else "pass",
        "failures": failures,
    }


def run(output, spec, *, replay=False):
    fields = ("shaft_mm", "torque_nm", "axial_n", "bolt_circle_mm")
    require(
        isinstance(spec, dict) and set(spec) == {*fields, "dimensions"},
        "invalid coupling spec",
    )
    load = tuple(spec[k] for k in fields)
    dims = spec["dimensions"]
    coupling.screen(dims, load)
    if replay:
        recipes.private(output)
    elif output.exists() or output.is_symlink():
        raise ValueError("use new directory")
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = output if replay else Path(tmp)
        previous = loads(critic._artifact(output, "screen.json")) if replay else None
        if replay:
            require(key(previous["spec"]) == key(spec), "different design")
        cases = {}
        for label, change in [("nominal", 0), ("short", -2)]:
            prior = previous["cases"][label] if replay else None
            if prior is not None and "product_id" not in prior:
                cases[label] = coupling_review.evaluate(
                    Path(tmp) / label, dims, load, change, None
                )
            else:
                cases[label] = coupling_review.evaluate(
                    work / label, dims, load, change, prior
                )
            cases[label] = require_keeper(
                work / label, cases[label], dims, load, change
            )
        passed = all(c["status"] == "pass" for c in cases.values())
        report = {
            "spec": spec,
            "cases": cases,
            "status": "screen_pass" if passed else "blocked",
            "manufacturing_qualified": False,
            "release": "HOLD",
            "unverified": [
                "material and process",
                "keeper forming and vibration",
                "flange fastening",
                "fatigue and contact stresses",
                "physical load tests",
            ],
        }
        raw = attachment.encode(report)
        if replay:
            require(
                critic._artifact(output, "screen.json") == raw,
                "changed coupling evidence",
            )
        else:
            (work / "screen.json").write_bytes(raw)
            work.rename(output)
    return {
        **report,
        "cases": {
            k: {
                name: v[name]
                for name in ("status", "failures", "total_g", "screen", "keeper_margin")
                if name in v
            }
            for k, v in cases.items()
        },
        "screen_id": key(report),
        "replayed": replay,
    }
