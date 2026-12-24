import base64
import json
import subprocess
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen import privacy
from data_gen.cad import astra, fit, paired, planning, recipes, session
from data_gen.isolation import ROOT
from data_gen.strict import loads
from ops import mechanical_vision

from .test_session import HOLE, STOCK, TASK


class EngineeringTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = loads((ROOT / "examples/measure-plate.json").read_bytes())
        self.program = loads((ROOT / "examples/measure-program.json").read_bytes())

    def test_vision_transport_sees_real_images_and_no_private_checks(self):
        calls = []

        def send(body):
            calls.append(body)
            self.assertEqual(body["model"], "gpt-6-astra")
            self.assertFalse(body["store"])
            content = body["input"][0]["content"]
            self.assertEqual(len(content), 2 + len(calls))
            self.assertEqual(
                content[-1], {"type": "input_text", "text": "Return one JSON object."}
            )
            self.assertNotIn("secret_witness", content[0]["text"])
            self.assertNotIn("png_hex", content[0]["text"])
            for i, image in enumerate(content[1:-1]):
                self.assertEqual(image["type"], "input_image")
                self.assertEqual(
                    base64.b64decode(image["image_url"].split(",")[1]),
                    (self.root / f"run/turn-2/review/view-{i}.png").read_bytes(),
                )
            reply = (
                {"camera": {"direction": [0, 0, 1], "mode": "compare"}}
                if len(calls) == 1
                else {"verdict": "no_issue_observed"}
            )
            return {
                "model": astra.MODEL,
                "metadata": body["metadata"],
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": json.dumps(reply)}],
                    }
                ],
            }

        actions = iter(
            [{"tool": "build", "program": [STOCK, HOLE]}, {"tool": "submit"}]
        )
        row = session.run(
            TASK,
            self.root / "run",
            lambda _: next(actions),
            "fixture",
            2,
            reviewer=astra.VisionReviewer(send),
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(row["status"], "passed_checks")

    def test_invalid_vision_requests_rejected(self):
        with self.assertRaises(privacy.Halt):
            astra.body({"private": 1})
        with self.assertRaises(ValueError):
            astra.answer({"model": astra.MODEL, "metadata": {}}, {})
        with self.assertRaises(TypeError):
            astra.VisionReviewer(None)

    def test_packet_round_trip_and_image_tampering(self):
        name, brief, _, steps, views = next(mechanical_vision.fixtures())
        self.assertEqual(name, "gear")
        step = mechanical_vision.make(steps, self.root / "gear")
        _, request = mechanical_vision.vision(step, brief, views)
        packet = astra.body(request)
        reply = {
            "metadata": packet["metadata"],
            "model": packet["model"],
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {"type": "output_text", "text": '{"verdict":"unverified"}'}
                    ],
                }
            ],
        }
        self.assertEqual(mechanical_vision.response_label(packet, reply), "uncertain")
        request["images"][0]["png_hex"] += "00"
        with self.assertRaises(ValueError):
            astra.body(request)
        reply["metadata"] = {}
        with self.assertRaises(ValueError):
            mechanical_vision.response_label(packet, reply)

    def test_free_form_translation_is_only_a_proposal(self):
        public = {
            **self.public,
            "brief": "Make the plate as specified. Drill the hole and leave the left edge intact.",
        }
        sentences = self.public["brief"].strip(".").split(". ")

        def planner(stage, request):
            self.assertEqual(stage, "measurements")
            self.assertNotIn("program", request)
            return {"clauses": [sentences[:1], sentences[1:3]]}

        result = planning.translate(public, planner)
        self.assertEqual(result["status"], "requires_review")
        with self.assertRaises(ValueError):
            planning.translate(public, lambda *_: {"clauses": [sentences]})
        partial = planning.translate(public, lambda *_: {"clauses": [sentences, []]})
        self.assertEqual(partial["status"], "incomplete")

    def test_plan_and_milling(self):
        result = planning.assess(self.public, self.program)
        self.assertEqual(result["status"], "sampled", result.get("unresolved"))
        self.assertEqual(
            [r["checks"]["bore:feature1"]["diameter_mm"] for r in result["settings"]],
            [4, 6],
        )
        short = {
            **self.public,
            "brief": self.public["brief"].replace("stickout 8", "stickout 4"),
        }
        blocked = planning.assess(short, self.program)
        self.assertEqual(blocked["status"], "fail")
        self.assertIn("billet_milling", blocked["settings"][0]["attention"])
        off = deepcopy(self.program)
        off[1]["shape"][1] = 15.03
        self.assertEqual(planning.assess(self.public, off)["status"], "fail")

    def test_minimum_section_at_each_setting(self):
        public = {
            **self.public,
            "brief": self.public["brief"] + " Minimum section area 90 mm2 at x=15 mm.",
        }
        result = planning.assess(public, self.program)
        sections = [r["checks"]["required_sections"] for r in result["settings"]]
        self.assertEqual([s["status"] for s in sections], ["pass", "fail"])
        self.assertEqual(
            [round(s["measurements"][0]["area_mm2"]) for s in sections], [96, 84]
        )

    def test_unsupported_requirements_cannot_be_ignored(self):
        self.public["brief"] += " Withstand 4 kN."
        result = planning.assess(self.public, self.program)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("Withstand 4 kN", result["unresolved"])
        with self.assertRaises(ValueError):
            planning.plan({**self.public, "brief": "Plate 31 x 20 x 6 mm."})

    def test_passage_and_keepout(self):
        public = {
            **TASK["public"],
            "parameters": {},
            "brief": "Keep a clear passage diameter 3 mm from (15,10,6) to (15,10,0). Keep material box 2 x 2 x 2 mm at (0,0,0). Keep clearance box 1 x 1 x 1 mm at (15,10,0).",
        }
        result = planning.assess(public, [STOCK])
        self.assertEqual(result["status"], "fail")
        self.assertIn("region:feature0", result["settings"][0]["attention"])
        self.assertIn("region:feature2", result["settings"][0]["attention"])

    def test_two_solid_clearance(self):
        def part(name, shape):
            folder = self.root / name
            folder.mkdir()
            session.measure(
                [{**STOCK, "shape": shape}], [-12, -12, -2, 12, 12, 12], {}, [], folder
            )
            return folder / "preview/part.step"

        sleeve = part("sleeve", ["ring_z", 0, 0, 0, 10, 5, 10])
        pin = part("pin", ["z", 0, 0, -1, 12, 4.5])
        clear = fit.check(sleeve, pin, 0.4)
        self.assertEqual(clear["status"], "clear")
        self.assertAlmostEqual(clear["distance_mm"], 0.5)
        self.assertEqual(
            fit.check(sleeve, pin, 0.6)["status"], "insufficient_clearance"
        )
        clash = fit.check(sleeve, part("oversized", ["z", 0, 0, -1, 12, 6]), 0)
        self.assertEqual(clash["status"], "interference")
        self.assertGreater(clash["overlap_mm3"], 300)

    def test_local_sections_compare_actual_material(self):
        paths = []
        for name, steps in [("part", [STOCK]), ("hole", [STOCK, HOLE])]:
            folder = self.root / name
            folder.mkdir()
            session.measure(steps, TASK["public"]["bounds"], {"radius": 2}, [], folder)
            paths.append(folder / "preview/part.step")
        same, _ = paired.compare(paths[0], paths[0])
        self.assertEqual(same["status"], "inconclusive")
        cut, image = paired.compare(*paths)
        self.assertGreater(cut["removed_pixels"], 0)
        self.assertEqual(cut["added_pixels"], 0)
        self.assertTrue(image.startswith(b"\x89PNG"))
        with self.assertRaises(ValueError):
            paired.sections(paths[0], "0" * 64, cut["queries"])

    def test_shift_both_rasters_and_never_clear_on_failure(self):
        import numpy as np

        report = {
            "step_sha256": "step",
            "bounds_mm": [0, 0, 0, 10, 10, 10],
            "extended": {"review": []},
        }
        masks = np.zeros((3, 3, 192, 192), dtype=bool)
        error = subprocess.CalledProcessError(2, "section")
        with (
            patch.object(paired.viewport, "inspect", return_value=(report, None)),
            patch.object(
                paired, "sections", side_effect=[masks, error, masks, masks]
            ) as worker,
        ):
            result, _ = paired.compare("first", "second")
            self.assertEqual(result["status"], "inconclusive")
            self.assertEqual(result["retry_offset_pixels"], 0.25)
            calls = worker.call_args_list
            self.assertNotEqual(calls[0].args[2], calls[2].args[2])
            self.assertEqual(calls[2].args[2], calls[3].args[2])
            worker.side_effect = error
            with self.assertRaises(subprocess.CalledProcessError):
                paired.compare("first", "second")

    def test_store_rejects_public_directory(self):
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            recipes.catalog(self.root)

    def test_recipe_revalidates_changed_dimensions(self):
        store = self.root / "store"
        store.mkdir(mode=0o700)
        actions = iter(
            [{"tool": "build", "program": [STOCK, HOLE]}, {"tool": "submit"}]
        )
        folder = self.root / "source"
        session.run(TASK, folder, lambda _: next(actions), "test", 2)
        with self.assertRaises(ValueError):
            recipes.save(store, folder)
        identity = recipes.save(store, folder, allow_source=True)["recipe_id"]
        self.assertEqual(recipes.catalog(store)[0]["axes"], {"radius": [2, 3]})
        record = recipes.read(store, identity)
        self.assertNotIn("secret_witness", json.dumps(record))
        task = deepcopy(TASK)
        task["public"]["parameters"]["radius"] = [2.5, 3.5]
        self.assertEqual(
            recipes.reuse(store, identity, task, self.root / "new")["status"],
            "passed_checks",
        )
        task["private"]["regions"][0]["shape"][1] = 18
        self.assertEqual(
            recipes.reuse(store, identity, task, self.root / "wrong")["status"],
            "rejected",
        )
        (store / (identity + ".json")).write_text("{}")
        with self.assertRaises(ValueError):
            recipes.read(store, identity)
