"""Whole-panel principal-radius screen for the prescribed rational loft."""

import math
from functools import lru_cache

import numpy as np

from .. import nurbs, skin


@lru_cache(maxsize=64)
def _scale(shape):
    # Bernstein products are convolutions after binomial scaling.
    v, u = shape
    return np.outer(
        [math.comb(v - 1, i) for i in range(v)], [math.comb(u - 1, i) for i in range(u)]
    )


def _mul(x, y):
    result = np.zeros((len(x) + len(y) - 1, x.shape[1] + y.shape[1] - 1))
    for i, a in enumerate(x * _scale(x.shape)):
        for j, b in enumerate(y * _scale(y.shape)):
            result[i + j] += np.convolve(a, b)
    return result / _scale(result.shape)


def _dot(a, b):
    return sum(_mul(x, y) for x, y in zip(a, b, strict=True))


def _polynomials(p):
    # S = X/W, where W depends only on u. Set A=W² S_u, B=W S_v,
    # C=A×B, D=C·C. The second derivative S_vv vanishes. The first
    # and second fundamental forms then give 2H=T/D^(3/2), K=-Q²/D².
    w = p[:1, :, -1]
    x = np.moveaxis(p[..., :3] - p[..., -1:] * nurbs._project(p[0, 0]), 2, 0)
    dw = skin._deriv(w, 1)
    a = [_mul(skin._deriv(q, 1), w) - _mul(q, dw) for q in x]
    b = [skin._deriv(q, 0) for q in x]
    c = [_mul(a[i], b[j]) - _mul(a[j], b[i]) for i, j in ((1, 2), (2, 0), (0, 1))]
    d = _dot(c, c)
    q = _mul(w, _dot(c, [skin._deriv(v, 0) for v in a]))
    t = _mul(
        _mul(_mul(w, w), _dot(b, b)), _dot(c, [skin._deriv(v, 1) for v in a])
    ) - 2 * _mul(_dot(a, b), q)
    return d, t, q


def _subdivide(poly, axis):
    # Split only one parameter interval. No rescaling of the original
    # derivative polynomials is needed when restricting their domains.
    a, b = nurbs._split(np.moveaxis(poly, axis, 0))
    return np.moveaxis(a, 0, axis), np.moveaxis(b, 0, axis)


def screen(steps, radius):
    result = {"status": "unverified", "minimum_mm": radius, "panels": 0, "cells": 0}
    if len(steps) != 1 or steps[0]["shape"][0] != "nurbs":
        return result
    item = nurbs.parse(steps[0]["shape"])
    for index, p in enumerate(item.panels()):
        stack = [(_polynomials(p), 0)]
        while stack:
            (d, t, q), level = stack.pop()
            result["cells"] += 1
            if level > 32 or result["cells"] > 8192:
                return result
            # For opposite-signed principal curvatures the larger absolute
            # value is |H|+sqrt(H²-K). Hence pass iff 2R|H| - R²K < 1.
            low = d.min()
            if (
                low > 0
                and radius * abs(t).max() / low**1.5
                + (radius * abs(q).max() / low) ** 2
                < 1 - 1e-10
            ):
                continue
            dc = d[:: d.shape[0] - 1, :: d.shape[1] - 1]
            if np.any(dc <= 0):
                return result
            tc = t[:: t.shape[0] - 1, :: t.shape[1] - 1]
            qc = q[:: q.shape[0] - 1, :: q.shape[1] - 1]
            if np.any(radius * abs(tc) / dc**1.5 + (radius * qc / dc) ** 2 > 1 + 1e-10):
                return {**result, "status": "fail", "panel_index": index}
            # Bisect the dimension with larger variation relative to the
            # curvature inequality. Extrusions need no axial subdivision.
            scale = max(float(d.max()), 1e-24)
            variation = [
                sum(
                    np.max(abs(np.diff(a, axis=axis))) * (a.shape[axis] - 1) * factor
                    for a, factor in (
                        (d, 1 / scale),
                        (t, radius / scale**1.5),
                        (q, radius / scale),
                    )
                )
                for axis in (0, 1)
            ]
            axis = int(variation[1] >= variation[0])
            halves = [_subdivide(poly, axis) for poly in (d, t, q)]
            stack.extend((part, level + 1) for part in zip(*halves, strict=True))
        result["panels"] += 1
    return {**result, "status": "pass"}
