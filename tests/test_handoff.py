import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import corpus, handoff, session
from data_gen.strict import key, loads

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

    def test_variant_only_repair_repeats_nominal_and_binds_grid(self):
        # Same nominal solid, but the bore drifts at the larger setting.
        moved = {**HOLE, "shape": ["z", "=15+2*(radius-2)", 10, -1, 8, "$radius"]}
        scope = {"windows": [["box", 11, 6, -1, 10, 8, 8]]}
        first = handoff.start(
            self.root, TASK, [STOCK, moved], scope, review_variants=True
        )

        def reply(ticket, decision):
            self.assertEqual(handoff.pending(self.root), ticket)
            return handoff.resume(self.root, ticket["ticket"], decision)

        alt = reply(first, CLEAR)
        body = loads((self.root / alt["ticket"] / "astra.json").read_bytes())
        public = loads(body["input"][0]["content"][0]["text"])
        self.assertEqual(public["spec"]["values"], {"radius": 3})
        self.assertIn("spec.values", body["instructions"])
        self.assertNotIn("secret_witness", json.dumps(public))
        self.assertNotIn("windows", json.dumps(public))
        self.assertFalse((self.root / "session").exists())
        detail = reply(alt, CAMERA)
        author = reply(
            detail, {**MISS, "code": "misplaced", "image": 1, "panel": "custom"}
        )
        request = loads((self.root / author["request"]).read_bytes())
        self.assertEqual(request["feedback"]["review"]["values"], {"radius": 3})
        revised = reply(author, {"tool": "edit", "steps": [HOLE]})
        last = reply(revised, CLEAR)
        result = reply(last, CLEAR)
        self.assertEqual(result["status"], "passed_checks")
        folder = self.root / "session"
        verified, _, _ = corpus._verify(folder)
        before, after = (r["samples"] for r in verified["reviews"])
        self.assertEqual(before[0]["geometry_sha256"], after[0]["geometry_sha256"])
        self.assertNotEqual(before[1]["geometry_sha256"], after[1]["geometry_sha256"])
        audit = loads((folder / "repair-checks/audit.json").read_bytes())["checks"]
        self.assertEqual(audit[0]["symmetric_difference_mm3"], 0)
        self.assertGreater(audit[1]["symmetric_difference_mm3"], 0)
        self.assertEqual(audit[1]["outside_mm3"], 0)
        original = folder / "turn-2/review-1/view-1.png"
        raw = original.read_bytes()
        original.write_bytes(raw[:-1])
        with self.assertRaises(ValueError):
            corpus._verify(folder)
        original.write_bytes(raw)
        (folder / "turn-4/review-1/view-0.png").unlink()
        with self.assertRaises(ValueError):
            corpus._verify(folder)

    def test_variant_suspicion_cannot_be_cleared_by_renaming(self):
        first = handoff.start(self.root, TASK, [STOCK, HOLE], review_variants=True)
        alt = handoff.resume(self.root, first["ticket"], CLEAR)
        author = handoff.resume(self.root, alt["ticket"], MISS)
        renamed = {"tool": "build", "program": [STOCK, {**HOLE, "id": "renamed"}]}
        revised = handoff.resume(self.root, author["ticket"], renamed)
        result = handoff.resume(self.root, revised["ticket"], CLEAR)
        self.assertEqual(result["status"], "review_unverified")
        self.assertFalse((self.root / "session/check-0").exists())

    def test_alternate_digest_mismatch_blocks_export(self):
        grid, spec = session.validate(TASK)
        self.root.mkdir()
        reference = self.root / "source"
        reference.mkdir()
        session.measure([STOCK, HOLE], TASK["public"]["bounds"], grid[0], [], reference)
        digest = loads((reference / "preview/report.json").read_bytes())["step_sha256"]
        result = session.evaluate(
            [STOCK, HOLE],
            grid,
            spec,
            self.root,
            reviewed_geometry={key(grid[0]): digest, key(grid[1]): digest},
        )
        self.assertEqual(
            result, {"status": "unverified", "checked": 2, "stage": "review_replay"}
        )
        self.assertFalse((self.root / "model.step").exists())

    def test_unseen_parameter_combination_still_has_to_pass(self):
        public = {
            **TASK["public"],
            "parameters": {"radius": [2, 3], "offset": [0, 2]},
            "brief": "Plate with a through bore at x=15+offset, y=10.",
        }
        regions = [
            {**r, "shape": [r["shape"][0], "=15+offset", *r["shape"][2:]]}
            for r in TASK["private"]["regions"]
        ]
        task = {**TASK, "public": public, "private": {"regions": regions}}
        # Wrong only at offset=2, radius=2. That setting is not rendered.
        hole = {**HOLE, "shape": ["z", "=15+offset*(radius-2)", 10, -1, 8, "$radius"]}
        ticket = handoff.start(self.root, task, [STOCK, hole], review_variants=True)
        for offset, radius in [(0, 2), (2, 3), (0, 3)]:
            packet = loads((self.root / ticket["request"]).read_bytes())
            self.assertEqual(
                packet["spec"]["values"], {"offset": offset, "radius": radius}
            )
            ticket = handoff.resume(self.root, ticket["ticket"], CLEAR)
        self.assertEqual(ticket["status"], "rejected")
        final = self.root / "session"
        self.assertEqual(loads((final / "result.json").read_bytes())["checked"], 3)
        self.assertFalse((final / "model.step").exists())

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
