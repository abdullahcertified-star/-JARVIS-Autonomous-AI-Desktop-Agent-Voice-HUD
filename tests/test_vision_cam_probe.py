"""Unit tests for vision_cam/camera_probe.py."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from vision_cam import camera_probe


def _make_fake_cv2(working_indices: set[int]) -> tuple[SimpleNamespace, list[MagicMock]]:
    opened_caps: list[MagicMock] = []

    def fake_video_capture(idx, *_args):
        cap = MagicMock()
        is_ok = idx in working_indices
        cap.isOpened.return_value = is_ok
        cap.get.side_effect = lambda prop: {
            3: 640.0,
            4: 480.0,
            5: 30.0,
        }.get(prop, 0.0)
        dummy_frame = np.zeros((480, 640, 3), dtype=np.uint8)
        cap.read.return_value = (is_ok, dummy_frame if is_ok else None)
        opened_caps.append(cap)
        return cap

    fake_cv2 = SimpleNamespace(
        CAP_DSHOW=700,
        CAP_PROP_FRAME_WIDTH=3,
        CAP_PROP_FRAME_HEIGHT=4,
        CAP_PROP_FPS=5,
        VideoCapture=fake_video_capture,
    )
    return fake_cv2, opened_caps


def test_probe_cameras_finds_working_and_releases_all() -> None:
    fake_cv2, caps = _make_fake_cv2({1})
    with patch.dict("sys.modules", {"cv2": fake_cv2}):
        result = camera_probe.probe_cameras(max_index=2, test_frames=5)

    assert len(result) == 1
    assert result[0]["index"] == 1
    assert result[0]["width"] == 640
    assert result[0]["height"] == 480
    assert result[0]["fps"] == 30.0
    assert result[0]["frames_read"] == 5
    assert all(cap.release.called for cap in caps)


def test_probe_cli_returns_nonzero_when_no_camera() -> None:
    fake_cv2, _ = _make_fake_cv2(set())
    with patch.dict("sys.modules", {"cv2": fake_cv2}):
        assert camera_probe.main() == 1


def test_probe_cli_returns_zero_when_camera_present() -> None:
    fake_cv2, _ = _make_fake_cv2({0})
    with patch.dict("sys.modules", {"cv2": fake_cv2}):
        assert camera_probe.main([]) == 0


def test_probe_usb_adb_no_device() -> None:
    with patch("vision_cam.camera_probe.subprocess.run") as mock_run:
        mock_run.return_value = SimpleNamespace(returncode=0, stdout="List of devices attached\n\n", stderr="")
        assert camera_probe.main(["--usb"]) == 1


def test_probe_usb_adb_success() -> None:
    fake_cv2, _ = _make_fake_cv2({"http://127.0.0.1:4747/video"})
    with patch("vision_cam.camera_probe.subprocess.run") as mock_run, \
         patch.dict("sys.modules", {"cv2": fake_cv2}):
        mock_run.return_value = SimpleNamespace(returncode=0, stdout="List of devices attached\nABC123\tdevice\n", stderr="")
        assert camera_probe.main(["--usb"]) == 0
