"""Unit tests for vision_cam/gestures.py."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from vision_cam.gestures import GestureAnalyzer, classify_landmarks


def _base_landmarks() -> list[dict[str, float]]:
    """Returns 21 curled landmarks (a closed FIST) around wrist at (0.5, 0.8)."""
    pts = [{"x": 0.5, "y": 0.8} for _ in range(21)]
    pts[9] = {"x": 0.5, "y": 0.60}  # middle MCP -> palm_size = 0.20
    # Tucked thumb across index knuckle (like a punch/fist)
    pts[2] = {"x": 0.45, "y": 0.72}
    pts[3] = {"x": 0.46, "y": 0.68}
    pts[4] = {"x": 0.48, "y": 0.65}
    pts[5] = {"x": 0.47, "y": 0.61}
    # Curled PIP joints farther from wrist than tips
    for pip, tip, x in ((6, 8, 0.48), (10, 12, 0.52), (14, 16, 0.56), (18, 20, 0.60)):
        pts[pip] = {"x": x, "y": 0.62}
        pts[tip] = {"x": x, "y": 0.74}
    return pts


def test_classify_open_palm() -> None:
    pts = _base_landmarks()
    for tip, x in ((8, 0.46), (12, 0.50), (16, 0.54), (20, 0.58)):
        pts[tip] = {"x": x, "y": 0.35}
    gesture, tip_xy, vec = classify_landmarks(pts)
    assert gesture == "OPEN_PALM"
    assert tip_xy is None
    assert vec is None


def test_classify_pinch() -> None:
    pts = _base_landmarks()
    pts[4] = {"x": 0.48, "y": 0.55}
    pts[8] = {"x": 0.49, "y": 0.56}
    gesture, _, _ = classify_landmarks(pts)
    assert gesture == "PINCH"


def test_classify_pointing_and_vector() -> None:
    pts = _base_landmarks()
    pts[6] = {"x": 0.48, "y": 0.62}
    pts[8] = {"x": 0.62, "y": 0.32}
    gesture, tip_xy, vec = classify_landmarks(pts)
    assert gesture == "POINTING"
    assert tip_xy == (0.62, 0.32)
    assert vec is not None
    assert vec[0] > 0 and vec[1] < 0


def test_classify_thumbs_up() -> None:
    pts = _base_landmarks()
    pts[2] = {"x": 0.44, "y": 0.70}
    pts[3] = {"x": 0.40, "y": 0.56}
    pts[4] = {"x": 0.38, "y": 0.42}
    gesture, _, _ = classify_landmarks(pts)
    assert gesture == "THUMBS_UP"


def test_classify_fist_punch_not_thumbs_up() -> None:
    pts = _base_landmarks()
    gesture, _, _ = classify_landmarks(pts)
    assert gesture == "FIST"


def test_classify_peace_ok_rock_call_me() -> None:
    # PEACE
    pts = _base_landmarks()
    pts[8] = {"x": 0.46, "y": 0.35}
    pts[12] = {"x": 0.52, "y": 0.35}
    assert classify_landmarks(pts)[0] == "PEACE"

    # ROCK
    pts = _base_landmarks()
    pts[8] = {"x": 0.46, "y": 0.35}
    pts[20] = {"x": 0.60, "y": 0.35}
    assert classify_landmarks(pts)[0] == "ROCK"

    # OK
    pts = _base_landmarks()
    pts[4] = {"x": 0.48, "y": 0.55}
    pts[8] = {"x": 0.49, "y": 0.56}
    for tip, x in ((12, 0.52), (16, 0.56), (20, 0.60)):
        pts[tip] = {"x": x, "y": 0.35}
    assert classify_landmarks(pts)[0] == "OK"


def test_swipe_movement_detection() -> None:
    analyzer = GestureAnalyzer(cooldown_sec=0.4, landmarker=MagicMock())
    assert analyzer._detect_movement((0.2, 0.5), 1.0, "OPEN_PALM") == "STILL"
    assert analyzer._detect_movement((0.3, 0.5), 1.1, "OPEN_PALM") == "STILL"
    assert analyzer._detect_movement((0.45, 0.5), 1.2, "OPEN_PALM") == "SWIPE_RIGHT"


def test_discrete_gesture_cooldown() -> None:
    pts = _base_landmarks()
    for tip, x in ((8, 0.46), (12, 0.50), (16, 0.54), (20, 0.58)):
        pts[tip] = {"x": x, "y": 0.35}

    fake_result = SimpleNamespace(
        hand_landmarks=[[SimpleNamespace(**p) for p in pts]],
        handedness=[[SimpleNamespace(score=0.95)]],
    )
    fake_landmarker = MagicMock()
    fake_landmarker.detect.return_value = fake_result

    analyzer = GestureAnalyzer(cooldown_sec=0.4, landmarker=fake_landmarker)
    frame = np.zeros((100, 100, 3), dtype=np.uint8)

    ev1 = analyzer.analyze(frame, now=10.0)
    ev2 = analyzer.analyze(frame, now=10.1)  # within 400ms cooldown
    ev3 = analyzer.analyze(frame, now=10.5)  # past cooldown

    assert ev1.gesture == "OPEN_PALM"
    assert ev1.triggered is True
    assert ev2.gesture == "OPEN_PALM"
    assert ev2.triggered is False
    assert ev3.gesture == "OPEN_PALM"
    assert ev3.triggered is True


def test_two_hands_detected() -> None:
    pts = _base_landmarks()
    for tip, x in ((8, 0.46), (12, 0.50), (16, 0.54), (20, 0.58)):
        pts[tip] = {"x": x, "y": 0.35}

    hand = [SimpleNamespace(**p) for p in pts]
    fake_result = SimpleNamespace(
        hand_landmarks=[hand, hand],
        handedness=[[SimpleNamespace(score=0.95)], [SimpleNamespace(score=0.92)]],
    )
    fake_landmarker = MagicMock()
    fake_landmarker.detect.return_value = fake_result

    analyzer = GestureAnalyzer(cooldown_sec=0.4, landmarker=fake_landmarker)
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    ev, hands = analyzer.analyze(frame, now=20.0, return_landmarks=True)
    assert ev.hand_count == 2
    assert len(hands) == 2
    assert ev.gesture == "OPEN_PALM"
