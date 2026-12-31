"""Opt-in MediaPipe inference in an isolated Python runtime, outside the DCC.

Read a batch of calibrated hand crops from stdin. Coordinates are normalized
camera x, y (down), z (towards camera). No network access or model discovery.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys


MODEL_SHA256 = "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"


def _render(points, triangles, resolution=448):
    """Rasterize a lit orthographic mesh with a per-pixel depth buffer."""
    import numpy as np

    p = np.asarray(points, dtype=float)
    f = np.asarray(triangles, dtype=int)
    if (p.ndim != 2 or p.shape[1] != 3 or f.ndim != 2 or f.shape[1] != 3
            or not np.isfinite(p).all() or f.min() < 0 or f.max() >= len(p)):
        raise ValueError("Invalid hand surface")
    tri = p[f]
    normals = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1.e-12)
    normals[normals[:, 2] < 0] *= -1
    light = np.clip(normals @ [-.36, -.48, .80], 0., 1.)
    colors = np.uint8((.45 + .55*light[:, None])*np.array([245, 195, 162]))
    xy = tri[:, :, :2]*resolution
    lo = np.clip(np.floor(xy.min(axis=1)), 0, resolution).astype(int)
    hi = np.clip(np.ceil(xy.max(axis=1)), 0, resolution).astype(int)
    buffer = np.full((resolution, resolution), -np.inf)
    image = np.full((resolution, resolution, 3), [61, 78, 94], dtype=np.uint8)
    for i in np.flatnonzero((hi > lo).all(axis=1) & (normals[:, 2] > 1.e-8)):
        x, y = lo[i]
        r, b = hi[i]
        a, u, v = xy[i]
        u, v = u-a, v-a
        dy, dx = np.ogrid[y:b, x:r]
        dx, dy = dx + .5-a[0], dy + .5-a[1]
        det = u[0]*v[1] - v[0]*u[1]
        s = (dx*v[1] - dy*v[0])/det
        t = (u[0]*dy - u[1]*dx)/det
        h, j, k = tri[i, :, 2]
        z = h + s*(j-h) + t*(k-h)
        keep = (s >= -1.e-8) & (t >= -1.e-8) & (s+t <= 1.00000001) & (z > buffer[y:b, x:r])
        buffer[y:b, x:r][keep] = z[keep]
        image[y:b, x:r][keep] = colors[i]
    return image


def detect(batch, model, *, previews=None):
    data = Path(model).read_bytes()
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("Expected the unmodified MediaPipe Hand Landmarker float16 v1 bundle")
    import mediapipe as mp

    vision = mp.tasks.vision
    options = vision.HandLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=data), num_hands=1,
        running_mode=vision.RunningMode.IMAGE)
    results = []
    with vision.HandLandmarker.create_from_options(options) as detector:
        for i, view in enumerate(batch):
            pixels = _render(view["points"], view["triangles"])
            if previews:
                from PIL import Image
                Image.fromarray(pixels).save(Path(previews)/f"hand_{i:02d}.png")
            result = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=pixels))
            if not result.hand_landmarks:
                results.append(None)
                continue
            category = result.handedness[0][0]
            results.append(dict(xy=[[p.x, p.y] for p in result.hand_landmarks[0]],
                                handedness=category.category_name, side_score=category.score))
    return dict(model=MODEL_SHA256, runtime=mp.__version__, views=results)


if __name__ == "__main__":
    response = detect(json.load(sys.stdin), sys.argv[1], previews=sys.argv[2] if len(sys.argv) > 2 else None)
    print(json.dumps(response, allow_nan=False))
