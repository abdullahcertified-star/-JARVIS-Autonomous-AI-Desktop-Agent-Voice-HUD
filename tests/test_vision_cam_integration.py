"""Integration tests for vision_cam/runtime.py and LiveVoiceSession wiring."""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

import numpy as np

from vision_cam import config as vcam_config
from vision_cam.face_eye import FaceEyeEvent
from vision_cam.gestures import GestureEvent
from vision_cam.runtime import VisionRuntime
from voice.live_session import LiveVoiceSession


def test_vision_runtime_disabled_is_noop(monkeypatch) -> None:
    monkeypatch.setattr(vcam_config, "CAMERA_ENABLED", False)
    fake_stream = MagicMock()
    rt = VisionRuntime(stream=fake_stream).start()
    assert rt.is_running is False
    fake_stream.start.assert_not_called()
    rt.stop()


def test_vision_runtime_processes_frames_and_deictic_query(monkeypatch) -> None:
    monkeypatch.setattr(vcam_config, "CAMERA_ENABLED", True)
    frame = np.zeros((120, 160, 3), dtype=np.uint8)

    fake_stream = MagicMock()
    fake_stream.get_latest_frame.return_value = (time.time(), frame)

    fake_gest = MagicMock()
    fake_gest.analyze.return_value = (
        GestureEvent(
            gesture="POINTING",
            pointing_tip_xy=(0.5, 0.5),
            pointing_vector=(0.1, -0.1),
            triggered=True,
        ),
        [],
    )

    fake_face = MagicMock()
    fake_face.analyze.return_value = (
        FaceEyeEvent(gaze="CENTER", expression="CONFUSED"),
        [],
    )

    rt = VisionRuntime(
        stream=fake_stream,
        gesture_analyzer=fake_gest,
        face_analyzer=fake_face,
    ).start()

    try:
        deadline = time.monotonic() + 1.5
        res = None
        while time.monotonic() < deadline:
            res = rt.get_visual_context_for_query("Explain this")
            if res is not None and "target reticle" in res[1]:
                break
            time.sleep(0.05)

        assert res is not None
        jpeg_bytes, prompt = res
        assert jpeg_bytes.startswith(b"\xff\xd8")
        assert "target reticle" in prompt
        assert "CONFUSED" in prompt
    finally:
        rt.stop()


def test_live_voice_session_accepts_vision_runtime() -> None:
    fake_rt = MagicMock()
    sess = LiveVoiceSession(MagicMock(), threading.Event(), vision_runtime=fake_rt)
    assert sess.vision_runtime is fake_rt


def test_vision_runtime_toggle_options() -> None:
    fake_stream = MagicMock()
    rt = VisionRuntime(stream=fake_stream)
    opts = rt.set_options(
        {
            "hand_tracking_enabled": False,
            "face_tracking_enabled": False,
            "show_tracing": False,
            "gesture_actions_enabled": False,
        }
    )
    assert opts["hand_tracking_enabled"] is False
    assert opts["face_tracking_enabled"] is False
    assert opts["show_tracing"] is False
    assert opts["gesture_actions_enabled"] is False
