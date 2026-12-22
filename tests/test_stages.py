import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import discovery, explore, redesign, session
from data_gen.run import attempt
from data_gen.strict import loads

from .test_integrity import BOUNDS, PLATE, features, probe
from .test_reach import LONG, RECT, SLOT, SPLIT, screen, trial
from .test_redesign import EXAMPLES, ISLAND, PUBLIC, action

EXAMPLE = loads((EXAMPLES / "staged-coverage.json").read_bytes())
QUERY = EXAMPLE["discover_access"]
TOOLS = QUERY["tools"]
FINE = {**LONG, "cutter_radius_mm": 0.75}


class StageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_complementary_sweeps_and_rechecked_entries(self):
        self.assertEqual(EXAMPLE["program"][1]["shape"], SPLIT)
        report = probe([PLATE, SPLIT], discover_access=QUERY)["discovery"]
        first, second = report["plan"]
        self.assertEqual(report["stages"], report["plan"])
        self.assertEqual(report["projected_stock_mm3"], 700)
        for i in range(2):
            self.assertLess(trial(report, i)["coverage"]["fraction"], 0.96)
        self.assertAlmostEqual(first["residual_mm3"], 90.71285090816502)
        self.assertAlmostEqual(second["new_mm3"], 67.68722341647108)
        self.assertAlmostEqual(second["residual_mm3"], 23.02562749169)
        self.assertAlmostEqual(
            second["residual_mm3"], report["stock_checks"][0]["residual_mm3"]
        )
        self.assertEqual(len(report["suggested"]["access"]), 3)
        self.assertEqual(
            probe([PLATE, SPLIT], billet_milling=report["suggested"])["status"], "pass"
        )
        reverse = screen(SPLIT, TOOLS[::-1], 0.96, staged=True)
        self.assertAlmostEqual(reverse["plan"][-1]["fraction"], second["fraction"])
        self.assertLess(reverse["plan"][-1]["new_mm3"], second["new_mm3"])

    def test_nested_and_repeated_sweeps_never_count_twice(self):
        report = screen(RECT, [LONG, FINE, LONG, FINE], 0.99, staged=True)
        self.assertEqual(len(report["stock_checks"]), 11)
        self.assertEqual([s["tool_index"] for s in report["plan"]], [1])
        a, b, c, d = report["stages"]
        self.assertAlmostEqual(a["residual_mm3"], 5 * (4 - math.pi) * 4)
        self.assertAlmostEqual(b["residual_mm3"], 5 * (4 - math.pi) * 0.75**2)
        self.assertEqual(c["new_mm3"], 0)
        self.assertEqual(d["new_mm3"], 0)
        self.assertAlmostEqual(b["new_mm3"], a["residual_mm3"] - b["residual_mm3"])

    def test_exact_arc_floor_and_island(self):
        slot = screen(SLOT, [LONG, FINE], 1, staged=True, maximum_residual_mm3=0)
        self.assertEqual(slot["plan"][0]["residual_mm3"], 0)
        self.assertEqual(slot["plan"][0]["tool_index"], 0)
        island = screen(ISLAND, [LONG, FINE], 0.99, staged=True)
        self.assertEqual(island["projected_stock_mm3"], 2000)
        self.assertAlmostEqual(
            island["plan"][0]["residual_mm3"], 5 * (4 - math.pi) * 0.75**2
        )

    def test_volume_and_entry_limits_are_hard_constraints(self):
        for change in ({"maximum_residual_mm3": 23}, {"single_entry": True}):
            report = screen(SPLIT, TOOLS, 0.96, staged=True, **change)
            self.assertEqual(report["status"], "unverified")
            self.assertNotIn("suggested", report)
        for shape in (SPLIT, RECT):
            row = screen(shape, [LONG, FINE], 0.95, staged=True, maximum_residual_mm3=1)
            self.assertEqual(row["status"], "fail")
            self.assertNotIn("plan", row)

    def test_bad_subset_balances_or_missing_entry_never_pass(self):
        report = probe([PLATE, SPLIT], discover_access=QUERY)["discovery"]
        for fault in ("union", "entry", "mask", "missing", "depth", "budget"):
            data = deepcopy(report)
            if fault == "union":
                # Marginal tool volumes and total still balance after this change.
                for cell, delta in zip(
                    data["stock_cells"], [-1, 1, 1, -1], strict=True
                ):
                    cell["volume_mm3"] += delta
            elif fault == "entry":
                del trial(data)["coverage"]["entries_checked"]
            elif fault == "mask":
                data["stock_cells"][0]["mask"] = True
            elif fault == "missing":
                data["stock_checks"].clear()
            elif fault == "depth":
                trial(data)["depth_mm"] += 0.01
            else:
                data["routes_budgeted"] = 4
            row = discovery.feedback(
                data, TOOLS, BOUNDS, EXAMPLE["program"], query=QUERY
            )
            self.assertEqual(row["status"], "unverified", fault)
            self.assertNotIn("suggested", row)

    def test_tool_change_avoids_edits_at_every_setting(self):
        base = features(PLATE, [*SPLIT[:3], "$height", *SPLIT[4:]])
        public = {**PUBLIC, "parameters": {"height": [1, 1.5, 2]}}
        query = {**action(), "discover_access": QUERY}
        with patch.object(redesign, "proposals") as proposals:
            program, row = session.act(query, base, public, self.root)
        proposals.assert_not_called()
        self.assertEqual(program, base)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["selected"], 0)
        for floor in row["trials"][0]["settings"]:
            self.assertAlmostEqual(
                floor["residual_mm3"], (6 - floor["floor_mm"]) * 4.60512549834
            )
            self.assertEqual([s["tool_index"] for s in floor["plan"]], [0, 1])

    def test_staged_redesign_only_after_proven_defect(self):
        query = {
            **action(),
            "discover_access": {
                **QUERY,
                "tools": [LONG, FINE],
                "maximum_residual_mm3": 0,
            },
        }
        program, row = session.act(query, features(PLATE, RECT), PUBLIC, self.root)
        self.assertEqual(row["selected"], 1)
        self.assertAlmostEqual(row["trials"][1]["round_mm"], 0.8)
        floor = row["trials"][1]["settings"][0]
        self.assertEqual(floor["residual_mm3"], 0)
        self.assertEqual(floor["outside_mm3"], 0)
        self.assertEqual(program[-1]["shape"][0], "arcprofile")

    def test_promotion_rechecks_stock_evidence(self):
        def damage(case, folder, *args, **kwargs):
            row = attempt(case, folder, *args, **kwargs)
            if folder.name == "turn-2":
                row["discovery"]["stock_cells"].clear()
            return row

        compare = {
            "tool": "explore",
            "programs": [features(PLATE, s) for s in (SPLIT, RECT)],
            "regions": action()["regions"],
            "discover_access": QUERY,
        }
        actions = iter(
            [compare, {"tool": "promote", "turn": 1, "index": 0}, {"tool": "submit"}]
        )
        path = self.root / "session"
        with patch.object(explore, "attempt", side_effect=damage):
            _, program = session.draft(
                {**PUBLIC, "brief": "Keep both chambers accessible."},
                path,
                lambda _: next(actions),
                "scripted",
                3,
            )
        first = loads((path / "turn-1/observation.json").read_bytes())["candidates"][0]
        self.assertEqual(first["objectives"]["floor_tool_count"], 2)
        self.assertAlmostEqual(
            first["objectives"]["peak_floor_residual_mm3"], 23.02562749169
        )
        self.assertEqual(
            loads((path / "turn-2/observation.json").read_bytes())["status"],
            "unverified",
        )
        self.assertIsNone(program)

    def test_contract_and_unsupported_geometry(self):
        with patch.object(session, "attempt") as worker:
            for q in (
                {"staged": True},
                {"staged": 1, "minimum_floor_fraction": 0.9},
                {"maximum_residual_mm3": 1},
                {**QUERY, "maximum_residual_mm3": True},
                {**QUERY, "maximum_residual_mm3": -1},
            ):
                with self.assertRaises(ValueError):
                    probe([PLATE, RECT], discover_access={"tools": TOOLS, **q})
            worker.assert_not_called()
        row = probe(
            [PLATE, ["box", 2, 2, 1, 9, 9, 6], ["box", 14, 2, 1, 9, 9, 6]],
            discover_access=QUERY,
        )
        self.assertEqual(row["discovery"]["status"], "unverified")
        self.assertNotIn("suggested", row["discovery"])
