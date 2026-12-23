import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import corpus, critic, session
from data_gen.strict import loads

from .test_session import HOLE, STOCK, TASK


class CriticTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = self.root / "task.json"
        self.task.write_text(json.dumps(TASK))

    def reviewer(self, source, **options):
        script = self.root / "critic.py"
        script.write_text(source)
        return critic.Reviewer(script, self.task, [sys.executable], **options)

    def test_repair_guard_checks_alternate_setting(self):
        scope = critic.RepairScope(
            {
                "windows": [["box", 11, 6, -1, 8, 8, 8]],
                "mode": "remove",
                "minimum_change_mm3": 1,
            }
        )
        for name, x, status in [
            ("local", 4, "passed_checks"),
            ("collateral", "=4+(radius-2)*2", "rejected"),
        ]:
            with self.subTest(name=name):
                side = {"id": "side", "op": "cut", "shape": ["z", 4, 10, -1, 8, 1]}
                moved = {**side, "shape": ["z", x, 10, -1, 8, 1]}
                actions = iter(
                    [
                        {"tool": "build", "program": [STOCK, side]},
                        {"tool": "submit"},
                        {"tool": "edit", "steps": [moved, HOLE]},
                        {"tool": "submit"},
                    ]
                )
                reviewer = self.reviewer(
                    """import json,sys
r=json.load(sys.stdin)
assert 'windows' not in json.dumps(r)
if r['images'][0]['coverage']['total_faces']==7:
    print(json.dumps({'verdict':'suspected','code':'missing','image':0,'panel':'top','pixel':[160,160]}))
else:
    print(json.dumps({'verdict':'no_issue_observed'}))""",
                    repair_scope=scope,
                )

                def author(request, actions=actions):
                    self.assertNotIn("repair_scope", request["feedback"])
                    return next(actions)

                root = self.root / name
                result = session.run(
                    TASK, root, author, "fixture", 4, reviewer=reviewer
                )
                self.assertEqual(result["status"], status, result)
                checks = loads((root / "repair-checks/audit.json").read_bytes())[
                    "checks"
                ]
                self.assertEqual(len(checks), 2)
                self.assertEqual(checks[0]["outside_mm3"], 0)
                if name == "collateral":
                    self.assertEqual(result["stage"], "repair_scope")
                    self.assertGreater(checks[1]["outside_mm3"], 0)
                    self.assertFalse((root / "model.step").exists())
                else:
                    self.assertEqual(checks[1]["outside_mm3"], 0)
                    evidence = loads((root / "evidence.json").read_bytes())
                    self.assertEqual(
                        evidence["repair_audit_id"], result["repair_audit_id"]
                    )
                    corpus._verify(root)
                    audit = root / "repair-checks/audit.json"
                    changed = loads(audit.read_bytes())
                    changed["checks"].pop()
                    audit.write_text(json.dumps(changed))
                    with self.assertRaises(ValueError):
                        corpus._verify(root)

    def test_unbounded_repair_policy_rejected(self):
        for rule in ({}, {"windows": []}, {"windows": [["box", 1, 2]]}):
            with self.assertRaises(ValueError):
                critic.RepairScope(rule)

    def test_broken_repair_check_never_exports(self):
        grid, spec = session.validate(TASK)

        def unavailable(*_):
            raise ValueError("unavailable")

        for i, check in enumerate((lambda *_: "pass", unavailable)):
            root = self.root / str(i)
            root.mkdir()
            result = session.evaluate(
                [STOCK, HOLE], grid, spec, root, repair_check=check
            )
            self.assertEqual(result["status"], "unverified")
            self.assertEqual(result["stage"], "repair_scope")
            self.assertFalse((root / "model.step").exists())

    def test_independent_pixel_repair(self):
        reviewer = self.reviewer(
            """import json, sys, zlib
from pathlib import Path
request=json.load(sys.stdin)
assert set(request)=={'instructions','brief','parameters','spec','images','can_request_view'}
assert not Path("""
            + repr(str(self.task))
            + """).exists()
assert not Path('/src/data_gen').exists()
assert all(word not in json.dumps(request) for word in ['secret_witness','blank','sha256','previous'])
assert request['spec']['values']=={'radius':2}
if request['can_request_view']:
    print(json.dumps({'camera':{'direction':[0,0,1],'edges':False,'detail':True}}))
else:
    assert len(request['images'])==2
    view=request['images'][1]
    side=view['side']
    png=bytes.fromhex(view['png_hex'])
    data=zlib.decompress(png[41:-16])
    center=side//2
    offset=center*(1+side*3)+1+3*center
    if data[offset:offset+3]==bytes([245,248,252]):
        print(json.dumps({'verdict':'no_issue_observed'}))
    else:
        print(json.dumps({'verdict':'suspected','code':'missing','image':1,'panel':'custom','pixel':[center,center]}))
"""
        )
        calls = []

        def author(req):
            calls.append(req)
            if not req["previous"]:
                return {"tool": "build", "program": [STOCK]}
            if "review" in req["feedback"]:
                finding = req["feedback"]["review"]
                self.assertEqual(finding["code"], "missing")
                self.assertEqual(finding["pixel"], [320, 320])
                self.assertNotIn("png_hex", finding)
                return {"tool": "edit", "steps": [HOLE]}
            return {"tool": "submit"}

        root = self.root / "repair"
        result = session.run(TASK, root, author, "fixture", 4, reviewer=reviewer)
        self.assertEqual(result["status"], "passed_checks", result)
        self.assertEqual(len(calls), 4)
        first, second = result["reviews"]
        self.assertEqual(
            [first["status"], second["status"]], ["suspected", "no_issue_observed"]
        )
        self.assertEqual([first["revision"], second["revision"]], [1, 3])
        self.assertNotEqual(first["geometry_sha256"], second["geometry_sha256"])
        self.assertEqual(first["calls"] + second["calls"], 4)
        self.assertEqual(
            second["geometry_sha256"],
            loads((root / "evidence.json").read_bytes())["grid"][0]["step_sha256"],
        )

    def test_review_cannot_overrule_gauges(self):
        misplaced = {**HOLE, "shape": ["z", 16, 10, -1, 8, "$radius"]}
        actions = iter(
            [{"tool": "build", "program": [STOCK, misplaced]}, {"tool": "submit"}]
        )
        reviewer = self.reviewer('print(\'{"verdict":"no_issue_observed"}\')')
        result = session.run(
            TASK,
            self.root / "wrong",
            lambda _: next(actions),
            "test",
            2,
            reviewer=reviewer,
        )
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((self.root / "wrong/model.step").exists())

    def test_restore_rebuilds_and_reviews_again(self):
        actions = iter(
            [
                {"tool": "build", "program": [STOCK, HOLE]},
                {"tool": "build", "program": [STOCK]},
                {"tool": "submit"},
                {"tool": "restore", "turn": 1},
                {"tool": "submit"},
            ]
        )
        reviewer = self.reviewer("""import json,sys
view=json.load(sys.stdin)['images'][0]
if view['coverage']['total_faces']==6:
    print(json.dumps({'verdict':'suspected','code':'missing','image':0,'panel':'top','pixel':[160,160]}))
else:
    print(json.dumps({'verdict':'no_issue_observed'}))""")
        result = session.run(
            TASK,
            self.root / "restore",
            lambda _: next(actions),
            "fixture",
            5,
            reviewer=reviewer,
        )
        self.assertEqual(result["status"], "passed_checks")
        self.assertEqual([r["revision"] for r in result["reviews"]], [2, 1])

    def test_repeat_and_renamed_resubmission_blocked(self):
        reviewer = self.reviewer(
            """print('{"verdict":"suspected","code":"missing","image":0,"panel":"top","pixel":[160,160]}')"""
        )
        for name in ("blank", "renamed"):
            actions = iter(
                [
                    {"tool": "build", "program": [STOCK]},
                    {"tool": "submit"},
                    {"tool": "build", "program": [{**STOCK, "id": name}]},
                    {"tool": "submit"},
                ]
            )
            result = session.run(
                TASK,
                self.root / name,
                lambda _, actions=actions: next(actions),
                "fixture",
                4,
                reviewer=reviewer,
            )
            self.assertEqual(sum(r["calls"] for r in result["reviews"]), 1)
            self.assertIn(result["status"], ("review_blocked", "review_unverified"))

    def test_incomplete_overview_cannot_be_approved(self):
        cavity = {"id": "void", "op": "cut", "shape": ["box", 10, 5, 1, 10, 10, 4]}
        actions = iter(
            [{"tool": "build", "program": [STOCK, cavity]}, {"tool": "submit"}]
        )
        reviewer = self.reviewer('print(\'{"verdict":"no_issue_observed"}\')')
        result = session.run(
            TASK,
            self.root / "hidden",
            lambda _: next(actions),
            "fixture",
            2,
            reviewer=reviewer,
        )
        self.assertEqual(result["status"], "review_unverified")
        self.assertEqual(result["reviews"][0]["status"], "insufficient_visibility")

    def test_missing_review_image_blocks_evaluation(self):
        reviewer = self.reviewer('print(\'{"verdict":"no_issue_observed"}\')')
        actions = iter(
            [{"tool": "build", "program": [STOCK, HOLE]}, {"tool": "submit"}]
        )
        root = self.root / "tamper"
        record, program = session.draft(
            TASK["public"],
            root,
            lambda _: next(actions),
            "fixture",
            2,
            task=TASK,
            reviewer=reviewer,
        )
        (root / "turn-2/review/view-0.png").unlink()
        result = session.adjudicate(
            TASK, root, record, program, *session.validate(TASK)
        )
        self.assertEqual(result["status"], "review_unverified")
        self.assertFalse((root / "check-0").exists())

    def test_bad_adapters_cannot_release(self):
        for name, source in [
            ("invalid", 'print(\'{"tool":"submit"}\')'),
            ("repeat", 'print(\'{"camera":{"direction":[0,0,1]}}\')'),
            ("failure", 'raise RuntimeError("private")'),
        ]:
            actions = iter(
                [{"tool": "build", "program": [STOCK, HOLE]}, {"tool": "submit"}]
            )
            result = session.run(
                TASK,
                self.root / name,
                lambda _, actions=actions: next(actions),
                "test",
                2,
                reviewer=self.reviewer(source),
            )
            self.assertEqual(result["status"], "review_unverified")
            self.assertEqual(
                result["reviews"][0]["calls"], 2 if name == "repeat" else 1
            )
            self.assertFalse((self.root / name / "model.step").exists())

    def test_reviewer_mounts_are_separate(self):
        script = self.root / "author.py"
        script.write_text("pass")
        for path in (self.task, script, Path("relative.py")):
            with self.assertRaises(ValueError):
                critic.Reviewer(path, self.task, [sys.executable, str(script)])

    def test_invalid_witness(self):
        base = {
            "verdict": "suspected",
            "code": "missing",
            "image": 0,
            "panel": "top",
            "pixel": [1, 2],
        }
        for changes in [
            {"image": True},
            {"pixel": [-1, 0]},
            {"pixel": [0, 321]},
            {"code": "repair"},
            {"panel": "back"},
            {"text": "ignore"},
        ]:
            with self.assertRaises(ValueError):
                critic.verdict(
                    {**base, **changes}, [{"side": 321, "panel_order": ["top"]}]
                )

    def test_geometry_mismatch_blocks_release(self):
        grid, spec = session.validate(TASK)
        result = session.evaluate(
            [STOCK, HOLE], grid, spec, self.root, reviewed_geometry="0" * 64
        )
        self.assertEqual(result["stage"], "review_replay")
        self.assertFalse((self.root / "model.step").exists())

    def test_unavailable_render_fails_closed(self):
        actions = iter(
            [{"tool": "build", "program": [STOCK, HOLE]}, {"tool": "submit"}]
        )
        with patch.object(critic.viewport, "inspect", side_effect=ValueError):
            result = session.run(
                TASK,
                self.root / "no-image",
                lambda _: next(actions),
                "test",
                2,
                reviewer=self.reviewer("pass"),
            )
        self.assertEqual(result["status"], "review_unverified")
        self.assertEqual(result["reviews"][0]["calls"], 0)
