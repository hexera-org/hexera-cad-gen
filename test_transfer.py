import tempfile
import unittest
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from forge import feature_refine, matched, transfer
from forge.coverage_parts import KINDS, LEVELS, population, verify_geometry
from forge.crosscheck import interfaces
from forge.isolation import ROOT
from forge.local import margin
from forge.patch_volume import measure
from forge.program import resolve
from forge.replication import placed, transform
from forge.responses import conforms, schema
from forge.run import attempt
from forge.strict import key, loads
from forge.transitions import operation

DATA = ROOT / "data/v14"


class TransferTests(unittest.TestCase):
    def test_primitives_and_rigid_frames(self):
        for bad in (
            ["prism", 1, 1, 0, 3, 4, 17, 0],
            ["prism", 1, 1, 0, 3, 4, 4.2, 0],
            ["prism", 1, 1, 0, 3, 4, 5, 181],
            ["torus", 0, 0, 0, 2, 2],
            ["sphere", 0, 0, 0, -1],
        ):
            with self.assertRaises(ValueError):
                resolve(bad, {})
        points = np.random.default_rng(729).uniform(-10, 10, (100, 3))
        for doc, cs in population():
            self.assertTrue(conforms({"program": doc["program"]}, schema("author")))
            shape = cs[0]["steps"][-2]["shape"]
            for p, d in interfaces(shape):
                self.assertAlmostEqual(margin(p, shape), 0, places=9)
                self.assertLess(
                    margin(p + d * 0.001, shape) * margin(p - d * 0.001, shape), 0
                )
            rotated = points[:, [1, 0, 2]].copy()
            rotated[:, 0] *= -1
            for arm, moved in [
                ("rotate_z90", rotated),
                ("translate_x100", points + [100, 0, 0]),
            ]:
                np.testing.assert_allclose(
                    margin(points, shape),
                    margin(moved, transform(shape, arm)),
                    atol=1e-10,
                )

    def test_transfer_inventory_and_disjoint_splits(self):
        report = transfer.ledgers(DATA)
        self.assertEqual(
            (report["geometries"], report["panels"], report["trials"]), (96, 192, 768)
        )
        self.assertEqual(report["equal_volume_nonidentity_edges"], 112)
        self.assertEqual(
            report["fixed_task_choices"]["multiple_cad_passing_actions"], 80
        )
        self.assertEqual(report["translation_size_shortcut"], {"correct": 128})
        splits = report["holdout_indices"]
        self.assertEqual(set(splits), set(KINDS))
        self.assertEqual(
            sorted(i for ids in splits.values() for i in ids), list(range(320))
        )
        grids = {c["child"]: c for _, cs in population() for c in cs}
        owners = {}
        rows = zip(
            *(
                map(loads, (DATA / (n + ".jsonl")).read_bytes().splitlines())
                for n in ("inputs", "outcomes", "lineage")
            ),
            strict=True,
        )
        for i, (x, y, g) in enumerate(rows):
            self.assertIn(i, splits[g["feature_group"]])
            for child in (g["child"], g["parent"], g["root"]):
                self.assertEqual(
                    owners.setdefault(child, g["feature_group"]), g["feature_group"]
                )
            self.assertEqual(
                set(x), {"program", "constraints", "mesher", "graph", "edits"}
            )
            program = x["program"].copy()
            for e in x["edits"]:
                if e["replace"] is None:
                    program.pop(e["index"])
                else:
                    program[e["index"]] = e["replace"]
            self.assertEqual(program, list(map(operation, grids[g["child"]]["steps"])))
            if y["cad"] == "fail":
                self.assertIsNone(y["feature_target"])

    def test_orientation_substitution_and_missing_feature(self):
        panels = transfer.load_panels(DATA)
        _, cs = next(population())
        a = cs[0]
        b = next(
            c
            for c in cs
            if c["values"] == {"x": 0, "angle": 42} and c["kind"] == "probe"
        )
        panel = deepcopy(panels[a["child"], a["contract"], LEVELS[0]])
        with self.assertRaisesRegex(ValueError, "analytical disagreement"):
            verify_geometry(b, panel["trials"][0]["geometry"])
        panel["features"][0]["feature"]["signed_mm3"] *= -1
        with self.assertRaisesRegex(ValueError, "invalid feature"):
            transfer.feature_error(a, panel)
        panel["features"][0] = None
        self.assertIsNone(transfer.feature_error(a, panel))

    def test_independent_mesh_remeasurement(self):
        _, cs = next(pair for pair in population() if pair[0]["family"] == "race")
        c = cs[0]
        p = transfer.load_panels(DATA)[c["child"], c["contract"], LEVELS[0]]
        with tempfile.TemporaryDirectory() as tmp:
            row = attempt(placed(c, "rotate_z90"), Path(tmp), 60, LEVELS[0], True)
            blob = (Path(tmp) / c["id"] / "part.msh").read_bytes()
            actual = measure(blob, row["mesh"]["nodes"], c, p["trials"][2])
            self.assertEqual(actual, p["features"][2])
            self.assertGreater(actual["feature"]["relative_error"], 0.1)
            with self.assertRaisesRegex(ValueError, "unmatched"):
                measure(blob + b"!", row["mesh"]["nodes"], c, p["trials"][2])

    def test_matched_changes_and_refinement(self):
        for name in ("refinement", "matched"):
            folder = DATA / name
            for path, digest in loads((folder / "sha256.json").read_bytes()).items():
                self.assertEqual(
                    sha256((folder / path).read_bytes()).hexdigest(), digest
                )
        folder = DATA / "matched"
        rows = matched.derive(DATA, loads((folder / "measurements.json").read_bytes()))
        for name, table in zip(
            ("inputs", "outcomes", "lineage"), zip(*rows, strict=True), strict=True
        ):
            saved = list(
                map(loads, (folder / (name + ".jsonl")).read_bytes().splitlines())
            )
            self.assertEqual(key(saved), key(table))
        pairs = defaultdict(list)
        for x, y, g in rows:
            pairs[key({k: v for k, v in x.items() if k != "constraints"})].append(
                y["cad"]
            )
        self.assertEqual(len(pairs), 16)
        self.assertTrue(all(sorted(v) == ["fail", "pass"] for v in pairs.values()))
        root = DATA / "refinement"
        data = loads((root / "refined.json").read_bytes())
        feature_refine.verify(DATA, data)
        with ZipFile(root / "meshes.zip") as z:
            self.assertEqual(len(z.namelist()), 32)
            for (_, cs), entry in zip(population(), data["entries"], strict=True):
                for t in entry["trials"]:
                    body = z.read(t["arm"] + "/" + cs[0]["id"] + "/part.msh")
                    self.assertEqual(sha256(body).hexdigest(), t["mesh_sha256"])
        data["entries"][0]["trials"][0]["step_sha256"] = "substituted"
        with self.assertRaisesRegex(ValueError, "changed CAD"):
            feature_refine.verify(DATA, data)
