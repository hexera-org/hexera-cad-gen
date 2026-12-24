"""A single parameter edit on a reviewed synthetic envelope failure."""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from data_gen import ledger
from data_gen.cad import critic
from data_gen.program import number
from data_gen.strict import key, loads

from . import astra_pilot, grid_pilot
from . import autodrive_pilot as pilot
from . import autodrive_review as review

REVIEW = "c99cd3e93d03577960bb7a7db4a9ba0c8e4984ef65a3237e55b0bae1ec7c469b"
PROMPT = (
    'Correct your own failed aircraft drive. Return one JSON object ONLY {"arm":number} in mm with a positive value in increments of 0.1. No other edits. '
    "The two equal rotating links of your parallelogram have length arm. Fixed pivots at (0,0) and (pitch,0); both moving pivots at y=arm at neutral. The entire horn bounding rectangle rotates by the input angle about (pitch,0), even empty corners. "
    "Neutral horn extents relative to pivot: X=-boss_radius..26, Y=-5.2..arm+boss_radius. Full travel ±25 degrees. World X must stay within -30..pitch+42, Y within +/-62. "
    "Leave at least 0.25 mm margin for the swept-box check. Keep arm as long as practical for low reversal play. All other dimensions fixed. Applies at both pitch settings."
)


def prepare(root):
    answers, report = review.restore(root)
    if key(report) != REVIEW:
        raise ValueError("unreviewed repair evidence")
    rejected = [
        i
        for i in range(2)
        if any(
            report["cases"][f"{i}-{p}"]["status"] != "pass"
            for p in pilot.RULES["pitch"]
        )
    ]
    if rejected != [1]:
        raise ValueError("unexpected correction scope")
    public = {
        "dimensions": answers[1]["dimensions"],
        "measured_horn_margin_bound_mm": [
            [pitch, report["cases"][f"1-{pitch}"]["margins_mm"]["horn"]]
            for pitch in pilot.RULES["pitch"]
        ],
    }
    body = grid_pilot._generation_body({"public": public})
    body.update(
        instructions=PROMPT,
        max_output_tokens=4096,
        metadata={
            "data_gen_request": key(["autodrive-repair/1", REVIEW, PROMPT, public])
        },
    )
    return body


def run(root, *, consent, cents):
    pilot._authorize(root, consent, cents)
    with ledger.session(root, pilot.plan(), resume=True) as book:
        if (
            len(book.state["calls"]) != 2
            or book.usage()["unknown"]
            or (root / "correction.json").exists()
        ):
            raise ledger.Halt("correction already attempted or incomplete")
        body = prepare(root)
        ledger.durable(
            root / "correction.json",
            {"review_id": REVIEW, "wire": key(body), "case": 1},
        )
        pilot._submit(book, 1, body)
        book.state["result"]["correction_id"] = key(book.state["calls"][2])
        ledger.checkpoint(book.path, book.state)
        return book.usage()


def apply(answers, change):
    if not isinstance(change, dict) or set(change) != {"arm"}:
        raise ValueError("expected one arm dimension")
    value = number(change["arm"])
    if (
        not 0 < value < answers[1]["dimensions"]["arm"]
        or abs(value * 10 - round(value * 10)) > 1e-8
    ):
        raise ValueError("invalid arm edit")
    updated = deepcopy(answers)
    updated[1]["dimensions"]["arm"] = value
    return updated


def revised(root):
    body = prepare(root)
    state = ledger.restore(root / "ledger.json")
    if (
        len(state["calls"]) != 3
        or state["result"].get("correction_id") != key(state["calls"][2])
        or loads(critic._artifact(root, "correction.json"))
        != {"review_id": REVIEW, "wire": key(body), "case": 1}
    ):
        raise ValueError("unbound correction")
    entry = state["calls"][2]
    astra_pilot._verify_call(entry, body, ["correction", 1], "author")
    return apply(pilot.initial(root), entry["answer"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--send-synthetic", action="store_true")
    parser.add_argument("--approve-cents", type=int)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.root, consent=args.send_synthetic, cents=args.approve_cents)
        )
    )
