"""One-shot blind authoring followed by a separate, offline scoring phase."""

import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import nullcontext
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

import numpy as np

from .. import author, ledger, live
from ..strict import key, loads
from . import corpus, history, holdout, session

ERRORS = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    ArithmeticError,
    RuntimeError,
    OSError,
    subprocess.SubprocessError,
    sqlite3.Error,
    np.linalg.LinAlgError,
)
PASS = "passed_checks"


def _generate(public, folder, budget, book, adapter, row):
    def propose(request):
        row["turns"] += 1
        if book is None:
            return author.adapter(
                [sys.executable, "-I", str(adapter)], request, budget["timeout_seconds"]
            )
        try:
            return live.propose(book, request)
        except TimeoutError:
            raise
        except Exception:  # noqa: BLE001 - no retry, diagnostics or further dispatch
            raise ConnectionError("transport halted") from None

    identity = live.MODEL if book else "offline"
    record, program = session.draft(public, folder, propose, identity, budget["turns"])
    row["status"] = record["status"]
    if record.get("error") in ("TimeoutExpired", "TimeoutError"):
        row["status"] = "timeout"
    invalid = 0
    row["batch_calls"] = 0
    row["explored_programs"] = 0
    row["exploration_measurements"] = 0
    row["exploration_reuses"] = 0
    for i in range(1, record["turns"] + 1):
        path = folder / f"turn-{i}" / "observation.json"
        if path.exists():
            feedback = loads(path.read_bytes())
            row["batch_calls"] += len(feedback.get("results", []))
            candidates = feedback.get("candidates", [])
            row["explored_programs"] += len(candidates)
            row["exploration_measurements"] += feedback.get("measurements", 0)
            row["exploration_reuses"] += feedback.get("reused", 0)
            if (
                feedback.get("invalid_action")
                or any(r.get("invalid_action") for r in feedback.get("results", []))
                or any(r["status"] == "invalid" for r in candidates)
            ):
                invalid += 1
    row["invalid_turns"] = invalid
    if row["status"] == "exhausted" and invalid == record["turns"]:
        row["status"] = "malformed"
    # Never promote a later valid revision over a malformed first action.
    first = None
    path = folder / "revisions.json"
    if path.exists():
        revisions = loads(path.read_bytes())
        events = revisions["events"]
        if events and events[0]["turn"] == 1 and events[0]["action"] == "build":
            first = events[0]["program"]
        row["revisions_id"] = key(revisions)
    row["first_program_id"] = key(first) if first else None
    row["submission_id"] = key(program) if program else None
    return record, program, first


def _trial(task, program, folder):
    """Score a control or first draft without admitting it to the duplicate index."""
    try:
        folder.mkdir(mode=0o700)
        grid, spec = session.validate(task)
        result = session.evaluate(
            program,
            grid,
            spec,
            folder,
            public=task["public"],
            challenge_edits=len(grid) > 1,
        )
        if result["status"] == PASS:
            history.recover(folder / "model.step", replay=True)
        return result["status"]
    except session.FeatureError:
        return "invalid_submission"
    except ERRORS:
        return "unverified"


def _score(case, folder, draft, row, index):
    task = holdout.evaluation(case)
    record, program, first = draft
    if program:
        row["status"] = "unverified"
        try:
            if (
                key(loads((folder / "revisions.json").read_bytes()))
                != row["revisions_id"]
            ):
                raise ValueError("changed revisions")
            result = session.adjudicate(
                task,
                folder,
                record,
                program,
                *session.validate(task),
                progress=row["checks"],
                challenge_edits=row["editable"],
            )
            if result["status"] == PASS:
                report = corpus.add(index, folder)
                copies = {"aligned_copy", "same_step"}
                row.update(
                    design_id=report["design_id"],
                    architecture=report["features"]["architecture"],
                    topology=report["features"]["topology"],
                    duplicate=not report["inserted"]
                    or any(m["relation"] in copies for m in report["matches"]),
                    review=not report["inserted"] or report["disposition"] == "review",
                    truncated=report["truncated"],
                )
            row["status"] = result["status"]
        except ERRORS:
            row["status"] = "unverified"
    if first:
        row["first"] = (
            row["status"]
            if key(first) == row["submission_id"]
            else _trial(task, first, folder / "first")
        )
    else:
        row["first"] = "no_first_build"


def _rate(n, d):
    return {"count": n, "total": d, "rate": n / d if d else None}


def _metrics(rows):
    total = len(rows)
    verified = [r for r in rows if r["status"] == PASS]
    initial = sum(r["first"] == PASS for r in rows)
    broken = [
        r
        for r in rows
        if r["first"] in ("rejected", "invalid_submission", "indistinguishable_edits")
    ]

    def check(name, eligible):
        subset = [r for r in rows if r[eligible]]
        return _rate(sum(r["checks"].get(name, False) for r in subset), len(subset))

    return {
        "outcomes": dict(Counter(r["status"] for r in rows)),
        "first_attempt": _rate(initial, total),
        "first_outcomes": dict(Counter(r["first"] for r in rows)),
        "verified": _rate(len(verified), total),
        "repair_success": _rate(sum(r["status"] == PASS for r in broken), len(broken)),
        "recovered_after_first_failure": _rate(
            sum(r["first"] != PASS for r in verified), total - initial
        ),
        "malformed_attempts": _rate(sum(bool(r["invalid_turns"]) for r in rows), total),
        "nominal": _rate(sum(r["checks"].get("nominal", False) for r in rows), total),
        "edit_grid": check("grid", "editable"),
        "hidden_edit_grid": check("grid", "hidden"),
        "milling_screen": check("milling", "milling_requested"),
        "interface_preservation": check("interfaces", "protected"),
        "architectures": len({r["architecture"] for r in verified}),
        "topologies": len({r["topology"] for r in verified}),
        "duplicate_hits": _rate(sum(r["duplicate"] for r in verified), len(verified)),
        "review": sum(r["review"] for r in verified),
        "truncated": sum(r["truncated"] for r in verified),
        "turns": sum(r["turns"] for r in rows),
        "batch_calls": sum(r["batch_calls"] for r in rows),
        "explored_programs": sum(r["explored_programs"] for r in rows),
        "exploration_measurements": sum(r["exploration_measurements"] for r in rows),
        "exploration_reuses": sum(r["exploration_reuses"] for r in rows),
    }


def _report(state):
    rows, controls = state["attempts"], state["controls"]
    positives = [c for c in controls if c["expected"] == "accept"]
    negatives = [c for c in controls if c["expected"] == "reject"]
    usage = state["usage"]
    metrics = _metrics(rows)
    n = metrics["verified"]["count"]
    # Weight lineages equally within a family, then families equally. Do not
    # reward adding more dimensions or starts to the easiest lineage.
    families = defaultdict(lambda: defaultdict(list))
    for row in rows:
        families[row["family"]][row["lineage"]].append(row["status"] == PASS)
    macro = fmean(
        fmean(fmean(values) for values in family.values())
        for family in families.values()
    )
    return {
        "freeze_id": state["freeze_id"],
        "status": state["status"],
        **metrics,
        "families": len(families),
        "lineages": len({r["lineage"] for r in rows}),
        "family_balanced_verified_rate": macro,
        "false_accept": _rate(
            sum(c["status"] == PASS for c in negatives), len(negatives)
        ),
        "false_reject": _rate(
            sum(c["status"] == "rejected" for c in positives), len(positives)
        ),
        "inconclusive_controls": sum(
            c["status"] not in ("rejected", PASS) for c in controls
        ),
        "conservative_usage": usage,
        "micro_usd_per_verified": usage["micro_usd"] / n
        if usage and n and not usage["unknown"]
        else None,
        "novelty_established": False,
    }


def _schedule(suite):
    attempts, controls = [], []
    for case in suite["cases"]:
        for i, item in enumerate(case.get("controls", [])):
            controls.append(
                {
                    "case": case["id"],
                    "index": i,
                    "expected": item["expected"],
                    "status": "not_run",
                }
            )
        if case["split"] != "heldout":
            continue
        task = holdout.evaluation(case)
        for i in range(suite["budget"]["repeats"]):
            attempts.append(
                {
                    "case": case["id"],
                    "family": case["family"],
                    "lineage": case["lineage"],
                    "repeat": i,
                    "status": "not_run",
                    "first": "not_run",
                    "turns": 0,
                    "batch_calls": 0,
                    "explored_programs": 0,
                    "exploration_measurements": 0,
                    "exploration_reuses": 0,
                    "invalid_turns": 0,
                    "checks": {},
                    "editable": len(session.validate(task)[0]) > 1,
                    "hidden": bool(case.get("hidden_values")),
                    "milling_requested": "billet_milling" in task["private"],
                    "protected": "edit_scopes" in task["private"],
                }
            )
    return attempts, controls


def run(root, freeze_id, cents=0, consent=False):
    plan, script = holdout.claim(root, freeze_id, cents, consent)
    suite = holdout.materialize(plan["suite"], plan["sampled_values"])
    cases = {c["id"]: c for c in suite["cases"]}
    rows, controls = _schedule(suite)
    work = root / "run"
    state = {
        "schema": "data-gen/benchmark-result/1",
        "freeze_id": freeze_id,
        "status": "authoring",
        "attempts": rows,
        "controls": controls,
        "usage": None,
    }

    def save():
        state["summary"] = _report(state)
        ledger.checkpoint(work / "results.json", state)

    save()
    drafts = []
    halted = False
    account = ledger.session(work / "account", plan) if cents else nullcontext()
    with account as book, TemporaryDirectory() as tmp:
        adapter = Path(tmp) / "adapter.py"
        if not book:
            adapter.write_bytes(script)
        for i, row in enumerate(rows):
            folder = work / f"attempt-{i}"
            row["status"] = "interrupted"
            save()
            try:
                draft = _generate(
                    cases[row["case"]]["task"]["public"],
                    folder,
                    suite["budget"],
                    book,
                    adapter,
                    row,
                )
                drafts.append((folder, draft, row))
            except ERRORS:
                row["status"] = "authoring_error"
            if book:
                state["usage"] = book.usage()
                halted = (
                    row["status"] in ("adapter_error", "timeout", "authoring_error")
                    or state["usage"]["unknown"] > 0
                )
            save()
            if halted:
                break

    # No transport exists below this barrier. Held-out solutions stay private.
    state["status"] = "scoring"
    save()
    index = work / "index"
    corpus.initialize(index)
    for folder, draft, row in drafts:
        _score(cases[row["case"]], folder, draft, row, index)
        save()
    for i, row in enumerate(controls):
        case = cases[row["case"]]
        program = case["controls"][row["index"]]["program"]
        row["status"] = _trial(holdout.evaluation(case), program, work / f"control-{i}")
        save()
    calibrated = all(
        c["status"] == (PASS if c["expected"] == "accept" else "rejected")
        for c in controls
    )
    state["status"] = (
        "halted" if halted else "complete" if calibrated else "calibration_failed"
    )
    state["by_family"] = {
        f: _metrics([r for r in rows if r["family"] == f])
        for f in sorted({r["family"] for r in rows})
    }
    save()
    return state["summary"]
