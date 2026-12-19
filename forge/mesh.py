"""Independent checks of serialized first-order tetrahedra, not just element scores."""

import math

import gmsh
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from . import datum
from .containment import check as containment
from .local import screen
from .overlap import check_overlap

# A local pilot screening policy, not a standard or a physical error bound.
VOLUME_LIMIT = 0.01
CENTROID_LIMIT = 0.005


def _components(n, links):
    graph = coo_matrix(
        (np.ones(len(links), dtype=np.int8), (links[:, 0], links[:, 1])), shape=(n, n)
    )
    return int(connected_components(graph, directed=False, return_labels=False))


def _incidence(elements, facets):
    """Identify boundary entities and neighbors, retaining orientation parity."""
    raw = elements[:, facets].reshape(-1, facets.shape[1])
    sorted_ids = np.sort(raw, axis=1)
    entities, first, inverse, counts = np.unique(
        sorted_ids, axis=0, return_index=True, return_inverse=True, return_counts=True
    )
    inverse = inverse.ravel()
    if np.any(counts > 2):
        raise ValueError("non-manifold incidence")
    # A cyclic triangle permutation preserves sign. Swapping any two nodes flips it.
    parity = raw[:, 0] > raw[:, 1]
    if raw.shape[1] == 3:
        parity ^= (raw[:, 0] > raw[:, 2]) ^ (raw[:, 1] > raw[:, 2])
    second = np.flatnonzero(np.arange(len(raw)) != first[inverse])
    paired = first[inverse[second]]
    if np.any(parity[second] == parity[paired]):
        raise ValueError("inconsistent shared orientation")
    links = np.column_stack((second, paired)) // len(facets)
    # Preserve the induced orientation for comparing surface triangles. Two
    # consistently wound skins can still point in opposite directions.
    return raw[first[counts == 1]], _components(len(elements), links), len(entities)


def _oriented(triangles):
    shifted = np.take_along_axis(
        triangles, (triangles.argmin(axis=1)[:, None] + np.arange(3)) % 3, axis=1
    )
    return shifted[np.lexsort(shifted.T[::-1])]


def _vertex_links(surface):
    # Incidence two only proves an edge condition. Each surface vertex must
    # have one fan: its incident triangles induce one cycle around the vertex.
    links = {}
    for a, b, c in surface.tolist():
        for vertex, x, y in ((a, b, c), (b, c, a), (c, a, b)):
            links.setdefault(vertex, {})[x] = y
    for cycle in links.values():
        start = next(iter(cycle))
        current = start
        while current in cycle:
            current = cycle.pop(current)
        if current != start or cycle:
            raise ValueError("non-manifold vertex link")


def tetra_boundary(points, cells, surface):
    """Validate indexed tetrahedra, returning the induced skin and cell volumes."""
    points = np.asarray(points, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("invalid coordinates")
    if len(np.unique(points, axis=0)) != len(points):
        raise ValueError("duplicate node coordinates")
    for table, width in ((cells, 4), (surface, 3)):
        if (
            table.ndim != 2
            or not len(table)
            or table.shape[1] != width
            or table.dtype.kind not in "iu"
            or table.min() < 0
            or table.max() >= len(points)
        ):
            raise ValueError("invalid connectivity")
        ordered = np.sort(table, axis=1)
        if np.any(ordered[:, 1:] == ordered[:, :-1]) or len(
            np.unique(ordered, axis=0)
        ) != len(table):
            raise ValueError("duplicate or collapsed element")
    if len(np.unique(cells)) != len(points):
        raise ValueError("orphan mesh nodes")
    a, b, c, d = points[cells].transpose(1, 0, 2)
    volumes = np.einsum("ij,ij->i", b - a, np.cross(c - a, d - a)) / 6
    if not np.isfinite(volumes).all() or np.any(volumes <= 0):
        raise ValueError("nonpositive or nonfinite signed volume")
    skin, bodies, _ = _incidence(
        cells, np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])
    )
    if bodies != 1:
        raise ValueError("disconnected tetrahedral regions")
    return skin, volumes


def audit_arrays(points, cells, surface, cad):
    """Require one face-connected body and exactly its oriented external skin."""
    points = np.asarray(points, dtype=np.float64)
    skin, volumes = tetra_boundary(points, cells, surface)
    if not np.array_equal(_oriented(skin), _oriented(surface)):
        raise ValueError("surface differs from oriented tetrahedral boundary")
    open_edges, shells, edges = _incidence(surface, np.array([[0, 1], [1, 2], [2, 0]]))
    _vertex_links(surface)
    euler = len(np.unique(surface)) - edges + len(surface)
    if len(open_edges) or shells != cad["shells"] or euler != cad["boundary_euler"]:
        raise ValueError("mesh boundary topology differs from CAD")
    measured = float(volumes.sum())
    center = np.average(points[cells].mean(axis=1), axis=0, weights=volumes)
    lo, hi = np.array(cad["bounds"]).reshape(2, 3)
    if np.any(points.min(axis=0) < lo - 1e-4) or np.any(points.max(axis=0) > hi + 1e-4):
        raise ValueError("mesh outside CAD bounds")
    center_error = float(
        np.linalg.norm(center - cad["center_mm"]) / np.linalg.norm(hi - lo)
    )
    delta = abs(measured / cad["volume_mm3"] - 1)
    if not math.isfinite(delta) or not math.isfinite(center_error):
        raise ValueError("invalid mesh volume comparison")
    return {
        "signed_volume_mm3": measured,
        "relative_volume_error": delta,
        "shells": shells,
        "centroid_mm": center.tolist(),
        "centroid_error_diagonals": center_error,
        "boundary_euler": euler,
        "boundary_triangles": len(surface),
        "volume_limit": VOLUME_LIMIT,
        "centroid_limit": CENTROID_LIMIT,
        "status": "pass"
        if delta <= VOLUME_LIMIT and center_error <= CENTROID_LIMIT
        else "review",
    }


def read_linear(path, expected_nodes):
    """Read what was actually written; node tags need not be contiguous."""
    gmsh.clear()
    gmsh.open(str(path))
    m = gmsh.model.mesh
    tags, xyz, _ = m.getNodes()
    if set(m.getElementTypes(3)) != {4} or set(m.getElementTypes(2)) != {2}:
        raise ValueError("unexpected element types after reload")
    if (
        len(tags) != expected_nodes
        or len(np.unique(tags)) != len(tags)
        or len(m.getDuplicateNodes())
    ):
        raise ValueError("missing or duplicate nodes after reload")
    order = np.argsort(tags)
    ordered = tags[order]

    def read(kind, width):
        ids, nodes = m.getElementsByType(kind)
        index = np.searchsorted(ordered, nodes)
        if np.any(index >= len(tags)) or not np.array_equal(ordered[index], nodes):
            raise ValueError("mesh references unknown nodes")
        return ids, index.reshape(-1, width)

    ids, cells = read(4, 4)
    _, surface = read(2, 3)
    points = xyz.reshape(-1, 3)[order]
    return ordered, points, ids, cells, surface


def audit_file(path, mesh, cad, original, *, case=None, pocket=None):
    ordered, points, ids, cells, surface = read_linear(path, mesh["nodes"])
    m = gmsh.model.mesh
    old_tags, old_points, old_cells, old_surface = original
    # Compare in tag order, not the order of nodes returned by the API.
    old_order = np.argsort(old_tags)
    if not np.array_equal(old_tags[old_order], ordered) or not np.allclose(
        old_points[old_order], points, atol=1e-10, rtol=1e-12
    ):
        raise ValueError("node tags or coordinates changed after reload")
    old_index = np.argsort(old_order)
    for prior, current in ((old_cells, cells), (old_surface, surface)):
        if not np.array_equal(
            np.unique(np.sort(old_index[prior], axis=1), axis=0),
            np.unique(np.sort(current, axis=1), axis=0),
        ):
            raise ValueError("element connectivity changed after reload")
    if len(ids) != mesh["elements"]:
        raise ValueError("element count changed after reload")
    q = m.getElementQualities(ids, "minSICN")
    if not (
        np.isfinite(q).all()
        and q.min() > 0
        and math.isclose(q.min(), mesh["min_sicn"], rel_tol=1e-7)
        and math.isclose(np.quantile(q, 0.01), mesh["p01_sicn"], rel_tol=1e-7)
    ):
        raise ValueError("quality changed after reload")
    report = audit_arrays(points, cells, surface, cad)
    report["overlap"] = check_overlap(points, cells)
    if not math.isclose(report["signed_volume_mm3"], mesh["volume_mm3"], rel_tol=1e-8):
        raise ValueError("integrated volume changed after reload")
    if case is not None:
        report["local"] = screen(points, cells, surface, case["spec"], case["values"])
        report["containment"] = containment(
            points, cells, surface, case["spec"], case["values"]
        )
        if "rectangular_pocket" in case["spec"]:
            coverage = (
                datum.mesh_coverage(points, surface, pocket, case["spec"]["bounds"][5])
                if pocket
                else {"status": "unverified"}
            )
            reverse = report["containment"]
            reverse["rectangular_pocket"] = coverage
            if coverage["status"] == "review" or reverse["status"] == "pass":
                reverse["status"] = coverage["status"]
    return report
