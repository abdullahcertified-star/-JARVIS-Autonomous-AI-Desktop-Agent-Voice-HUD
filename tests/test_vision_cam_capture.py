"""Unit tests for vision_cam/config.py and vision_cam/capture.py."""

from __future__ import annotations

import concurrent.futures
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from vision_cam import capture, config


def test_disabled_by_default_does_not_open_camera(monkeypatch) -> None:
    monkeypatch.setattr(config, "CAMERA_ENABLED", False)
    with patch("vision_cam.capture._open_capture") as mock_open:
        cam = capture.CameraStream().start()
        assert cam.is_running is False
        assert cam.get_latest_frame() is None
        mock_open.assert_not_called()


def test_concurrent_readers_and_clean_stop(monkeypatch) -> None:
    monkeypatch.setattr(config, "CAMERA_ENABLED", True)
    dummy_frame = np.zeros((480, 640, 3), dtype=np.uint8)

    cap = MagicMock()
    cap.isOpened.return_value = True
    cap.read.return_value = (True, dummy_frame)

    fake_cv2 = SimpleNamespace(
        CAP_PROP_FRAME_WIDTH=3,
        CAP_PROP_FRAME_HEIGHT=4,
        CAP_PROP_FPS=5,
    )

    with patch.dict("sys.modules", {"cv2": fake_cv2}), \
         patch("vision_cam.capture._open_capture", return_value=(cap, "MOCK")):
        with capture.CameraStream(source=0, fps=30) as cam:
            assert cam.is_running is True
            # Wait briefly for at least one frame
            deadline = time.monotonic() + 1.0
            while cam.get_latest_frame() is None and time.monotonic() < deadline:
                time.sleep(0.01)

            def _reader(_i: int) -> bool:
                for _ in range(50):
                    item = cam.get_latest_frame()
                    if item is not None:
                        ts, frame = item
                        assert ts > 0
                        assert frame.shape == (480, 640, 3)
                return True

            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
                results = list(ex.map(_reader, range(10)))
            assert all(results)

        assert cam.is_running is False
        assert cap.release.called


def test_auto_reconnect_after_read_failures(monkeypatch) -> None:
    monkeypatch.setattr(config, "CAMERA_ENABLED", True)
    dummy_frame = np.ones((480, 640, 3), dtype=np.uint8)

    cap1 = MagicMock()
    cap1.isOpened.return_value = True
    cap1.read.return_value = (False, None)

    cap2 = MagicMock()
    cap2.isOpened.return_value = True
    cap2.read.return_value = (True, dummy_frame)

    fake_cv2 = SimpleNamespace(
        CAP_PROP_FRAME_WIDTH=3,
        CAP_PROP_FRAME_HEIGHT=4,
        CAP_PROP_FPS=5,
    )

    calls = [(cap1, "MOCK1"), (cap2, "MOCK2")]
    with patch.dict("sys.modules", {"cv2": fake_cv2}), \
         patch("vision_cam.capture._open_capture", side_effect=lambda *_a: calls.pop(0) if calls else (cap2, "MOCK2")):
        with capture.CameraStream(source="http://127.0.0.1:4747/video", fps=60) as cam:
            deadline = time.monotonic() + 2.0
            while cam.get_latest_frame() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert cam.get_latest_frame() is not None
            assert cap1.release.called
