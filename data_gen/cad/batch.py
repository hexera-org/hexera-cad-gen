"""Bounded public previews. Only the sandboxed workers touch the CAD kernel."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

from .. import privacy
from ..run import write
from .language import FeatureError

MAX_CALLS = 4
MAX_FEEDBACK = 12288  # per child, before wire encoding


def _compact(row):
    # The full observation and PNG remain local. Never put a raster mask
    # in a nested text field (including when live images are enabled).
    result = {k: v for k, v in row.items() if k != "sections"}
    if "sections" in row:
        result["sections"] = {
            axis: {k: v for k, v in panel.items() if k != "mask"}
            for axis, panel in row["sections"].items()
        }
    if len(json.dumps(result, allow_nan=False)) <= MAX_FEEDBACK:
        return result
    # Do not let a verbose face page or expanded construction displace
    # other calls. The agent can request full detail with a single inspect.
    summary = {"index": result["index"], "status": result["status"], "truncated": True}
    result["failed"] = [
        name
        for name, check in (row.get("checks") or {}).items()
        if check["status"] != "pass"
    ][:8]
    for name in (
        "tool",
        "values",
        "failed",
        "discovery",
        "facts",
        "sections",
        "ineffective_indices",
        "trial_steps",
        "checks",
        "face_page",
        "edge_page",
        "arc_page",
    ):
        if name not in result:
            continue
        candidate = {**summary, name: result[name]}
        if len(json.dumps(candidate, allow_nan=False)) <= MAX_FEEDBACK:
            summary = candidate
    return summary


def previews(calls, previous, public, root, inspect, regions):
    """Fan out on one snapshot and return in request order, never commit."""
    if not previous or not isinstance(calls, list) or not 2 <= len(calls) <= MAX_CALLS:
        raise ValueError("expected a design and 2..4 independent previews")

    def execute(call, folder):
        try:
            if not isinstance(call, dict) or call.get("tool") not in (
                "inspect",
                "preview",
            ):
                raise ValueError("unsupported batch call")
            query = {"regions": regions, **call}
            privacy.check_payload(query)
            if query["tool"] == "preview":
                query["tool"] = "edit"
            # The ordinary preview path enforces the grid, feature and
            # query budgets. No call can dispatch a second pool or submit.
            _, row = inspect(deepcopy(query), deepcopy(previous), public, folder)
            row["tool"] = call["tool"]
            if call["tool"] == "preview":
                row["trial_steps"] = call["steps"]
            return row
        except FeatureError as exc:
            return {
                "status": "invalid",
                "invalid_action": True,
                "source_index": exc.index,
                "code": exc.code,
                **exc.details,
            }
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            ArithmeticError,
            RecursionError,
            privacy.Halt,
        ):
            return {"status": "invalid", "invalid_action": True}

    def run(item):
        index, call = item
        folder = root / f"call-{index}"
        folder.mkdir(mode=0o700)
        try:
            row = execute(call, folder)
            privacy.check_payload(row)
            # Share gauge definitions once; a child override (even []) wins.
            result = dict(row, index=index)
            if "requested_regions" in result and "regions" not in call:
                result.pop("requested_regions")
            result = _compact(result)
        except Exception:  # noqa: BLE001 - isolate failed previews; never forward diagnostics
            row = {"status": "unverified"}
            result = {"index": index, **row}
        # A failure of the session's own evidence store must still stop it.
        write(folder / "observation.json", row)
        return result

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        results = list(pool.map(run, enumerate(calls)))
    states = {r["status"] for r in results}
    status = "fail" if "fail" in states else "pass"
    if states - {"pass", "fail"}:
        status = "unverified"
    feedback = {"status": status, "results": results}
    if regions:
        if len(json.dumps(regions, allow_nan=False)) <= MAX_FEEDBACK:
            feedback["requested_regions"] = regions
        else:
            feedback["regions_truncated"] = True
    if states == {"invalid"}:
        feedback["invalid_action"] = True
    privacy.check_payload(feedback)
    return feedback
