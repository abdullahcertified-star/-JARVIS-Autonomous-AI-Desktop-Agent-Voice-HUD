"""Unit tests for vision_cam/face_eye.py."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from vision_cam.face_eye import (
    FaceEyeAnalyzer,
    classify_expression,
    estimate_gaze,
    estimate_gaze_from_ratios,
)


def _make_face_landmarks(iris_x: float = 0.50, iris_y: float = 0.50) -> list[dict[str, float]]:
    pts = [{"x": 0.5, "y": 0.5} for _ in range(478)]
    # Left eye box [0.40..0.60] x [0.45..0.55]
    pts[33] = {"x": 0.40, "y": 0.50}
    pts[133] = {"x": 0.60, "y": 0.50}
    pts[159] = {"x": 0.50, "y": 0.45}
    pts[145] = {"x": 0.50, "y": 0.55}
    pts[468] = {"x": iris_x, "y": iris_y}
    # Right eye box [0.40..0.60] x [0.45..0.55]
    pts[263] = {"x": 0.40, "y": 0.50}
    pts[362] = {"x": 0.60, "y": 0.50}
    pts[386] = {"x": 0.50, "y": 0.45}
    pts[374] = {"x": 0.50, "y": 0.55}
    pts[473] = {"x": iris_x, "y": iris_y}
    return pts


def test_estimate_gaze_directions() -> None:
    assert estimate_gaze_from_ratios(0.50, 0.50) == "CENTER"
    assert estimate_gaze_from_ratios(0.25, 0.50) == "LEFT"
    assert estimate_gaze_from_ratios(0.75, 0.50) == "RIGHT"
    assert estimate_gaze_from_ratios(0.50, 0.20) == "UP"
    assert estimate_gaze_from_ratios(0.50, 0.80) == "DOWN"

    assert estimate_gaze(_make_face_landmarks(0.44, 0.50)) == "LEFT"
    assert estimate_gaze(_make_face_landmarks(0.56, 0.50)) == "RIGHT"
    assert estimate_gaze(_make_face_landmarks(0.50, 0.50), {"eyeLookUpLeft": 0.5, "eyeLookUpRight": 0.5}) == "UP"
    assert estimate_gaze(_make_face_landmarks(0.50, 0.50), {"eyeLookDownLeft": 0.5, "eyeLookDownRight": 0.5}) == "DOWN"


def test_classify_expression_states() -> None:
    assert classify_expression({"mouthSmileLeft": 0.22, "mouthSmileRight": 0.22}) == ("HAPPY", False)
    assert classify_expression({"browInnerUp": 0.3, "jawOpen": 0.18}) == ("SURPRISED", False)
    assert classify_expression({"browDownLeft": 0.15, "browDownRight": 0.15}) == ("CONFUSED", False)
    assert classify_expression({"browDownLeft": 0.2, "browDownRight": 0.2, "noseSneerLeft": 0.2}) == ("ANGRY", False)
    assert classify_expression({"mouthFrownLeft": 0.12, "mouthFrownRight": 0.12}) == ("SAD", False)
    assert classify_expression({"mouthFrownLeft": 0.03, "mouthFrownRight": 0.03, "browInnerUp": 0.28}) == ("SAD", False)
    assert classify_expression({"browInnerUp": 0.28, "mouthSmileLeft": 0.0, "jawOpen": 0.0}) == ("NEUTRAL", False)
    assert classify_expression({"browInnerUp": 0.4, "eyeSquintLeft": 0.3, "eyeSquintRight": 0.3, "mouthFrownLeft": 0.2}) == ("CRYING", False)
    assert classify_expression({"eyeBlinkLeft": 0.6, "eyeBlinkRight": 0.1}) == ("WINK_LEFT", False)
    assert classify_expression({"eyeBlinkLeft": 0.7, "eyeBlinkRight": 0.8}) == ("TIRED", True)
    assert classify_expression({"browInnerUp": 0.15}) == ("NEUTRAL", False)


def test_smoothing_and_dwell_tracking() -> None:
    lm_center = [SimpleNamespace(**p) for p in _make_face_landmarks(0.50, 0.50)]
    lm_left = [SimpleNamespace(**p) for p in _make_face_landmarks(0.44, 0.50)]

    bs_happy = [
        SimpleNamespace(category_name="mouthSmileLeft", score=0.6),
        SimpleNamespace(category_name="mouthSmileRight", score=0.6),
    ]
    bs_neutral = [SimpleNamespace(category_name="mouthSmileLeft", score=0.0)]

    fake_landmarker = MagicMock()
    fake_landmarker.detect.side_effect = [
        SimpleNamespace(face_landmarks=[lm_center], face_blendshapes=[bs_happy]),
        SimpleNamespace(face_landmarks=[lm_center], face_blendshapes=[bs_happy]),
        SimpleNamespace(face_landmarks=[lm_left], face_blendshapes=[bs_neutral]),  # single-frame outlier
    ]

    analyzer = FaceEyeAnalyzer(smoothing_window=5, landmarker=fake_landmarker)
    frame = np.zeros((100, 100, 3), dtype=np.uint8)

    ev1 = analyzer.analyze(frame, now=1.0)
    ev2 = analyzer.analyze(frame, now=2.0)
    ev3 = analyzer.analyze(frame, now=2.5)  # outlier ignored by majority vote

    assert ev1.gaze == "CENTER"
    assert ev1.expression == "HAPPY"
    assert ev2.gaze_dwell_sec == 1.0
    assert ev3.gaze == "CENTER"
    assert ev3.expression == "HAPPY"


def test_face_absent_resets_dwell() -> None:
    lm_center = [SimpleNamespace(**p) for p in _make_face_landmarks(0.50, 0.50)]
    fake_landmarker = MagicMock()
    fake_landmarker.detect.side_effect = [
        SimpleNamespace(face_landmarks=[lm_center], face_blendshapes=[]),
        SimpleNamespace(face_landmarks=[], face_blendshapes=[]),
        SimpleNamespace(face_landmarks=[lm_center], face_blendshapes=[]),
    ]
    analyzer = FaceEyeAnalyzer(smoothing_window=5, landmarker=fake_landmarker)
    frame = np.zeros((100, 100, 3), dtype=np.uint8)

    ev1 = analyzer.analyze(frame, now=1.0)
    ev2 = analyzer.analyze(frame, now=5.0)  # no face
    ev3 = analyzer.analyze(frame, now=10.0) # face returns -> dwell resets to 0.0
    assert ev1.gaze_dwell_sec == 0.0
    assert ev2.gaze == "CENTER"
    assert ev3.gaze_dwell_sec == 0.0
