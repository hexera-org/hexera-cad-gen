import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import handoff
from data_gen.strict import loads

from .test_session import HOLE, STOCK, TASK

CLEAR = {"verdict": "no_issue_observed"}
MISS = {
    "verdict": "suspected",
    "code": "missing",
    "panel": "top",
    "image": 0,
    "pixel": [160, 160],
}
CAMERA = {"camera": {"direction": [0, 0, 1], "mode": "depth"}}


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "review"

    def test_detail_repair_and_final_grid(self):
        scope = {"windows": [["box", 11, 6, -1, 8, 8, 8]], "mode": "remove"}
        first = handoff.start(self.root, TASK, [STOCK], scope)
        packet = loads((self.root / first["request"]).read_bytes())
        self.assertNotIn("previous", packet)
        self.assertNotIn("secret_witness", json.dumps(packet))
        self.assertNotIn("windows", json.dumps(packet))
        self.assertNotIn("png_hex", json.dumps(packet))
        self.assertFalse((self.root / "session").exists())
        detail = handoff.resume(self.root, first["ticket"], CAMERA)
        self.assertEqual(detail["status"], "awaiting_reviewer")
        self.assertEqual(handoff.pending(self.root), detail)
        with self.assertRaises(ValueError):
            handoff.resume(self.root, first["ticket"], CLEAR)
        with self.assertRaises(ValueError):
            handoff.resume(self.root, detail["ticket"], CAMERA)
        repair = handoff.resume(
            self.root, detail["ticket"], {**MISS, "image": 1, "panel": "custom"}
        )
        self.assertEqual(repair["status"], "awaiting_author")
        author = loads((self.root / repair["request"]).read_bytes())
        self.assertEqual(author["previous"], [STOCK])
        self.assertEqual(author["feedback"]["review"]["code"], "missing")
        self.assertNotIn("secret_witness", json.dumps(author))
        with self.assertRaises(ValueError):
            handoff.resume(self.root, repair["ticket"], CLEAR)
        revised = handoff.resume(
            self.root, repair["ticket"], {"tool": "edit", "steps": [HOLE]}
        )
        self.assertEqual(revised["status"], "awaiting_reviewer")
        result = handoff.resume(self.root, revised["ticket"], CLEAR)
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual(result["reviews"], 2)
        final = self.root / "session"
        self.assertTrue((final / "model.step").is_file())
        self.assertEqual(
            len(loads((final / "repair-checks/audit.json").read_bytes())["checks"]), 2
        )
        with self.assertRaises(ValueError):
            handoff.resume(self.root, revised["ticket"], CLEAR)

    def test_no_clearance_on_damaged_evidence(self):
        first = handoff.start(self.root, TASK, [STOCK, HOLE])
        packet = self.root / first["request"]
        picture = packet.parent / "view-0.png"
        original = picture.read_bytes()
        picture.write_bytes(original[:-1])
        with self.assertRaises(ValueError):
            handoff.resume(self.root, first["ticket"], CLEAR)
        picture.write_bytes(original)
        packet.write_text("{}")
        with self.assertRaises(ValueError):
            handoff.resume(self.root, first["ticket"], CLEAR)
        self.assertFalse((self.root / "session").exists())

    def test_historical_packet_is_not_replaceable(self):
        first = handoff.start(self.root, TASK, [STOCK, HOLE])
        detail = handoff.resume(self.root, first["ticket"], CAMERA)
        (self.root / first["ticket"] / "view-0.png").unlink()
        with self.assertRaises(ValueError):
            handoff.resume(self.root, detail["ticket"], CLEAR)
        self.assertFalse((self.root / "session").exists())

    def test_damaged_checkpoint_and_concurrent_reply(self):
        import fcntl
        import os

        first = handoff.start(self.root, TASK, [STOCK, HOLE])
        lock = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                handoff.resume(self.root, first["ticket"], CLEAR)
        finally:
            os.close(lock)
        path = self.root / "state.json"
        state = loads(path.read_bytes())
        state["task"]["private"]["regions"] = []
        path.write_text(json.dumps(state))
        with self.assertRaises(ValueError):
            handoff.resume(self.root, first["ticket"], CLEAR)

    def test_hidden_rejection_is_terminal(self):
        off = {**HOLE, "shape": ["z", 16, 10, -1, 8, "$radius"]}
        first = handoff.start(self.root, TASK, [STOCK, off])
        result = handoff.resume(self.root, first["ticket"], CLEAR)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((self.root / "session/model.step").exists())
        with self.assertRaises(ValueError):
            handoff.resume(self.root, first["ticket"], MISS)

    def test_response_is_bound_to_one_ticket(self):
        starts = [
            handoff.start(folder, TASK, [STOCK, HOLE])
            for folder in (self.root, self.root.parent / "other")
        ]
        a, b = starts
        packet = loads((self.root / a["ticket"] / "astra.json").read_bytes())
        self.assertNotIn("secret_witness", packet["input"][0]["content"][0]["text"])
        reply = {
            "metadata": packet["metadata"],
            "model": packet["model"],
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": json.dumps(CLEAR)}],
                }
            ],
        }
        with self.assertRaises(ValueError):
            handoff.resume(self.root.parent / "other", b["ticket"], reply, api=True)
        self.assertEqual(
            handoff.resume(self.root, a["ticket"], reply, api=True)["status"],
            "passed_checks",
        )
