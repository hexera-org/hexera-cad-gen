import unittest
from copy import deepcopy
from pathlib import Path

from forge.strict import loads
from forge.topology import signature


class EndpointDiagnostics(unittest.TestCase):
    def test_reindexing_and_endpoint_ablation(self):
        path = Path(__file__).parent / "data/transitions-v6/inputs.jsonl"
        for x in map(loads, path.read_bytes().splitlines()):
            expected = signature(x)
            graph = x["graph"]
            graph["faces"].reverse()
            n = len(graph["faces"])
            for layer in ("incidence", "proximity"):
                graph[layer].reverse()
                for edge in graph[layer]:
                    edge["faces"] = [n - i - 1 for i in edge["faces"]]
            self.assertEqual(signature(x), expected)
            for layer in ("incidence", "proximity"):
                for edge in graph[layer]:
                    edge["faces"] = [0, 0]
            with self.assertRaises(ValueError):
                signature(x)

    def test_degree_preserving_rewire_changes_features(self):
        # Two four-cycles with identical degrees, lengths and face descriptors.
        x = {
            "mesher": {"size_mm": 1},
            "program": [{"op": "cut", "shape": ["z", 0, 0, 0, 2, 0.5]}],
            "edits": [{"index": 0, "replace": None}],
            "graph": {
                "faces": [
                    {"area_mm2": 1.0, "centroid_mm": [i, 0, 1], "edge_uses": 2}
                    for i in (0, 2, 3, 6)
                ],
                "incidence": [
                    {"faces": pair, "length_mm": 1.0}
                    for pair in ((0, 1), (1, 2), (2, 3), (3, 0))
                ],
                "proximity": [
                    {"faces": pair, "distance_mm": 1.0} for pair in ((0, 2), (1, 3))
                ],
            },
        }
        changed = deepcopy(x)
        for edge in changed["graph"]["incidence"] + changed["graph"]["proximity"]:
            edge["faces"] = [{1: 2, 2: 1}.get(i, i) for i in edge["faces"]]
        self.assertNotEqual(signature(x), signature(changed))
        self.assertNotEqual(signature(x), signature({**x, "edits": []}))
        self.assertEqual(
            signature(x),
            signature({**x, "child": changed, "target": "hidden", "label": False}),
        )
