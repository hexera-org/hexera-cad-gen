import math

import numpy as np

from . import sketch


def cylinder_frame(shape):
    z = np.asarray(shape[4:7], dtype=float)
    length = np.linalg.norm(z)
    z /= length
    x = np.cross(np.eye(3)[np.argmin(np.abs(z))], z)
    x /= np.linalg.norm(x)
    return np.column_stack((x, np.cross(z, x), z)), length


def margin(points, shape):
    """Positive strictly inside. Minimum distance to a primitive constraint in mm."""
    kind, x, y, z, *dims = shape
    p = points - [x, y, z]
    if kind in ("profile", "revolve"):
        return sketch.margin(p, shape)
    if kind == "sphere":
        return dims[0] - np.linalg.norm(p, axis=-1)
    if kind == "torus":
        return dims[1] - np.hypot(np.hypot(p[..., 0], p[..., 1]) - dims[0], p[..., 2])
    if kind == "prism":
        radius, height, n, angle = dims
        value = np.minimum(p[..., 2], height - p[..., 2])
        for i in range(n):
            a = math.radians(angle) + (i + 0.5) * math.tau / n
            side = (
                radius * math.cos(math.pi / n)
                - p[..., 0] * math.cos(a)
                - p[..., 1] * math.sin(a)
            )
            value = np.minimum(value, side)
        return value
    if kind == "box":
        return np.minimum(p, dims - p).min(axis=-1)
    if kind == "rotbox":
        w, h, d, angle = dims
        a = math.radians(angle)
        c, s = math.cos(a), math.sin(a)
        u, v = c * p[..., 0] + s * p[..., 1], -s * p[..., 0] + c * p[..., 1]
        return np.minimum(
            np.minimum(w / 2 - abs(u), h / 2 - abs(v)),
            np.minimum(p[..., 2], d - p[..., 2]),
        )
    if kind in ("cylinder", "frustum"):
        axis = np.asarray(dims[:3], dtype=float)
        length = np.linalg.norm(axis)
        direction = axis / length
        t = p @ direction
        radial = np.linalg.norm(p - t[..., None] * direction, axis=-1)
        slope = (dims[-1] - dims[3]) / length
        side = (dims[3] + slope * t - radial) / math.hypot(1, slope)
        return np.minimum(side, np.minimum(t, length - t))
    axis = "xyz".index(kind[-1])
    axial = p[..., axis]
    radial = np.hypot(p[..., (axis + 1) % 3], p[..., (axis + 2) % 3])
    depth = np.minimum(np.minimum(axial, dims[0] - axial), dims[-1] - radial)
    if kind.startswith("ring_"):
        depth = np.minimum(depth, radial - dims[1])
    return depth


def depth(points, probe, envelope):
    want, shape, holes = probe
    value = margin(points, shape)
    for hole in holes:
        value = np.minimum(value, -margin(points, hole))
    if want == "void":
        value = np.minimum(value, margin(points, envelope))
    return value
