import math
import unittest
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import gmsh

from data_gen.cad import (
    attachment,
    face_drive,
    face_tolerance,
    lug_couple,
    lug_finish,
    product_worker,
    thread,
)
from data_gen.strict import key
from ops import flange_access, machined_install


class FinishTests(unittest.TestCase):
    def test_resize_after_losing_land_and_web(self):
        args = (50, 66, 15, 6, 7, 6.5, 0.165, 14, 1.5)
        sharp = face_drive.Profile(4.25, 3.4, 0.044, 0)
        self.assertFalse(face_tolerance.check(sharp, *args)["failures"])
        self.assertIn("tear_out_mpa", lug_finish.check(sharp, *args)["failures"])
        p, total, passed, score = lug_finish.search(*args)
        self.assertEqual(total, 10659)
        self.assertTrue(0 < passed < total and score < 1)
        self.assertEqual(p, face_drive.Profile(4, 3.4, 0.046, 0))
        result = lug_finish.check(p, *args)
        self.assertAlmostEqual(result["loads"]["engagement_mm"], 3.01)
        self.assertAlmostEqual(result["loads"]["web_mm"], 3.674)
        self.assertFalse(result["failures"])
        self.assertIsNone(lug_finish.search(*args, 27)[0])
        with self.assertRaises(ValueError):
            lug_finish.search(50, 68, *args[2:])

    def test_credit_no_negative_loss(self):
        p = face_drive.Profile(3, 3.4, 0.04, -2.1)
        for loss in (-0.01, 3.4):
            with self.assertRaises(ValueError):
                face_tolerance.check(
                    p, 36, 52, 8, 4, 6, 7.5, 0.165, 2.4, 1.5, land_loss=loss
                )
            with self.assertRaises(ValueError):
                lug_couple.equilibrium(
                    20.1, 3600, (0j, 0j), (0, 0), 4375, profile=p, land_loss=loss
                )
        for sign in (-1, 1):
            args = (20.1, sign * 3600, (0j, 0j), (0, 0), 4375)
            sharp = lug_couple.equilibrium(*args, profile=p)
            machined = lug_couple.equilibrium(
                *args, profile=p, land_loss=lug_finish.LAND_LOSS
            )
            self.assertGreater(abs(machined["angle_deg"]), abs(sharp["angle_deg"]))
            self.assertAlmostEqual(machined["moment_nmm"], sign * 3600, places=4)

    def test_threaded_neighbor_requires_complete_separation(self):
        boxes = {
            f"{name}_{i}": [x - 4, -4, -10, x + 4, 4, 10]
            for name in ("bolt", "nut")
            for i, x in enumerate((0, 20))
        }
        req = {
            "signatures": dict.fromkeys(boxes),
            "centers": [[0, 0], [20, 0]],
            "radius": 5.55,
            "bound_threads": True,
        }
        ev = {
            "request_id": key(req),
            "thread_boxes": boxes,
            "stations": [{"upper": {}, "lower": {}} for _ in range(2)],
        }
        self.assertEqual(flange_access.verify(req, ev), [])
        boxes["nut_1"][0] = 5.55
        with self.assertRaisesRegex(ValueError, "unresolved"):
            flange_access.verify(req, ev)
        del boxes["nut_1"]
        with self.assertRaisesRegex(ValueError, "missing threaded"):
            flange_access.verify(req, ev)

    def test_finished_step_and_negative_controls(self):
        p = face_drive.Profile(3, 3.4, 0.04, -2.1)
        dims = {
            "pitch_radius": 18,
            "holes": 4,
            "phase": 45,
            "lug_radius": 3,
            "lug_gap": 0.04,
            "lug_height": 3.4,
            "lug_bottom": 0.4,
            "lug_target_um": 25,
            "lug_inset": -2.1,
        }
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "assembly.step"
            gmsh.initialize(["finished-pair"], readConfigFiles=False)
            try:
                gmsh.option.setNumber("General.Terminal", 0)
                occ = gmsh.model.occ
                hub = (3, occ.addCylinder(0, 0, 0, 0, 0, 7, 26))
                plate = (3, occ.addCylinder(0, 0, -6, 0, 0, 6, 26))
                for x in (-20.1, 20.1):
                    (hub,), _ = occ.fuse(
                        [hub], [(3, occ.addCylinder(x, 0, -3.4, 0, 0, 3.6, 3))]
                    )
                    (plate,), _ = occ.cut(
                        [plate], [(3, occ.addCylinder(x, 0, -3.8, 0, 0, 4, 3.04))]
                    )
                occ.synchronize()
                sig = {
                    k: product_worker.signature([b])[0]
                    for k, b in (("hub", hub), ("plate", plate))
                }
                gmsh.write(str(path))
            finally:
                gmsh.finalize()
            source = path.read_bytes()
            joint = {"hardware_recipe": {"dimensions": dims}}
            raw, rows = machined_install.finish(joint, source, sig)
            path.write_bytes(raw)
            req = {
                "signatures": rows,
                "solids": 2,
                "sha256": attachment.digest(raw),
                "profile": asdict(p),
                "finished": True,
                "offset_controls": True,
                "radius_mm": 20.1,
            }
            data = thread._worker(folder, "cad.face_drive_worker", req, "face.json")
            self.assertAlmostEqual(lug_finish.verify(req, data, dims), 3.1)
            self.assertAlmostEqual(
                data["seat_mm2"], math.pi * (26**2 - 2 * 3.24**2), places=5
            )
            for part, kind, field in (
                ("plate", "Cone", "area_mm2"),
                ("hub", "Torus", "area_mm2"),
                ("plate", "mill", "overcut_mm3"),
                ("hub", "mill", "clear_mm3"),
            ):
                bad = deepcopy(data)
                bad["finish"][part][1][kind][field] = 0.1
                with self.assertRaises(ValueError):
                    lug_finish.verify(req, bad, dims)
            data["finish"]["plate"][0]["Cylinder"]["rims"][0]["center_mm"][2] -= 0.01
            with self.assertRaisesRegex(ValueError, "trim"):
                lug_finish.verify(req, data, dims)
            for um, delta in ((27, 0.004), (30, -0.002)):
                raw, rows = machined_install.finish(
                    joint, source, sig, size_delta=delta
                )
                path.write_bytes(raw)
                req.update(
                    signatures=rows,
                    sha256=attachment.digest(raw),
                    offset_um=um,
                    size_delta_mm=delta,
                )
                data = thread._worker(folder, "cad.face_drive_worker", req, "face.json")
                self.assertAlmostEqual(
                    lug_finish.verify(req, data, dims, offset_um=um, size_delta=delta),
                    3.1,
                )
                with self.assertRaises(ValueError):
                    lug_finish.verify(req, data, dims)
                data["displaced"][0]["offset_mm"] = [0.025, 0]
                with self.assertRaises(ValueError):
                    lug_finish.verify(req, data, dims, offset_um=um, size_delta=delta)
