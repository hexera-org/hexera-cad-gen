"""Explicit local export of replay-verified editable CAD. Never query the corpus index."""

import json
import os
import re
import stat

from ..strict import key, loads
from . import corpus, language, session

SCHEMA = "data-gen/recipe/1"


def private(root):
    if (
        root.is_symlink()
        or not root.is_dir()
        or root.stat().st_uid != os.getuid()
        or stat.S_IMODE(root.stat().st_mode) != 0o700
    ):
        raise ValueError("expected owner-only recipe directory")


def save(root, folder, *, allow_source=False):
    if allow_source is not True:
        raise ValueError("explicit source export required")
    private(root)
    result, history, _ = corpus._verify(folder)
    source = history["source"]
    program = source["program"]
    if key(program) != result["program_id"]:
        raise ValueError("unbound recipe")
    recipe = {
        "schema": SCHEMA,
        "language": language.VERSION,
        "design_id": result["design_id"],
        "evidence_id": result["evidence_id"],
        "program": program,
        "axes": source["axes"],
        "bounds": history["intent"]["bounds"],
        "operations": [s["op"] for s in program],
    }
    if "repair_audit_id" in result:
        first = result["reviews"][0]
        timeline = corpus._json(folder, "revisions.json")["events"]
        before = next(
            (r.get("program") for r in timeline if r["turn"] == first["revision"]), None
        )
        if not before or key(before) != first["program_id"]:
            raise ValueError("unbound repair")
        recipe["repair"] = {
            "before": before,
            "audit_id": result["repair_audit_id"],
            "changed_features": [
                i for i, s in enumerate(program) if i >= len(before) or s != before[i]
            ],
            "removed_ids": sorted(
                {s["id"] for s in before} - {s["id"] for s in program}
            ),
        }
    identity = key(recipe)
    raw = json.dumps(recipe, sort_keys=True, allow_nan=False).encode()
    if len(raw) > 4_000_000:
        raise ValueError("oversized recipe")
    path = root / (identity + ".json")
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {
        "recipe_id": identity,
        "design_id": result["design_id"],
        "repair": "repair" in recipe,
    }


def read(root, identity):
    private(root)
    if not re.fullmatch("[0-9a-f]{64}", identity):
        raise ValueError("invalid recipe ID")
    path = root / (identity + ".json")
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_size > 4_000_000
    ):
        raise ValueError("unsafe recipe")
    recipe = loads(path.read_bytes())
    if (
        key(recipe) != identity
        or recipe["schema"] != SCHEMA
        or recipe["language"] != language.VERSION
    ):
        raise ValueError("changed or incompatible recipe")
    return recipe


def catalog(root):
    private(root)
    rows = []
    for path in sorted(root.glob("*.json")):
        recipe = read(root, path.stem)
        rows.append(
            {
                "recipe_id": path.stem,
                "axes": recipe["axes"],
                "bounds": recipe["bounds"],
                "operations": recipe["operations"],
                "repair": "repair" in recipe,
            }
        )
    return rows


def reuse(root, identity, task, output):
    recipe = read(root, identity)
    public = task["public"]
    if (
        public["bounds"] != recipe["bounds"]
        or public["parameters"].keys() != recipe["axes"].keys()
    ):
        raise ValueError("incompatible envelope or parameter names")
    actions = iter(
        [{"tool": "build", "program": recipe["program"]}, {"tool": "submit"}]
    )
    return session.run(task, output, lambda _: next(actions), "recipe:" + identity, 2)
