"""Spatial Room & Area Scanner for JARVIS AR Gaming Environment."""

from __future__ import annotations

from typing import Any

import numpy as np


def scan_room_frame(frame_bgr: np.ndarray, grid_cols: int = 4, grid_rows: int = 3) -> dict[str, Any]:
    """Scans a camera frame to detect surface/obstacle density and open AR spawn zones.

    Returns normalized (0..1) open_zones, obstacle_boxes, and edge_density stats.
    """
    if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
        return {"success": False, "open_zones": [], "obstacles": [], "message": "Empty frame"}

    import cv2

    h, w = frame_bgr.shape[:2]
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)

    # 1. Find major structural contours (desks, shelves, doors, objects)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    obstacles: list[dict[str, float]] = []
    min_area = (w * h) * 0.004
    for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:12]:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if (bw * bh) >= min_area:
            obstacles.append(
                {
                    "x": round(x / w, 3),
                    "y": round(y / h, 3),
                    "w": round(bw / w, 3),
                    "h": round(bh / h, 3),
                }
            )

    # 2. Score grid cells for open space (lower edge density = cleaner surface/wall)
    open_zones: list[dict[str, float]] = []
    cell_w = w / grid_cols
    cell_h = h / grid_rows
    for r in range(grid_rows):
        for c in range(grid_cols):
            x0, x1 = int(c * cell_w), int((c + 1) * cell_w)
            y0, y1 = int(r * cell_h), int((r + 1) * cell_h)
            patch = edges[y0:y1, x0:x1]
            density = float(np.mean(patch > 0)) if patch.size else 1.0
            cx = round((c + 0.5) / grid_cols, 3)
            cy = round((r + 0.5) / grid_rows, 3)
            open_zones.append(
                {
                    "cx": cx,
                    "cy": cy,
                    "edge_density": round(density, 3),
                    "kind": "open_space" if density < 0.14 else "surface",
                }
            )

    open_zones.sort(key=lambda z: z["edge_density"])
    return {
        "success": True,
        "width": w,
        "height": h,
        "open_zones": open_zones,
        "obstacles": obstacles,
        "message": f"Scanned {grid_cols}x{grid_rows} arena ({len(obstacles)} objects mapped)",
    }
