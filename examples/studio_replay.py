"""Exercise all three protocol roles without network access. Not a live model."""

import json
import sys
from pathlib import Path


def replay(role, request, example):
    if role == "requirements":
        return {"spec": example["spec"], "interfaces": ["block", "corner", "channel"]}
    if role == "author":
        if "feedback" not in request:
            example["program"][1]["shape"] = ["cylinder", 10, 12, -4, 0, 0, 24, 3]
        return example["program"]
    if role == "challenger":
        return example["edits"]
    raise ValueError("unknown role")


if __name__ == "__main__":
    role = sys.argv[1]
    if role == "setup":
        root = Path(sys.argv[2])
        root.mkdir(parents=True, exist_ok=False)
        doc = json.loads(
            (Path(__file__).resolve().parents[1] / "studio" / "guide.json").read_text()
        )
        config = {}
        for r, field in [
            ("requirements", "spec"),
            ("author", "program"),
            ("challenger", "edits"),
        ]:
            fixture = (root / (r + ".json")).resolve()
            fixture.write_text(json.dumps({field: doc[field]}))
            config[r] = {
                "identity": "scripted " + r,
                "command": [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    r,
                    str(fixture),
                ],
            }
        limits = {
            "calls": 5,
            "tokens": 60000,
            "micro_usd": 120000,
            "input_rate": 1,
            "output_rate": 2,
            "max_output": 8192,
        }
        (root / "config.json").write_text(
            json.dumps({"roles": config, "limits": limits})
        )
        (root / "brief.json").write_text(
            json.dumps({k: doc[k] for k in ("family", "parameters", "brief")})
        )
    else:
        print(
            json.dumps(
                replay(
                    role,
                    json.load(sys.stdin),
                    json.loads(Path(sys.argv[2]).read_text()),
                )
            )
        )
