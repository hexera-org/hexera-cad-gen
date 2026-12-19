import json
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import gmsh

from forge.cases import variants
from forge.diagnostics import analyze, read_run
from forge.graph import face_graph
from forge.policy import experiment
from forge.program import build
from forge.strict import loads
from forge.transitions import labels, pre_edit
from test_studio import studio


class Transitions(unittest.TestCase):
    def test_published_ledgers_are_paired_and_family_disjoint(self):
        data = Path(__file__).parent / "data"
        folder = data / "transitions-v5"
        report = loads((folder / "manifest.json").read_bytes())
        ledgers = {}
        for name, digest in report["sha256"].items():
            raw = (folder / (name + ".jsonl")).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), digest)
            ledgers[name] = list(map(loads, raw.splitlines()))
            self.assertEqual(len(ledgers[name]), report["rows"])
        groups = ledgers["lineage"]
        children = {}
        for family, indices in report["holdout_indices"].items():
            self.assertEqual(
                indices, [i for i, r in enumerate(groups) if r["family"] == family]
            )
            for i in indices:
                self.assertEqual(
                    children.setdefault(groups[i]["child"], family), family
                )
        self.assertEqual(len(children), report["graphs"])
        graphs = {
            g["child"]: y["graph"]
            for g, y in zip(groups, ledgers["outcomes"], strict=True)
        }
        offset = 0
        runs = []
        for h in (3, 6, 15):
            path = data / f"forge-v5-{h}.zip"
            with ZipFile(path) as z:
                manifest = loads(z.read("manifest.json"))
            rows = read_run(path)
            runs.append(rows)
            specs = {d["family"]: d["spec"] for d in manifest["documents"]}
            parents = {
                c["child"]: c for c in manifest["cases"] if c["kind"] == "nominal"
            }
            for c, r in zip(manifest["cases"], rows, strict=True):
                self.assertEqual(groups[offset]["step_sha256"], r["step_sha256"])
                expected = pre_edit(
                    parents[c["parent"]],
                    c,
                    graphs[c["parent"]],
                    r["experiment"],
                    specs[c["family"]],
                    version=manifest["version"],
                )
                self.assertEqual(loads(json.dumps(expected)), ledgers["inputs"][offset])
                self.assertEqual(
                    labels(r, graphs[c["child"]]), ledgers["outcomes"][offset]
                )
                offset += 1
        self.assertEqual(offset, report["rows"])
        self.assertEqual(
            analyze(runs), loads((data / "diagnostics-v5.json").read_bytes())
        )

    def test_parent_input_independent_of_grader(self):
        d = studio("nozzle")
        cases = list(variants(d))
        parent = cases[0]
        case = deepcopy(cases[-1])

        def data():
            return pre_edit(
                parent, case, {"faces": []}, experiment(3, True), d["spec"], version=5
            )

        expected = data()
        self.assertEqual(len(expected["edits"]), 1)
        case.update(
            target=None,
            kind="control",
            id="answer",
            family="leak",
            facts={"volume": 1},
            status="pass",
            spec={},
        )
        self.assertEqual(expected, data())
        self.assertEqual(
            set(expected), {"graph", "constraints", "program", "edits", "mesher"}
        )
        self.assertNotIn("selection", expected["mesher"])
        self.assertTrue(
            all(set(step) == {"op", "shape"} for step in expected["program"])
        )
        case["parent"] = "fake"
        with self.assertRaises(ValueError):
            data()

    def test_real_graph(self):
        import tempfile

        gmsh.initialize([], readConfigFiles=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "part.step"
                gmsh.model.add("sample")
                build(next(variants(studio("guide")))["steps"], [])
                gmsh.write(str(path))
                graph = face_graph(path)
                n = len(graph["faces"])
                edges = {
                    tuple(e["faces"])
                    for e in graph["incidence"]
                    if e["faces"][0] != e["faces"][1]
                }
                proximity = {tuple(e["faces"]) for e in graph["proximity"]}
                self.assertFalse(edges & proximity)
                self.assertEqual(len(edges | proximity), n * (n - 1) // 2)
                self.assertTrue(all(e["distance_mm"] >= 0 for e in graph["proximity"]))
                self.assertTrue(
                    any(e["faces"][0] == e["faces"][1] for e in graph["incidence"])
                )
        finally:
            gmsh.finalize()
