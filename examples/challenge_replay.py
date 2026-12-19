"""Offline whole-program adversary. It never receives the holdout."""

import json
import sys

request = json.load(sys.stdin)
program = request["program"]
if request["turn"] == 1:
    program.append({"op": "cut", "id": "groove", "shape": ["box", 26, 4, 5, 11, 1, 12]})
else:
    program[-1]["shape"][-1] = 14 + request["turn"]
print(json.dumps(program))
