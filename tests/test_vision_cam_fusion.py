"""Unit tests for vision_cam/fusion.py."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import numpy as np

from vision_cam.face_eye import FaceEyeEvent
from vision_cam.fusion import MultimodalFusionEngine, is_deictic_query
from vision_cam.gestures import GestureEvent


def test_is_deictic_query() -> None:
    assert is_deictic_query("Explain this") is True
    assert is_deictic_query("Jarvis, what is this?") is True
    assert is_deictic_query("ye kya hai?") is True
    assert is_deictic_query("open chrome") is False


def test_prepare_visual_prompt_with_pointing_and_confused_expression() -> None:
    engine = MultimodalFusionEngine(window_sec=2.5)
    engine.update(
        gesture_event=GestureEvent(
            gesture="POINTING",
            pointing_tip_xy=(0.6, 0.4),
            pointing_vector=(0.1, -0.1),
            timestamp=100.0,
        ),
        face_event=FaceEyeEvent(gaze="CENTER", expression="CONFUSED", timestamp=100.0),
        now=100.0,
    )

    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    jpeg_bytes, prompt = engine.prepare_visual_prompt("Explain this", frame, now=101.0)

    assert jpeg_bytes.startswith(b"\xff\xd8")
    assert "target reticle" in prompt
    assert "0.60, 0.40" in prompt
    assert "CONFUSED" in prompt


def test_prepare_visual_prompt_ignores_expired_pointing() -> None:
    engine = MultimodalFusionEngine(window_sec=2.5)
    engine.update(
        gesture_event=GestureEvent(
            gesture="POINTING",
            pointing_tip_xy=(0.5, 0.5),
            timestamp=10.0,
        ),
        now=10.0,
    )
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    jpeg_bytes, prompt = engine.prepare_visual_prompt("What is this?", frame, now=15.0)
    assert jpeg_bytes.startswith(b"\xff\xd8")
    assert "target reticle" not in prompt


def test_handle_standalone_gesture_thumbs_up_and_open_palm() -> None:
    engine = MultimodalFusionEngine()
    fake_window = MagicMock()
    fake_window.has_pending_confirmation.return_value = True
    fake_window.resolve_active_confirmation.return_value = True

    res_confirm = engine.handle_standalone_gesture(
        GestureEvent(gesture="THUMBS_UP", triggered=True),
        window=fake_window,
    )
    assert res_confirm is not None and res_confirm["success"] is True
    fake_window.resolve_active_confirmation.assert_called_once_with(True)

    with patch("dispatcher.dispatch", return_value={"success": True, "message": "Toggled"}) as mock_disp:
        res_palm = engine.handle_standalone_gesture(
            GestureEvent(gesture="OPEN_PALM", triggered=True),
            window=None,
            now=10.0,
        )
        # Holding OPEN_PALM continuously should NOT spam media.play_pause
        res_held = engine.handle_standalone_gesture(
            GestureEvent(gesture="OPEN_PALM", triggered=True),
            window=None,
            now=10.5,
        )
        assert res_palm is not None and res_palm["success"] is True
        assert res_held is None
        mock_disp.assert_called_once_with({"action": "media", "operation": "play_pause"})
