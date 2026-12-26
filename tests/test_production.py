import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np

from data_gen.cad import attachment, slices
from ops import assembly_vision as vision
from ops import cli, production, production_metadata


class ProductionTests(unittest.TestCase):
    def test_draft_links_and_failed_run_are_separate_from_final_review(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = {
                "stage": "inspection",
                "status": "running",
                "drafts": {
                    "Compact": {
                        "cad": "draft.step",
                        "metadata": "installation.json",
                        "recipe": "recipe.json",
                    }
                },
            }
            production.progress(root, result, {})
            page = (root / "index.html").read_text()
            self.assertIn("draft.step", page)
            self.assertIn("installation.json", page)
            self.assertNotIn("review/index.html", page)
            self.assertIn("refresh", page)
            result.update(status="incomplete", reason="model unavailable")
            production.progress(root, result, {})
            self.assertNotIn("refresh", (root / "index.html").read_text())
            self.assertIn("older run", (root / "index.html").read_text())

    def test_live_metadata_workspace_alias_and_failure(self):
        with TemporaryDirectory() as tmp:
            parent = Path(tmp)
            repo = parent / "checkout"
            repo.mkdir()
            old = repo / "artifacts/production-old"
            (old / "review").mkdir(parents=True)
            production.publish(old, repo / "Hexera-Output")
            alias = parent / "Hexera-Output"
            alias.symlink_to("checkout/Hexera-Output")
            live = repo / "Hexera-Run"

            def stop(*args):
                meta = json.loads((live / "metadata.json").read_text())
                self.assertEqual(meta["status"], "running")
                self.assertIn("00", meta["inputs"])
                with self.assertRaisesRegex(ValueError, "already running"):
                    production.run(repo)
                raise ValueError("build fault")

            with (
                patch.object(production, "ROOT", repo),
                patch.object(production.dr, "build_jobs", stop),
                patch.object(
                    production, "inputs", return_value=({"00": {}}, {}, {}, {})
                ),
            ):
                result = production.run(parent)
            self.assertEqual(json.loads((live / "status.json").read_text()), result)
            self.assertEqual(result["status"], "incomplete")
            self.assertIn("older run", (live / "index.html").read_text())
            self.assertIn("build fault", result["reason"])
            self.assertEqual(alias.resolve(), old / "review")

    def test_output_tracks_reviewed_runs_without_replacing_user_files(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            latest = base / "Hexera-Output"
            for name in ("production-one", "production-two"):
                root = base / "artifacts" / name
                (root / "review").mkdir(parents=True)
                production.publish(root, latest)
                self.assertEqual(latest.resolve(), root / "review")
            latest.unlink()
            latest.write_text("unrelated")
            with self.assertRaises(ValueError):
                production.publish(root, latest)
            self.assertEqual(latest.read_text(), "unrelated")

    def test_installed_offsets_reference_supplied_exemplar(self):
        signatures = {"upper_0": [1, 5, 5, 7, 9], "lower_2": [1, -5, -5, -6, 9]}
        rows = production_metadata.placements(signatures)
        self.assertEqual(
            rows["lower_2"], {"file": "upper_0.step", "translation_mm": [-10, -10, -13]}
        )
        signatures["lower_2"][4] += 1
        with self.assertRaisesRegex(ValueError, "non-translational"):
            production_metadata.placements(signatures)

    def test_false_clear_on_formed_keeper_never_overrides_step(self):
        cases = {}
        checks = {}
        for family in vision.FAMILIES:
            cases[family] = {
                "sha256": family,
                "views": [{}, {"image": "shaft"}],
                "finding": "pin visible through shaft",
                "additional": {"keeper": "appears open", "lug": "tip gap visible"},
            }
            checks[family + "-nominal"] = {
                "corners": {
                    "nominal": {
                        "process": {"formed_straight_insertion": "blocked"},
                        "evidence": {"request": {"sha256": family}},
                    }
                }
            }
        visual = {"cases": cases, "status": "reviewed"}
        result = vision.reconcile({"cases": checks}, visual)
        self.assertEqual([v["decision"] for v in result], ["blocked", "blocked"])
        cases["03"]["sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "stale"):
            vision.reconcile({"cases": checks}, visual)

    def test_no_workspace_or_history_needed(self):
        _, jobs, pairs, targets = production.inputs()
        self.assertEqual(set(jobs), set(targets["cases"]))
        self.assertEqual(len(jobs), 4)
        self.assertEqual(pairs["00-nominal"].length, 22)
        self.assertEqual(pairs["03-short"].length, 30)
        self.assertEqual(jobs["03-nominal"][3][2]["dimensions"]["lug_radius"], 4.3)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(FileExistsError):
                production.run(root, root)
            self.assertEqual(list(root.iterdir()), [])

    def test_one_command_reports_hold_and_failure(self):
        for status, code in (("review_package_created", 0), ("incomplete", 1)):
            value = {"status": status, "release": "HOLD"}
            with (
                patch.object(production, "run", return_value=value) as execute,
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(cli.main(["production"]), code)
                self.assertIsNone(execute.call_args.args[1])
                self.assertEqual(json.loads(output.getvalue()), value)

    def test_visual_action_loop(self):
        # Different choices must invoke different tools, not replay a static gallery.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def prepare(study, package, family):
                folder = package / family
                folder.mkdir()
                return (
                    folder,
                    {"sha256": "assembly"},
                    {},
                    {k: {"sha256": k} for k in vision.assembly_scene_worker.PARTS},
                )

            def image(folder, name, part):
                raw = slices.png(np.full((192, 192, 3), len(name), np.uint8))
                (folder / (name + ".png")).write_bytes(raw)
                return {"image": name, "part": part, "sha256": attachment.digest(raw)}

            def render(folder, stem, part, digest, options):
                self.assertEqual(part, digest)
                return image(folder, stem, part)

            answers = iter(("AB", "AC", "AB", "BA", "AC", "CA", "AB"))

            def predict(files, images, questions, options):
                if options == "ABC":
                    self.assertEqual(images.shape, (2, 280, 280, 3))
                return {"predictions": [{"choice": k} for k in next(answers)]}

            with (
                patch.object(vision, "prepare", prepare),
                patch.object(vision, "camera", render),
                patch.object(vision, "cut", lambda ctx, k: image(ctx[0], k, k)),
                patch.object(vision.lv, "weights", return_value=[]),
                patch.object(vision.lv, "infer", predict),
                redirect_stderr(io.StringIO()),
            ):
                result = vision.run(root, root)
            self.assertEqual(result["status"], "reviewed")
            self.assertEqual(result["release"], "HOLD")
            self.assertEqual(len(result["turns"]), 6)
            a, b = result["cases"].values()
            self.assertEqual(a["views"][1]["image"], "keeper")
            self.assertEqual(b["views"][1]["image"], "lug")
            self.assertEqual(a["views"][2]["part"], "pin")
            self.assertEqual(b["views"][2]["part"], "hub")
            self.assertEqual(b["detail_answer"], "unclear")
            for row in (a, b):
                self.assertEqual(
                    {v["image"] for v in row["views"]},
                    {"overview", "detail", "lug", "shaft", "keeper"},
                )

    def test_unavailable_model_and_stale_image(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = (root, {"sha256": "test"}, {}, {})
            with (
                patch.object(vision, "prepare", return_value=ctx),
                patch.object(vision, "camera", return_value={}),
                patch.object(vision.lv, "weights", side_effect=FileNotFoundError),
                patch.object(vision.lv, "infer") as infer,
            ):
                run = vision.run(root, root)
                self.assertEqual(run["status"], "unavailable")
                self.assertIn("checkpoint", run["reason"])
                infer.assert_not_called()
            (root / "overview.png").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "stale"):
                vision.decide(
                    [], [ctx], [{"image": "overview", "sha256": "other"}], ["question"]
                )

    def test_fresh_archive(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "review"
            folder.mkdir()
            (folder / "index.html").write_bytes(b"HOLD")
            with ZipFile(production.archive(root)) as z:
                self.assertEqual(set(z.namelist()), {"index.html", "SHA256SUMS"})
                self.assertIn(attachment.digest(b"HOLD"), z.read("SHA256SUMS").decode())
