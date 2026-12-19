"""Exercise all three protocol roles without network access. Not a live model."""

import json
import sys
from pathlib import Path


def replay(role, request):
    example = json.loads(
        (Path(__file__).resolve().parents[1] / "studio" / "guide.json").read_text()
    )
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
        config = {
            r: {
                "identity": "scripted " + r,
                "command": [sys.executable, str(Path(__file__).resolve()), r],
            }
            for r in ("requirements", "author", "challenger")
        }
        doc = json.loads(
            (Path(__file__).resolve().parents[1] / "studio" / "guide.json").read_text()
        )
        (root / "config.json").write_text(json.dumps(config))
        (root / "brief.json").write_text(
            json.dumps({k: doc[k] for k in ("family", "parameters", "brief")})
        )
    else:
        print(json.dumps(replay(role, json.load(sys.stdin))))
