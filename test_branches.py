import tempfile
import unittest
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from forge import branch_data, paired, yoke_refine
from forge.branches import LEVELS, forks, population
from forge.isolation import ROOT
from forge.run import attempt
from forge.strict import key, loads
from forge.transitions import operation

DATA = ROOT / "data/v13"


class BranchDataTests(unittest.TestCase):
    def test_refined_grid_and_target_mask(self):
        folder = DATA / "refinement"
        digests = loads((folder / "sha256.json").read_bytes())
        for name in ("refined.json", "baseline.zip", "targets.json"):
            self.assertEqual(
                digests[name], sha256((folder / name).read_bytes()).hexdigest()
            )
        data = loads((folder / "refined.json").read_bytes())
        targets = list(yoke_refine.transitions(DATA, data))
        self.assertEqual(
            key(targets), key(loads((folder / "targets.json").read_bytes()))
        )
        self.assertEqual(len(data["entries"]), 30)
        self.assertEqual(len(data["report"]["effects"]), 13)
        self.assertEqual(
            len(targets), 3 * data["report"]["decisions"].get("stable_screen", 0)
        )
        with ZipFile(folder / "baseline.zip") as z:
            self.assertEqual(len(z.namelist()), 30)
            for e in data["entries"]:
                blob = z.read(str(e["size_mm"]) + "/" + e["child"] + ".msh")
                self.assertEqual(
                    sha256(blob).hexdigest(), e["trials"][0]["mesh_sha256"]
                )
        trial = data["entries"][0]["trials"][1]
        trial["step_sha256"] = "substituted"
        with self.assertRaisesRegex(ValueError, "unmatched refined measurement"):
            yoke_refine.verify(DATA, data)

    def test_radius_screen_vetoes_otherwise_stable_change(self):
        def state(volume, value):
            return {
                "facts": {"volume_mm3": volume},
                "mesh_volume_mm3": volume,
                "bore_error": 0.002,
                "physics": {
                    "status": "consistent_discrete",
                    "results": {
                        k: {"direct": {"compliance_nmm": value}} for k in ("p1", "p2")
                    },
                },
            }

        states = {
            (name, h): state(vol, work)
            for name, vol, work in [("a", 100, 10), ("b", 80, 12)]
            for h in LEVELS
        }
        self.assertEqual(
            branch_data.comparison(states, "a", "b")["status"], "stable_screen"
        )
        states["a", 3.0]["bore_error"] = 0.04
        self.assertEqual(
            branch_data.comparison(states, "a", "b")["status"], "ambiguous"
        )
        states["b", 4.0]["physics"] = None
        self.assertEqual(
            branch_data.comparison(states, "a", "b")["status"], "not_measured"
        )

    def test_complete_package_and_lineage(self):
        report = branch_data.ledgers(DATA, verify=True)
        self.assertEqual(report["distinct_geometries"], 72)
        self.assertEqual(report["distinct_panels"], 216)
        self.assertEqual(report["placement_trials"], 864)
        self.assertEqual(report["follow_on_parents"], 24)
        self.assertEqual(
            report["replication"],
            {"replicated_screen": 142, "review": 38, "cad_rejected": 36},
        )
        self.assertEqual(report["cross_solved_meshes"], 142)
        self.assertEqual(report["screened_bores"]["over_limit"], 52)
        self.assertEqual(report["without_identity"]["multiple_cad_passing_actions"], 90)
        self.assertEqual(
            report["fixed_task_choices"]["screen_vs_review_among_cad_passes"], 30
        )
        self.assertFalse(report["physical_validation"] or report["paid_enabled"])

    def test_observable_state_and_counterfactuals(self):
        inputs, outcomes, lineage = (
            list(map(loads, (DATA / (name + ".jsonl")).read_bytes().splitlines()))
            for name in ("inputs", "outcomes", "lineage")
        )
        grid = {c["child"]: c for _, _, cases in population() for c in cases}
        graph = loads((DATA / "graphs.json").read_bytes())
        splits = loads((DATA / "manifest.json").read_bytes())["holdout_indices"]
        self.assertEqual(
            sorted(i for ids in splits.values() for i in ids), list(range(360))
        )
        tasks = defaultdict(set)
        roots = {}
        for i, (x, y, g) in enumerate(zip(inputs, outcomes, lineage, strict=True)):
            self.assertIn(i, splits[g["family"]])
            a, b = g["parent"], g["child"]
            for child in (a, b):
                self.assertEqual(roots.setdefault(child, g["root"]), g["root"])
            self.assertEqual(
                set(x),
                {
                    "program",
                    "graph",
                    "constraints",
                    "edits",
                    "mesher",
                    "structural_setup",
                },
            )
            tasks[a, g["size_mm"]].add(
                key({k: v for k, v in x.items() if k != "edits"})
            )
            self.assertEqual(x["graph"], graph[a])
            self.assertEqual(y["graph"], graph[b])
            program = x["program"].copy()
            for edit in x["edits"]:
                program[edit["index"]] = edit["replace"]
            self.assertEqual(program, list(map(operation, grid[b]["steps"])))
            if g["effect_status"] != "stable_screen":
                self.assertIsNone(y["paired_p2_relative_change"])
            if y["replication"] != "replicated_screen":
                self.assertIsNone(y["discrete_compliance_nmm"]["p2"])
        self.assertEqual(len(tasks), 90)
        self.assertTrue(all(len(v) == 1 for v in tasks.values()))

    def test_forks_are_real_single_feature_edits(self):
        for doc, setup, cases in population():
            groups = list(forks(doc, cases))
            self.assertEqual(len(groups), 5)
            arrivals = Counter()
            for p, options in groups:
                self.assertEqual(options.count(p), 1)
                for c in options:
                    if p != c:
                        arrivals[c["child"]] += 1
                        self.assertEqual(
                            sum(
                                a != b
                                for a, b in zip(p["steps"], c["steps"], strict=True)
                            ),
                            1,
                        )
            self.assertEqual(sum(n == 2 for n in arrivals.values()), 4)
            bad = deepcopy(cases[1])
            bad["spec"]["regions"].pop()
            with self.assertRaisesRegex(ValueError, "context"):
                branch_data.public(cases[0], bad, None, setup, 3.0)

    def test_cannot_restamp_physics_or_omit_a_trial(self):
        rows = list(map(loads, (DATA / "states.jsonl").read_bytes().splitlines()))
        doc, setup, cases = next(population())
        case, original = next(
            (c, r) for c, r in zip(cases, rows, strict=False) if r["physics"]
        )
        for change in ("job", "quantity", "panel", "volume", "radius"):
            row = deepcopy(original)
            if change == "job":
                row["physics"]["job"]["setup"]["force"][0] += 1
            elif change == "quantity":
                row["physics"]["results"]["p2"]["reference"]["compliance_nmm"] *= 10
            elif change == "panel":
                row["panel"]["trials"].pop()
            elif change == "radius":
                row["outcome"]["measurements"]["regions"][2]["minimum_radius_mm"] = None
            else:
                row["facts"]["volume_mm3"] += 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                branch_data.check_state(doc, setup, case, LEVELS[0], row)
                branch_data.bore_errors(case, row["outcome"])

    def test_reimport_and_cross_solve(self):
        _, setup, cases = next(d for d in population() if d[0]["family"] == "ladder")
        case = cases[0]
        with tempfile.TemporaryDirectory() as tmp:
            row = attempt(case, Path(tmp), 60, 4.0, True)
            blob = (Path(tmp) / case["id"] / "part.msh").read_bytes()
            result = paired.measure(blob, setup, row)
            self.assertEqual(result["status"], "consistent_discrete")
            self.assertLess(result["max_relative_difference"], 1e-7)
            with self.assertRaisesRegex(ValueError, "digest"):
                paired.measure(blob + b"!", setup, row)
