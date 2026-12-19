"""P2 displacement on straight P1 geometry, not curved CAD elements."""

import math
from itertools import combinations

import numpy as np
from scipy.sparse import coo_matrix

EDGES = np.array(list(combinations(range(4), 2)))


def enrich(points, cells, faces):
    """One global degree of freedom per physical edge, including shared faces."""
    pairs = np.sort(cells[:, EDGES], axis=2).reshape(-1, 2)
    edges, inverse = np.unique(pairs, axis=0, return_inverse=True)
    midpoints = points[edges].mean(axis=1)
    expanded = np.column_stack((cells, len(points) + inverse.reshape(-1, 6)))
    lookup = {tuple(edge): len(points) + i for i, edge in enumerate(edges)}
    boundary = np.array(
        [
            [lookup[tuple(sorted(edge))] for edge in combinations(face, 2)]
            for face in faces
        ]
    )
    return np.vstack((points, midpoints)), expanded, boundary


def element_blocks(vertices, young, poisson):
    """Integrate lambda div(u)div(v) + 2 mu eps(u):eps(v), without a Voigt map."""
    edges = vertices[:, 1:] - vertices[:, :1]
    volumes = np.linalg.det(edges) / 6
    if not (
        np.isfinite(volumes).all()
        and (volumes > 0).all()
        and math.isfinite(young)
        and young > 0
        and -1 < poisson < 0.5
    ):
        raise ValueError("invalid tetrahedron or constitutive parameters")
    grad = np.linalg.inv(edges).transpose(0, 2, 1)
    grad = np.concatenate((-grad.sum(1, keepdims=True), grad), axis=1)
    mu = young / (2 * (1 + poisson))
    lam = 2 * mu * poisson / (1 - 2 * poisson)
    # The four equal-weight points have exactly the first and second moments
    # of barycentric coordinates. Gradients are linear on this affine map.
    coeff = 1 / math.sqrt(5)
    quadrature = np.eye(4) * coeff + (1 - coeff) / 4
    i, j = EDGES.T
    blocks = np.zeros((len(edges), 10, 3, 10, 3))
    for l in quadrature:
        corners = (4 * l[:, None] - 1) * grad
        mids = 4 * (l[i, None] * grad[:, j] + l[j, None] * grad[:, i])
        g = np.concatenate((corners, mids), axis=1)
        outer = g[:, :, :, None, None] * g[:, None, None, :, :]
        blocks += lam * outer + mu * outer.transpose(0, 1, 4, 3, 2)
        dot = g @ g.transpose(0, 2, 1)
        for axis in range(3):
            blocks[:, :, axis, :, axis] += mu * dot
    return blocks.reshape(-1, 30, 30) * (volumes[:, None, None] / 4), float(
        volumes.sum()
    )


def assemble(points, cells):
    """Return batches of element vertices and node-major DOFs."""
    for offset in range(0, len(cells), 512):
        batch = cells[offset : offset + 512]
        ids = (3 * batch[:, :, None] + np.arange(3)).reshape(-1, 30)
        yield points[batch[:, :4]], ids


def stiffness(points, cells, young, poisson):
    if cells.ndim != 2 or cells.shape[1] != 10 or not len(cells) or len(cells) > 30000:
        raise ValueError("expected a bounded P2 mesh")
    rows = []
    cols = []
    data = []
    total = 0.0
    for vertices, ids in assemble(points, cells):
        blocks, volume = element_blocks(vertices, young, poisson)
        total += volume
        rows.append(np.repeat(ids.astype(np.int32), 30, axis=1).ravel())
        cols.append(np.tile(ids.astype(np.int32), (1, 30)).ravel())
        data.append(blocks.ravel())
    matrix = coo_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))),
        shape=(3 * len(points),) * 2,
    )
    return matrix.tocsr(), total
