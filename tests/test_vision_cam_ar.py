"""Unit tests for vision_cam/ar_scanner.py."""

from __future__ import annotations

import numpy as np

from vision_cam.ar_scanner import scan_room_frame


def test_scan_room_frame_returns_zones_and_obstacles() -> None:
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    # Draw a bright rectangle simulating a desk/object
    frame[100:180, 80:220] = 220

    res = scan_room_frame(frame)
    assert res["success"] is True
    assert len(res["open_zones"]) == 12
    assert len(res["obstacles"]) >= 1
    assert "cx" in res["open_zones"][0] and "cy" in res["open_zones"][0]


def test_scan_room_frame_handles_empty() -> None:
    res = scan_room_frame(np.array([], dtype=np.uint8))
    assert res["success"] is False
