"""Pre-register an external suite, its split, author and complete evaluation plan."""

import json
import re
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from .. import authority, ledger, live
from ..isolation import ROOT
from ..program import identifier
from ..strict import key, loads
from . import session
from .language import gauges, lower

SCHEMA = "data-gen/benchmark/1"


def _interior(case, axis, count, seed):
    """Midpoint, then one deterministic jittered value per equal-width stratum."""
    values = case["task"]["public"]["parameters"][axis]
    if type(count) is not int or not 1 <= count <= 6 or len(values) != 2:
        raise ValueError("sample a two-endpoint continuous axis 1..6 times")
    lo, hi = sorted(values)
    samples = [(lo + hi) / 2]
    for i in range(count - 1):
        bits = key([SCHEMA, seed, case["id"], axis, i])
        jitter = (int(bits[:12], 16) + 0.5) / 2**48
        samples.append(lo + (hi - lo) * ((i + jitter) / (count - 1)))
    if any(not lo < x < hi for x in samples):
        raise ValueError("unrepresentable interior values")
    return samples


def materialize(suite, frozen=None):
    """At runtime use the pinned coordinates, not a new set of draws."""
    suite = deepcopy(suite)
    for case in suite["cases"]:
        if "sample_edits" not in case:
            continue
        rule = case.pop("sample_edits")
        session.fields(rule, ["seed", "axes"])
        seed, axes = rule["seed"], rule["axes"]
        session.fields(axes, [], case["task"]["public"]["parameters"])
        if (
            type(seed) is not int
            or not 0 <= seed < 2**64
            or not axes
            or case["split"] == "development"
        ):
            raise ValueError("expected private sample seed and continuous axes")
        hidden = case.setdefault("hidden_values", {})
        session.fields(hidden, [], case["task"]["public"]["parameters"])
        for axis, count in axes.items():
            if axis in hidden:
                raise ValueError("cannot mix explicit and sampled values on one axis")
            hidden[axis] = (
                _interior(case, axis, count, seed)
                if frozen is None
                else frozen[case["id"]][axis]
            )
    return suite


def evaluation(case):
    """Add undisclosed settings only to the evaluator's copy of the axes."""
    task = case["task"]
    public = task["public"]
    axes = public["parameters"]
    extra = case.get("hidden_values", {})
    session.fields(extra, [], axes)
    if any(not isinstance(v, list) or not v for v in extra.values()):
        raise ValueError("invalid edit settings")
    expanded = {k: v + extra.get(k, []) for k, v in axes.items()}
    return {**task, "public": {**public, "parameters": expanded}}


def _groups(case):
    # Declared lineage and functional family are independent blocking keys.
    # Catch relabeled siblings even when parameter values and gauge IDs differ.
    yield "family", case["family"]
    yield "lineage", case["lineage"]
    task = case["task"]
    public = task["public"]
    brief = public["brief"].casefold()
    yield "prose", re.sub(r"[\W\d_]+", "", brief)
    for name in sorted(public["parameters"], key=len, reverse=True):
        brief = re.sub(rf"\b{name}\b", "dimension", brief)
    yield "brief", re.sub(r"[\W\d_]+", "", brief)
    regions = task["private"]["regions"]
    yield (
        "requirements",
        key(sorted(key({k: v for k, v in r.items() if k != "id"}) for r in regions)),
    )

    # Normalize dimension names and literal sizes. Prefer false positives
    # to allowing relabeled variants of the same interfaces across splits.
    def shape(items):
        return [
            items[0],
            *("variable" if isinstance(x, str) else "literal" for x in items[1:]),
        ]

    yield (
        "interfaces",
        key(
            sorted(
                key(
                    [
                        r["expect"],
                        shape(r["shape"]),
                        sorted(shape(e) for e in r.get("except", [])),
                    ]
                )
                for r in regions
            )
        ),
    )


def _controls(items, grid):
    if not isinstance(items, list) or not 2 <= len(items) <= 16:
        raise ValueError("expected labeled controls")
    seen = set()
    for item in items:
        session.fields(item, ["expected", "program"])
        program = item["program"]
        # Renames aren't additional control observations.
        signature = key(
            [
                [
                    {k: v for k, v in s.items() if k != "id"}
                    for s in lower(program, values, require_all=True)[0]
                ]
                for values in grid
            ]
        )
        if signature in seen:
            raise ValueError("duplicate control")
        seen.add(signature)
    if {item["expected"] for item in items} != {"accept", "reject"}:
        raise ValueError("need positive and negative controls")


def validate(suite):
    session.fields(suite, ["schema", "budget", "cases"])
    budget = suite["budget"]
    session.fields(budget, ["turns", "repeats", "cents", "timeout_seconds"])
    if (
        suite["schema"] != SCHEMA
        or any(type(v) is not int for v in budget.values())
        or not 0 <= budget["cents"] <= 100
        or not 2 <= budget["turns"] <= (8 if budget["cents"] else 24)
        or not 1 <= budget["repeats"] <= 8
        or not 1 <= budget["timeout_seconds"] <= 120
        or (budget["cents"] and budget["timeout_seconds"] != 120)
        or not isinstance(suite["cases"], list)
        or not 2 <= len(suite["cases"]) <= 256
    ):
        raise ValueError("invalid benchmark or budget")
    for case in suite["cases"]:
        session.fields(
            case,
            ["id", "split", "family", "lineage", "task"],
            ["controls", "hidden_values", "sample_edits"],
        )
        session.validate(case["task"])
    suite = materialize(suite)
    ids, briefs, groups = set(), set(), {}
    for case in suite["cases"]:
        for name in ("id", "family", "lineage"):
            identifier(case[name])
        split = case["split"]
        if split not in ("development", "calibration", "heldout") or case["id"] in ids:
            raise ValueError("unknown split or repeated case")
        ids.add(case["id"])
        task = case["task"]
        grid, _ = session.validate(evaluation(case))
        if split != "development" and len(grid) > 1:
            resolved = [gauges(task["private"]["regions"], values) for values in grid]
            if len({key(regions) for regions in resolved}) != len(grid):
                raise ValueError(
                    "editable tasks require distinct region checks at every setting"
                )
        public = task["public"]
        text = public["brief"]
        if (
            key(public) in briefs
            or len(text) > 4096
            or any(c in text for c in "{}[]`\x00\ufeff")
            or re.search(
                r"https?://|\b(?:program|tool|steps|shape|op)\s*[:=]",
                text,
                re.IGNORECASE,
            )
            or len(json.dumps(task)) > 65536
        ):
            raise ValueError("expected distinct functional prose tasks")
        briefs.add(key(public))
        for group in _groups(case):
            if groups.setdefault(group, split) != split:
                raise ValueError("cross-split sibling")
        if split == "calibration":
            _controls(case["controls"], grid)
        elif "controls" in case:
            raise ValueError("programs forbidden outside calibration")
    if not {"calibration", "heldout"} <= set(groups.values()):
        raise ValueError("missing calibration or heldout split")
    return suite


def _private(path):
    if path.is_symlink() or any(
        path.resolve().is_relative_to(Path(p).resolve())
        for p in (ROOT, "/usr", sys.prefix, sys.base_prefix)
    ):
        raise ValueError("benchmark must be outside shared runtimes and repository")


def _read(path, limit):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("invalid benchmark input")
    return path.read_bytes()


def _plan(suite, script):
    resolved = validate(suite)
    budget = suite["budget"]
    count = sum(c["split"] == "heldout" for c in suite["cases"]) * budget["repeats"]
    calls = count * budget["turns"]
    sources = sorted((ROOT / "data_gen").rglob("*.py")) + [
        ROOT / "ops/cli.py",
        ROOT / "requirements.txt",
    ]
    plan = {
        "suite": suite,
        "sampled_values": {
            original["id"]: {
                axis: case["hidden_values"][axis]
                for axis in original["sample_edits"]["axes"]
            }
            for original, case in zip(suite["cases"], resolved["cases"], strict=True)
            if "sample_edits" in original
        },
        "attempts": count,
        "max_calls": calls,
        "prompt_id": key(session.TOOLS),
        "language": session.VERSION,
        "implementation": key(
            {
                str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
                for p in sources
            }
        ),
    }
    if budget["cents"]:
        if script is not None:
            raise ValueError("mixed transports")
        plan.update(model=live.MODEL, limits=live.limits(calls, budget["cents"]))
        ledger.reserve([], plan["limits"], live.CONTEXT)
    else:
        if not script:
            raise ValueError("missing offline adapter")
        plan["adapter_sha256"] = sha256(script).hexdigest()
    return plan


def freeze(source, root, adapter=None):
    _private(source)
    _private(root)
    suite = loads(_read(source, 4_000_000))
    script = None
    if adapter is not None:
        if adapter.samefile(source) or adapter.suffix != ".py":
            raise ValueError("expected an independent Python adapter")
        script = _read(adapter, 1_000_000)
    plan = _plan(suite, script)
    root.mkdir(mode=0o700)
    plan["location"] = authority.location(root)
    if script:
        (root / "adapter.py").write_bytes(script)
    ledger.durable(root / "frozen.json", plan)
    return {
        "freeze_id": key(plan),
        "attempts": plan["attempts"],
        "max_calls": plan["max_calls"],
        "cents": suite["budget"]["cents"],
    }


def claim(root, expected, cents, consent):
    _private(root)
    if root.stat().st_mode & 0o077:
        raise ValueError("not private")
    # The digest is order-insensitive but grid execution uses axis order.
    # Restore canonical ordering even if someone reserialized the snapshot.
    plan = loads(
        json.dumps(loads(_read(root / "frozen.json", 32_000_000)), sort_keys=True)
    )
    if key(plan) != expected:
        raise ValueError("changed plan")
    suite = plan["suite"]
    cap = suite["budget"]["cents"]
    if type(cents) is not int or cents != cap or consent is not bool(cap):
        raise ValueError("authorization mismatch")
    script = None if cap else _read(root / "adapter.py", 1_000_000)
    current = {**_plan(suite, script), "location": authority.location(root)}
    if key(current) != expected:
        raise ValueError("changed evaluator, adapter or location")
    # Permanent exclusive claim, including after an interrupted run.
    (root / "claim.json").touch(mode=0o600, exist_ok=False)
    ledger.durable(root / "claim.json", {"freeze_id": expected})
    (root / "run").mkdir(mode=0o700)
    return plan, script
