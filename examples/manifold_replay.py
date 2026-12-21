"""Offline protocol demo, not a learned policy or a model API call."""

import json
import sys


def propose(request):
    if "previous" not in request:
        # First proposal drills a blind hole that stops short of the main bore.
        return [
            {"id": "block", "op": "add", "shape": ["box", 0, 0, 0, 48, 24, 20]},
            {"id": "boss", "op": "add", "shape": ["z", 24, 12, 19, 11, 7]},
            {"id": "main", "op": "cut", "shape": ["x", -1, 12, 10, 50, 4]},
            {"id": "branch", "op": "cut", "shape": ["z", 24, 12, 15, 16, 3]},
            {
                "id": "relief",
                "op": "cut",
                "shape": ["box", 6, 0, 5, "$relief_length", "$relief_depth", 10],
            },
        ]
    steps = request["previous"]
    if "region:branch" in request["feedback"]["violations"]:
        outlet = next(s for s in steps if s["id"] == "branch")
        fixture = next(r for r in request["spec"]["regions"] if r["id"] == "branch")
        outlet["shape"][3:5] = fixture["shape"][3:5]
    return steps


if __name__ == "__main__":
    print(json.dumps({"program": propose(json.load(sys.stdin))}))
