import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import corpus, history, invention, milling, session
from data_gen.run import attempt
from data_gen.strict import loads

from .test_integrity import PLATE, probe
from .test_session import HOLE, STOCK, TASK

TOOL = {
    "id": "reach_floor",
    "tip_mm": [15, 10, 1],
    "from": ["zmax"],
    "cutter_radius_mm": 2,
    "stickout_mm": 6,
    "holder_radius_mm": 5,
    "holder_clearance_mm": 0.25,
}
SEAT = ["z", 15, 10, 1, 6, 3]
SEALED = ["box", 2, 2, 2, 4, 4, 2]


def check(*cuts, **changes):
    return probe([PLATE, *cuts], billet_milling={"access": [{**TOOL, **changes}]})[
        "checks"
    ]["billet_milling"]


class MillingTests(unittest.TestCase):
    def test_auto_discovers_the_only_open_side_and_holder_interference(self):
        row = check(SEAT, **{"from": "auto"})
        routes = row["targets"][TOOL["id"]]["routes"]
        self.assertEqual(set(routes), milling.SIDES)
        self.assertEqual(
            [s for s, r in routes.items() if r["status"] == "pass"], ["zmax"]
        )
        self.assertEqual(row["directions"]["clear_sides"], ["zmax"])
        blocked = check(SEAT, **{"from": "auto", "stickout_mm": 4.25})
        self.assertEqual(blocked["status"], "fail")
        top = blocked["targets"][TOOL["id"]]["routes"]["zmax"]
        self.assertEqual(top["segments"]["holder"]["status"], "fail")

    def test_auto_is_bounded_and_does_not_override_explicit_sides(self):
        targets = [{**TOOL, "id": f"tip{i}", "from": "auto"} for i in range(5)]
        bounds = TASK["public"]["bounds"]
        with self.assertRaises(ValueError):
            milling.contract({"access": targets}, {}, bounds)
        resolved = milling.contract({"access": targets[:4]}, {}, bounds)
        self.assertEqual(resolved["access"][0]["from"], sorted(milling.SIDES))
        self.assertEqual(targets[0]["from"], "auto")
        self.assertEqual(check(SEAT, **{"from": ["zmin"]})["status"], "fail")
        with self.assertRaises(ValueError):
            milling.contract(
                {"access": [{**TOOL, "from": "auto", "tip_mm": [15, 10, 0]}]},
                {},
                bounds,
            )

    def test_joint_access_must_fit_direction_budget(self):
        top = {**TOOL, "from": ["zmin", "zmax"]}
        bottom = {**top, "id": "back", "tip_mm": [6, 10, 5]}
        policy = {"access": [top, bottom], "max_directions": 1}
        shapes = [PLATE, SEAT, ["z", 6, 10, -1, 6, 3]]
        row = probe(shapes, billet_milling=policy)
        report = row["checks"]["billet_milling"]
        self.assertEqual(row["status"], "fail")
        self.assertTrue(all(t["status"] == "pass" for t in report["targets"].values()))
        self.assertEqual(report["directions"]["lower_bound"], 2)
        policy["max_directions"] = 2
        row = probe(shapes, billet_milling=policy)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(
            row["checks"]["billet_milling"]["directions"]["clear_sides"],
            ["zmax", "zmin"],
        )
        policy["max_directions"] = 1
        shapes[-1] = ["z", 6, 10, -1, 8, 3]
        row = probe(shapes, billet_milling=policy)
        self.assertEqual(
            row["checks"]["billet_milling"]["directions"]["clear_sides"], ["zmax"]
        )

    def test_uncertain_route_is_not_a_pass_or_proven_obstruction(self):
        clear = {"status": "pass"}
        rows = {
            "top": {"routes": {"zmax": clear}},
            "bottom": {"routes": {"zmin": clear, "zmax": {"status": "unverified"}}},
        }
        self.assertEqual(milling._directions(rows, 1)["status"], "unverified")
        self.assertEqual(milling._directions(rows, 2)["status"], "pass")

    def test_goal_requires_tool_access_before_authoring(self):
        for i, private in enumerate(
            (TASK["private"], {**TASK["private"], "billet_milling": {}})
        ):
            with TemporaryDirectory() as tmp, self.subTest(i=i):
                answers = iter([TASK["public"], private])
                result = invention.generate(
                    "Invent a mount",
                    Path(tmp) / "trial",
                    lambda *_, seq=answers: next(seq),
                    "test",
                    4,
                    billet_milling=True,
                )
                self.assertEqual(result["status"], "invalid_plan")
                self.assertEqual(result["stage"], "checks")

    def test_measured_repair_restores_clearance_without_losing_required_material(self):
        public = {**TASK["public"], "parameters": {}}
        tool = {**TOOL, "stickout_mm": 4.25}
        stock = [STOCK, {"id": "seat", "op": "cut", "shape": SEAT}]

        def relief(radius):
            return [{"id": "entry", "op": "cut", "shape": ["z", 15, 10, 5, 2, radius]}]

        action = {
            "tool": "repair",
            "regions": [
                {
                    "id": "keep",
                    "expect": "material",
                    "shape": ["ring_z", 15, 10, 5, 1, 6, 8],
                }
            ],
            "patches": [relief(7), relief(5.5)],
            "billet_milling": {"access": [tool]},
        }
        with TemporaryDirectory() as tmp:
            chosen, report = session.act(action, stock, public, Path(tmp))
            self.assertEqual(report["selected"], 2)
            self.assertEqual(chosen, stock + relief(5.5))
            self.assertEqual(
                report["trials"][0]["fractions"][0]["access:reach_floor"], 1
            )
            self.assertFalse(report["trials"][1]["eligible"])
            self.assertEqual(report["status"], "pass")

    def test_sealed_void_is_process_specific_and_vented_void_is_not_sealed(self):
        self.assertEqual(probe([PLATE, SEALED])["status"], "pass")
        row = probe([PLATE, SEALED], billet_milling={})
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["checks"]["billet_milling"]["sealed_cavities"], 1)
        vent = ["z", 4, 4, 3, 4, 1]
        self.assertEqual(
            probe([PLATE, SEALED, vent], billet_milling={})["status"], "pass"
        )
        row = check(SEALED, vent, tip_mm=[4, 4, 2])
        self.assertEqual(row["sealed_cavities"], 0)
        self.assertEqual(row["status"], "fail")

    def test_full_sweep_finds_obstruction_and_holder_can_enter_wide_recess(self):
        row = check(SEAT, stickout_mm=4.25)
        route = row["targets"]["reach_floor"]["routes"]["zmax"]
        self.assertEqual(row["status"], "fail")
        self.assertEqual(route["segments"]["cutter"]["status"], "pass")
        holder = route["segments"]["holder"]
        self.assertAlmostEqual(holder["violation_mm3"], math.pi * (5.25**2 - 3**2))
        self.assertAlmostEqual(holder["largest_centroid_mm"][2], 5.5)
        self.assertEqual(
            check(SEAT, ["z", 15, 10, 5, 2, 6], stickout_mm=4.25)["status"], "pass"
        )
        self.assertEqual(
            check(SEAT, ["z", 15, 10, 5, 2, 5.1], stickout_mm=4.25)["status"], "fail"
        )
        self.assertEqual(check(SEAT, stickout_mm=5)["status"], "fail")

    def test_alternatives_are_or_within_each_target_but_all_targets_are_required(self):
        both = {**TOOL, "from": ["zmin", "zmax"]}
        row = check(SEAT, **both)
        self.assertEqual(row["status"], "pass")
        routes = row["targets"]["reach_floor"]["routes"]
        self.assertEqual(routes["zmin"]["status"], "fail")
        self.assertEqual(routes["zmax"]["status"], "pass")
        blocked = {**TOOL, "id": "second", "tip_mm": [6, 10, 1]}
        row = probe([PLATE, SEAT], billet_milling={"access": [both, blocked]})
        self.assertEqual(row["status"], "fail")

    def test_reject_subtolerance_interference_instead_of_rounding_to_clear(self):
        self.assertEqual(check(SEAT, cutter_radius_mm=3)["status"], "pass")
        self.assertNotEqual(check(SEAT, cutter_radius_mm=3 + 1e-8)["status"], "pass")

    def test_closed_contract_and_bounds(self):
        for change in (
            {"tip_mm": [1, 2]},
            {"tip_mm": [0, 0, 6]},
            {"tip_mm": [15, 10, "=1/0"]},
            {"stickout_mm": 0.25},
            {"holder_radius_mm": 1},
            {"holder_clearance_mm": 0},
            {"from": ["zmax", "zmax"]},
            {"from": ["normal"]},
            {"cutter_radius_mm": True},
            {"extra": 0},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(SEAT, **change)
        for rule in (
            None,
            [],
            {"access": []},
            {"access": [TOOL, TOOL]},
            {"access": [{**TOOL, "id": f"w{i}"} for i in range(25)]},
        ):
            with self.assertRaises(ValueError):
                probe([PLATE], billet_milling=rule)

    def test_private_policy_tracks_edits_replays_and_stays_out_of_public_history(self):
        task = deepcopy(TASK)
        task["private"]["billet_milling"] = {
            "access": [{**TOOL, "tip_mm": ["=15+radius-2", 10, 1]}]
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            requests = []

            def agent(req):
                requests.append(req)
                if not req["previous"]:
                    return {"tool": "build", "program": [STOCK, HOLE]}
                return {"tool": "submit"}

            result = session.run(task, root, agent, "offline", 2)
            self.assertEqual(result["status"], "passed_checks")
            self.assertNotIn("reach_floor", str(requests))
            self.assertNotIn(
                "reach_floor", str(history.recover(root / "model.step", replay=True))
            )
            self.assertFalse(result["manufacturing_qualified"])
            for i in range(2):
                row = loads((root / f"check-{i}/report.json").read_bytes())
                target = row["checks"]["billet_milling"]["targets"]["reach_floor"]
                self.assertEqual(target["tip_mm"][0], 15 + i)
            index = Path(tmp) / "index"
            corpus.initialize(index)
            self.assertTrue(corpus.add(index, root)["inserted"])

    def test_missing_segment_fails_closed(self):
        task = deepcopy(TASK)
        task["private"]["billet_milling"] = {"access": [TOOL]}

        def altered(case, directory, timeout):
            row = attempt(case, directory, timeout)
            routes = row["checks"]["billet_milling"]["targets"]["reach_floor"]["routes"]
            del routes["zmax"]["segments"]["cutter"]
            return row

        with (
            TemporaryDirectory() as tmp,
            patch.object(session, "attempt", side_effect=altered),
        ):
            result = session.evaluate([STOCK, HOLE], *session.validate(task), Path(tmp))
            self.assertEqual(result["status"], "unverified")
            self.assertFalse((Path(tmp) / "model.step").exists())
