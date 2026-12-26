"""Headless STEP sections. OCC measures the faces; pixels are advisory only."""

import math
import struct
import zlib
from itertools import pairwise

import gmsh
import numpy as np

from ..inspect import requirements
from ..local import depth

SIDE = 192
PLANES = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}
# light background, material, forbidden material, missing material
PALETTE = np.array(
    [[245, 248, 252], [39, 65, 91], [222, 64, 40], [0, 182, 197]], dtype=np.uint8
)


def _cut(body, axis, at, origin, width):
    model = gmsh.model
    occ = model.occ
    normal = "xyz".index(axis)
    u, v = PLANES[axis]
    points = []
    for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
        xyz = [0.0] * 3
        xyz[normal] = at
        xyz[u], xyz[v] = origin + width * np.array([a, b])
        points.append(occ.addPoint(*xyz))
    edges = [occ.addLine(points[i - 1], points[i]) for i in range(4)]
    plane = occ.addPlaneSurface([occ.addCurveLoop(edges)])
    faces, _ = occ.intersect([(2, plane)], occ.copy([body]))
    occ.synchronize()
    if any(dim != 2 for dim, _ in faces) or len(faces) > 256:
        raise ValueError("unsupported section")
    return faces


def _raster(faces, axes, origin, pitch, side=SIDE):
    # Even-odd scan conversion: orientation does not matter, including inner wires.
    model = gmsh.model
    if side not in (SIDE, 384, 560):
        raise ValueError("unsupported section resolution")
    pixels = np.zeros((side, side), dtype=bool)
    budget = 32768
    for face in faces:
        flips = np.zeros((side, side + 1), dtype=bool)
        for edge in model.getBoundary([face], oriented=False):
            n = 2 if model.getType(*edge) == "Line" else side + 1
            budget -= n
            if budget < 0:
                raise ValueError("section complexity limit")
            lo, hi = model.getParametrizationBounds(*edge)
            xyz = model.getValue(*edge, np.linspace(lo[0], hi[0], n)).reshape(-1, 3)
            uv = (xyz[:, axes] - origin) / pitch - 0.5
            if not np.isfinite(uv).all():
                raise ValueError("nonfinite trim")
            for (x0, y0), (x1, y1) in pairwise(uv):
                a, b = math.ceil(min(y0, y1)), math.ceil(max(y0, y1))
                if a == b:
                    continue
                rows = np.arange(max(0, a), min(side, b))
                cols = np.ceil(x0 + (rows - y0) * (x1 - x0) / (y1 - y0))
                flips[rows, cols.clip(0, side).astype(int)] ^= True
        if np.any(flips.sum(axis=1) % 2):
            raise ValueError("open raster contour")
        pixels |= (np.cumsum(flips[:, :side], axis=1) % 2).astype(bool)
    return pixels


def _panel(body, frame, bounds, probes, axis, at):
    axes = PLANES[axis]
    normal = "xyz".index(axis)
    lo, hi = np.array(frame).reshape(2, 3)
    width = float(max((hi - lo)[list(axes)])) * 1.1
    pitch = width / SIDE
    origin = (lo + hi)[list(axes)] / 2 - width / 2
    faces = _cut(body, axis, at, origin, width)
    material = _raster(faces, axes, origin, pitch)
    area = math.fsum(gmsh.model.occ.getMass(*face) for face in faces)
    if not math.isfinite(area) or area < 0:
        raise ValueError("invalid section area")
    pixels = material.astype(np.uint8)
    xyz = np.full((SIDE, SIDE, 3), at, dtype=float)
    offsets = (np.arange(SIDE) + 0.5) * pitch
    xyz[:, :, axes[0]] = origin[0] + offsets
    xyz[:, :, axes[1]] = origin[1] + offsets[:, None]
    requested_lo, requested_hi = np.array(bounds).reshape(2, 3)
    envelope = ["box", *requested_lo, *(requested_hi - requested_lo)]
    for probe in probes.values():
        inside = depth(xyz.reshape(-1, 3), probe, envelope).reshape(SIDE, SIDE) > 1e-7
        if probe[0] == "void":
            pixels[inside & material] = 2
        else:
            pixels[inside & ~material] = 3
    # Four pixels per byte, top row first. This is not a file or an image URL.
    packed = pixels[::-1].reshape(-1, 4) @ np.array([64, 16, 4, 1], dtype=np.uint8)
    return {
        "at_mm": at,
        "axis_index": normal,
        "origin_uv_mm": origin.tolist(),
        "pixel_mm": pitch,
        "area_mm2": area,
        "raster_area_mm2": float(material.sum() * pitch * pitch),
        "faces": len(faces),
        "excess_pixels": int((pixels == 2).sum()),
        "missing_pixels": int((pixels == 3).sum()),
        "mask": packed.tobytes().hex(),
    }


def sections(case, actual_bounds):
    """Last operation in the disposable preview worker; never part of acceptance."""
    (body,) = gmsh.model.getEntities(3)
    bounds = case["spec"]["bounds"]
    probes = (
        requirements(case["spec"], case["values"])[1] if case["spec"]["regions"] else {}
    )
    frame = [
        min(a, b) if i < 3 else max(a, b)
        for i, (a, b) in enumerate(zip(bounds, actual_bounds, strict=True))
    ]
    # Clip void overlays to the requested envelope, not surplus stock.
    result = {}
    for axis, at in sorted(case["sections"].items()):
        result[axis] = _panel(body, frame, bounds, probes, axis, at)
    return result


def sheet(panels):
    """Encode only fixed-size, four-colour masks, never arbitrary worker files."""
    if not panels or panels.keys() - PLANES.keys():
        raise ValueError("invalid section axes")
    images = []
    for axis in sorted(panels):
        mask = panels[axis]["mask"]
        if not isinstance(mask, str) or len(mask) != SIDE * SIDE // 2:
            raise ValueError("invalid section length")
        packed = np.frombuffer(bytes.fromhex(mask), dtype=np.uint8)
        indices = ((packed[:, None] >> [6, 4, 2, 0]) & 3).reshape(SIDE, SIDE)
        image = np.pad(PALETTE[indices], ((2, 2), (2, 2), (0, 0)), constant_values=170)
        images.append(image)
    rgb = np.concatenate(images, axis=1).repeat(2, axis=0).repeat(2, axis=1)
    return png(rgb)


def png(rgb):
    """Encode an internal RGB byte array without metadata."""
    height, width = rgb.shape[:2]

    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    rows = b"".join(b"\0" + row.tobytes() for row in rgb)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
