import unittest
from copy import deepcopy

import gmsh

from forge.cases import variants
from forge.graph import face_graph
from forge.policy import experiment
from forge.program import build
from forge.transitions import pre_edit
from test_studio import studio


class Transitions(unittest.TestCase):
    def test_parent_input_independent_of_grader(self):
        d = studio("nozzle")
        cases = list(variants(d))
        parent = cases[0]
        case = deepcopy(cases[-1])

        def data():
            return pre_edit(parent, case, {"faces": []}, experiment(3, True), d["spec"])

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
        from pathlib import Path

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
