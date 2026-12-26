"""Mesh STEP exemplars, condense constant-strain tetrahedra onto polynomial modes."""

import math
import sys
from pathlib import Path

import gmsh
import numpy as np

from ..strict import key, loads
from . import attachment, product_worker


def basis(xyz, order):
    x, y, z = xyz.T
    cols = [np.ones(len(x)), x, y, z, x * x, y * y, z * z, x * y, x * z, y * z]
    if order == 3:
        cols.extend(
            [
                x**3,
                y**3,
                z**3,
                x * x * y,
                x * x * z,
                y * y * x,
                y * y * z,
                z * z * x,
                z * z * y,
                x * y * z,
            ]
        )
    elif order != 2:
        raise ValueError("unsupported order")
    return np.column_stack(cols)


def reduce_solid(points, tets, center, scale, order):
    # u at mesh nodes = phi(x,y,z) @ modal coefficients. Integrate the exact
    # T4 strain energy of these nodal displacements with unit Young's modulus.
    shape = basis((points - center) / scale, order)
    size = 3 * shape.shape[1]
    k = np.zeros((size, size))
    total = 0.0
    mu = 1 / 2.6
    d = np.diag([2 * mu] * 3 + [mu] * 3)
    d[:3, :3] += 2 * mu * 0.3 / 0.4
    for start in range(0, len(tets), 256):
        idx = tets[start : start + 256]
        nodes = points[idx]
        coord = nodes[:, 1:] - nodes[:, :1]
        volume = np.abs(np.linalg.det(coord)) / 6
        if not np.all(volume > 1e-14):
            raise ValueError("degenerate assembly tetrahedron")
        p = shape[idx]
        grad = np.linalg.solve(coord, p[:, 1:] - p[:, :1])
        strain = np.zeros((len(idx), 6, size))
        for i in range(3):
            j = (i + 1) % 3
            strain[:, i, i::3] = grad[:, i]
            strain[:, 3 + i, i::3] = grad[:, j]
            strain[:, 3 + i, j::3] = grad[:, i]
        a = strain.reshape(-1, size)
        k += a.T @ ((d @ strain) * volume[:, None, None]).reshape(-1, size)
        total += float(volume.sum())
    return k, total


def run(root, req):
    gmsh.initialize(["assembly-solid"], readConfigFiles=False)
    for name, value in [
        ("General.Terminal", 0),
        ("General.NumThreads", 1),
        ("Mesh.MeshSizeMin", 0.16),
        ("Mesh.MeshSizeMax", 3.5),
        ("Mesh.MeshSizeFromCurvature", 16),
        ("Mesh.MeshSizeExtendFromBoundary", 0),
    ]:
        gmsh.option.setNumber(name, value)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    m = gmsh.model
    results = {}
    for name, record in req["parts"].items():
        gmsh.clear()
        path = root / (name + ".step")
        if attachment.digest(path.read_bytes()) != record["sha256"]:
            raise ValueError("wrong mesh source")
        (body,) = m.occ.importShapes(str(path), format="step")
        m.occ.synchronize()
        product_worker.identify([body], record["signature"])
        exact = m.occ.getMass(*body)
        m.mesh.generate(3)
        ids, xyz, _ = m.mesh.getNodes()
        vertices = np.asarray(xyz).reshape(-1, 3)
        elements = m.mesh.getElementsByType(4)[1].reshape(-1, 4)
        order = np.argsort(ids)
        tets = order[np.searchsorted(ids[order], elements)]
        if not 20 <= len(tets) <= 90000:
            raise ValueError("assembly mesh outside budget")
        center = np.array(record["signature"][1:4])
        scale = np.ptp(vertices, axis=0) / 2
        k, volume = reduce_solid(vertices, tets, center, scale, 3)
        if not math.isclose(volume, exact, rel_tol=0.12):
            raise ValueError("mesh volume mismatch")
        results[name] = {
            "nodes": len(vertices),
            "elements": len(tets),
            "scale": scale.tolist(),
            "center": center.tolist(),
            "tetrahedral_mm3": volume,
            "solid_mm3": exact,
            "unit_stiffness": k.tolist(),
        }
    return {"request_id": key(req), "components": results}


if __name__ == "__main__":
    root = Path("/work")
    (root / "volume.json").write_bytes(attachment.encode(run(root, loads(sys.argv[1]))))
