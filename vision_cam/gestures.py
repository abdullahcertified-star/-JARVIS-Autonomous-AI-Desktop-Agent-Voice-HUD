"""Hand Gesture & Pointing Ray Engine using MediaPipe Tasks HandLandmarker."""

from __future__ import annotations

import math
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from vision_cam import config

_MODEL_DIR = Path(__file__).resolve().parent / "models"
_HAND_MODEL_PATH = _MODEL_DIR / "hand_landmarker.task"
_HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)

_DISCRETE_GESTURES = {
    "OPEN_PALM",
    "FIST",
    "PINCH",
    "OK",
    "THUMBS_UP",
    "THUMBS_DOWN",
    "PEACE",
    "ROCK",
    "CALL_ME",
}


@dataclass
class GestureEvent:
    """Represents a detected hand gesture, movement, and optional pointing ray."""

    gesture: str = "NONE"
    movement: str = "STILL"
    confidence: float = 0.0
    pointing_tip_xy: tuple[float, float] | None = None
    pointing_vector: tuple[float, float] | None = None
    hand_pointers: list[dict[str, Any]] = field(default_factory=list)
    timestamp: float = 0.0
    triggered: bool = False
    hand_count: int = 0


def _xy(lm: Any) -> tuple[float, float]:
    if isinstance(lm, dict):
        return float(lm["x"]), float(lm["y"])
    return float(lm.x), float(lm.y)


def _xyz(lm: Any) -> tuple[float, float, float]:
    if isinstance(lm, dict):
        return float(lm["x"]), float(lm["y"]), float(lm.get("z", 0.0))
    return float(lm.x), float(lm.y), float(getattr(lm, "z", 0.0))


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _dist3d(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def classify_landmarks(
    landmarks: Sequence[Any],
) -> tuple[str, tuple[float, float] | None, tuple[float, float] | None]:
    """Classifies 21 hand landmarks into a gesture + optional pointing ray."""
    if len(landmarks) < 21:
        return "NONE", None, None

    pts = [_xy(lm) for lm in landmarks]
    pts3 = [_xyz(lm) for lm in landmarks]
    wrist = pts3[0]
    palm_size = max(_dist3d(wrist, pts3[9]), 0.05)

    # Check finger extension in 3D so pointing toward the camera doesn't foreshorten,
    # while ensuring a loose closed fist never falsely triggers POINTING.
    index_ext = (
        _dist3d(pts3[8], wrist) > _dist3d(pts3[6], wrist) * 1.10
        and _dist3d(pts3[8], wrist) > _dist3d(pts3[5], wrist) * 1.25
    )
    middle_ext = _dist3d(pts3[12], wrist) > _dist3d(pts3[10], wrist) * 1.12
    ring_ext = _dist3d(pts3[16], wrist) > _dist3d(pts3[14], wrist) * 1.12
    pinky_ext = _dist3d(pts3[20], wrist) > _dist3d(pts3[18], wrist) * 1.12

    thumb_tip = pts3[4]
    thumb_ip = pts3[3]
    thumb_mcp = pts3[2]
    index_mcp = pts3[5]
    index_tip = pts[8]
    index_pip = pts[6]

    # Thumb is genuinely extended only when tip is well away from index MCP
    thumb_extended = (
        _dist3d(thumb_tip, index_mcp) > palm_size * 0.55
        and _dist3d(thumb_tip, wrist) > _dist3d(thumb_mcp, wrist) * 1.08
    )

    # 1. PINCH / OK: thumb tip and index tip touching
    pinch_dist = _dist3d(thumb_tip, pts3[8])
    if pinch_dist < palm_size * 0.35:
        if middle_ext and ring_ext and pinky_ext:
            return "OK", None, None
        return "PINCH", None, None

    # 2. OPEN_PALM: all four fingers extended
    if index_ext and middle_ext and ring_ext and pinky_ext:
        return "OPEN_PALM", None, None

    # 3. POINTING: only index extended
    if index_ext and not middle_ext and not ring_ext and not pinky_ext:
        vx = round(index_tip[0] - index_pip[0], 4)
        vy = round(index_tip[1] - index_pip[1], 4)
        return "POINTING", (round(index_tip[0], 4), round(index_tip[1], 4)), (vx, vy)

    # 4. PEACE: index + middle extended, ring + pinky curled (returns fingertip for pen-up hover)
    if index_ext and middle_ext and not ring_ext and not pinky_ext:
        return "PEACE", (round(index_tip[0], 4), round(index_tip[1], 4)), None

    # 5. ROCK: index + pinky extended, middle + ring curled
    if index_ext and not middle_ext and not ring_ext and pinky_ext:
        return "ROCK", None, None

    # 6. CALL_ME: thumb + pinky extended, index/middle/ring curled
    if thumb_extended and not index_ext and not middle_ext and not ring_ext and pinky_ext:
        return "CALL_ME", None, None

    # 7. THUMBS_UP / THUMBS_DOWN vs FIST (all 4 fingers curled)
    if not index_ext and not middle_ext and not ring_ext and not pinky_ext:
        if thumb_extended and thumb_tip[1] < thumb_ip[1] - palm_size * 0.12 and thumb_tip[1] < index_mcp[1] - palm_size * 0.15:
            return "THUMBS_UP", None, None
        if thumb_extended and thumb_tip[1] > thumb_ip[1] + palm_size * 0.12 and thumb_tip[1] > index_mcp[1] + palm_size * 0.15:
            return "THUMBS_DOWN", None, None
        return "FIST", None, None

    return "NONE", None, None


def ensure_hand_model(model_path: Path = _HAND_MODEL_PATH) -> Path:
    """Downloads the MediaPipe HandLandmarker model file once if missing."""
    if model_path.exists() and model_path.stat().st_size > 0:
        return model_path
    model_path.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(_HAND_MODEL_URL, str(model_path))
    return model_path


class GestureAnalyzer:
    """Wraps MediaPipe HandLandmarker with cooldown debouncing."""

    def __init__(
        self,
        model_path: Path = _HAND_MODEL_PATH,
        cooldown_sec: float | None = None,
        landmarker: Any = None,
    ) -> None:
        self.model_path = Path(model_path)
        self.cooldown_sec = (
            config.GESTURE_COOLDOWN_SEC if cooldown_sec is None else float(cooldown_sec)
        )
        self._landmarker = landmarker
        self._last_discrete_time: dict[str, float] = {}
        self._wrist_history: deque[tuple[float, float, float]] = deque(maxlen=8)

    def _detect_movement(self, wrist_xy: tuple[float, float], ts: float, gesture: str) -> str:
        if self._wrist_history:
            prev_x, prev_y, prev_t = self._wrist_history[-1]
            # If hand index swapped across 2 hands in <150ms, reset instead of faking a swipe
            if (ts - prev_t) < 0.15 and math.hypot(wrist_xy[0] - prev_x, wrist_xy[1] - prev_y) > 0.35:
                self._wrist_history.clear()
        self._wrist_history.append((wrist_xy[0], wrist_xy[1], ts))
        recent = [p for p in self._wrist_history if (ts - p[2]) <= 0.45]
        if len(recent) < 3:
            return "STILL"

        xs = [p[0] for p in recent]
        ys = [p[1] for p in recent]
        dx = xs[-1] - xs[0]
        dy = ys[-1] - ys[0]
        span_x = max(xs) - min(xs)

        # Oscillating horizontal wave with open palm
        if gesture == "OPEN_PALM" and span_x > 0.14 and abs(dx) < span_x * 0.55:
            return "WAVE"

        if abs(dx) >= abs(dy):
            if dx > 0.14:
                return "SWIPE_RIGHT"
            if dx < -0.14:
                return "SWIPE_LEFT"
        else:
            if dy > 0.14:
                return "SWIPE_DOWN"
            if dy < -0.14:
                return "SWIPE_UP"
        return "STILL"

    def _ensure_landmarker(self) -> Any:
        if self._landmarker is not None:
            return self._landmarker
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python import vision

        model_file = ensure_hand_model(self.model_path)
        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_file)),
            running_mode=vision.RunningMode.IMAGE,
            num_hands=2,
            min_hand_detection_confidence=0.42,
            min_hand_presence_confidence=0.42,
            min_tracking_confidence=0.42,
        )
        self._landmarker = vision.HandLandmarker.create_from_options(options)
        return self._landmarker

    def analyze(
        self,
        frame_bgr: np.ndarray,
        now: float | None = None,
        return_landmarks: bool = False,
    ) -> GestureEvent | tuple[GestureEvent, list[list[Any]]]:
        """Detects hand gestures (up to 2 hands) and pointing coordinates in a BGR frame."""
        ts = time.time() if now is None else float(now)
        if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
            ev = GestureEvent(timestamp=ts)
            return (ev, []) if return_landmarks else ev

        import cv2
        import mediapipe as mp

        landmarker = self._ensure_landmarker()
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = landmarker.detect(mp_image)

        hand_list = getattr(result, "hand_landmarks", None) or []
        if not hand_list:
            self._wrist_history.clear()
            ev = GestureEvent(timestamp=ts)
            return (ev, []) if return_landmarks else ev

        handedness_list = getattr(result, "handedness", None) or []
        best_gesture = "NONE"
        best_tip = None
        best_vec = None
        best_conf = 0.0
        hand_pointers: list[dict[str, Any]] = []

        for idx, landmarks in enumerate(hand_list):
            conf = 1.0
            hand_label = f"H{idx}"
            if idx < len(handedness_list) and handedness_list[idx]:
                conf = float(getattr(handedness_list[idx][0], "score", 1.0))
                cat = getattr(handedness_list[idx][0], "category_name", None)
                if cat:
                    hand_label = str(cat)
            g, tip_xy, vec = classify_landmarks(landmarks)
            if len(landmarks) >= 21:
                pts3 = [_xyz(lm) for lm in landmarks]
                w3 = pts3[0]
                palm_sz = max(_dist3d(w3, pts3[9]), 0.05)
                is_pinching = _dist3d(pts3[4], pts3[8]) < palm_sz * 0.42
                thumb_e = (
                    _dist3d(pts3[4], pts3[5]) > palm_sz * 0.55
                    and _dist3d(pts3[4], w3) > _dist3d(pts3[2], w3) * 1.08
                )
                idx_e = (
                    _dist3d(pts3[8], w3) > _dist3d(pts3[6], w3) * 1.10
                    and _dist3d(pts3[8], w3) > _dist3d(pts3[5], w3) * 1.25
                )
                mid_e = _dist3d(pts3[12], w3) > _dist3d(pts3[10], w3) * 1.12
                rng_e = _dist3d(pts3[16], w3) > _dist3d(pts3[14], w3) * 1.12
                pnk_e = _dist3d(pts3[20], w3) > _dist3d(pts3[18], w3) * 1.12
                f_count = int(idx_e) + int(mid_e) + int(rng_e) + int(pnk_e)

                def _rxy(i: int) -> list[float]:
                    px, py = _xy(landmarks[i])
                    return [round(float(px), 4), round(float(py), 4)]

                idx_xy = tuple(_rxy(8))
                palm_xy = tuple(_rxy(9))
                hand_pointers.append(
                    {
                        "gesture": g,
                        "tip_xy": idx_xy,
                        "palm_xy": palm_xy,
                        "palm_size": round(palm_sz, 4),
                        "pinching": is_pinching,
                        "finger_count": f_count,
                        "fingers": {
                            "thumb": thumb_e,
                            "index": idx_e,
                            "middle": mid_e,
                            "ring": rng_e,
                            "pinky": pnk_e,
                        },
                        "finger_tips": {
                            "thumb": _rxy(4),
                            "index": _rxy(8),
                            "middle": _rxy(12),
                            "ring": _rxy(16),
                            "pinky": _rxy(20),
                        },
                        "label": hand_label,
                    }
                )
            if best_gesture == "NONE" and g != "NONE":
                best_gesture, best_tip, best_vec, best_conf = g, tip_xy, vec, conf
            elif g == "POINTING" and best_gesture != "POINTING":
                best_gesture, best_tip, best_vec, best_conf = g, tip_xy, vec, conf
            elif g == best_gesture and conf > best_conf:
                best_gesture, best_tip, best_vec, best_conf = g, tip_xy, vec, conf
            best_conf = max(best_conf, conf)

        movement = self._detect_movement(_xy(hand_list[0][0]), ts, best_gesture)

        triggered = False
        if best_gesture in _DISCRETE_GESTURES:
            last_t = self._last_discrete_time.get(best_gesture, -1e9)
            if (ts - last_t) >= self.cooldown_sec:
                self._last_discrete_time[best_gesture] = ts
                triggered = True
        elif best_gesture == "POINTING":
            triggered = True

        ev = GestureEvent(
            gesture=best_gesture,
            movement=movement,
            confidence=round(best_conf, 3),
            pointing_tip_xy=best_tip,
            pointing_vector=best_vec,
            hand_pointers=hand_pointers,
            timestamp=ts,
            triggered=triggered,
            hand_count=len(hand_list),
        )
        all_hands = [list(h) for h in hand_list]
        return (ev, all_hands) if return_landmarks else ev

    def close(self) -> None:
        if self._landmarker is not None and hasattr(self._landmarker, "close"):
            try:
                self._landmarker.close()
            except Exception:
                if hasattr(self._landmarker, "_handle"):
                    self._landmarker._handle = None
        self._landmarker = None


_HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20), (0, 17),
)


def draw_gesture_overlay(
    frame_bgr: np.ndarray,
    event: GestureEvent,
    hands_landmarks: Sequence[Sequence[Any]],
) -> np.ndarray:
    """Draws hand skeletons (up to 2 hands), gesture label, and pointing reticle."""
    import cv2

    vis = frame_bgr.copy()
    h, w = vis.shape[:2]

    for landmarks in hands_landmarks:
        pts_px = [(int(_xy(lm)[0] * w), int(_xy(lm)[1] * h)) for lm in landmarks]
        for a, b in _HAND_CONNECTIONS:
            if a < len(pts_px) and b < len(pts_px):
                cv2.line(vis, pts_px[a], pts_px[b], (0, 220, 255), 2)
        for px, py in pts_px:
            cv2.circle(vis, (px, py), 4, (255, 180, 0), -1)

    hands_tag = f" | {event.hand_count}H" if event.hand_count > 1 else ""
    move_tag = f" | {event.movement}" if event.movement != "STILL" else ""
    label = f"{event.gesture} ({event.confidence:.2f}){move_tag}{hands_tag}" if event.gesture != "NONE" else "NO GESTURE"
    cv2.rectangle(vis, (10, 10), (500, 48), (12, 18, 28), -1)
    cv2.putText(vis, label, (18, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 255, 180), 2)

    pointers = getattr(event, "hand_pointers", None) or (
        [{"gesture": event.gesture, "tip_xy": event.pointing_tip_xy}]
        if event.pointing_tip_xy is not None
        else []
    )
    for ptr in pointers:
        if ptr.get("gesture") not in ("POINTING", "PEACE"):
            continue
        tip = ptr.get("tip_xy")
        if tip is None:
            continue
        tx, ty = int(tip[0] * w), int(tip[1] * h)
        cv2.circle(vis, (tx, ty), 14, (0, 165, 255), 2)
        cv2.circle(vis, (tx, ty), 4, (0, 255, 255), -1)
    if event.pointing_tip_xy is not None and event.pointing_vector is not None:
        tx, ty = int(event.pointing_tip_xy[0] * w), int(event.pointing_tip_xy[1] * h)
        ex = int(tx + event.pointing_vector[0] * w * 1.5)
        ey = int(ty + event.pointing_vector[1] * h * 1.5)
        cv2.arrowedLine(vis, (tx, ty), (ex, ey), (0, 255, 255), 2, tipLength=0.25)

    return vis


def main(argv: list[str] | None = None) -> int:
    """Live camera smoke test: python -m vision_cam.gestures --live [--show]."""
    import argparse
    import cv2
    from vision_cam.capture import CameraStream

    parser = argparse.ArgumentParser(description="Live hand gesture & pointing test.")
    parser.add_argument("--live", action="store_true", help="Run live camera gesture loop.")
    parser.add_argument("--show", action="store_true", help="Show live OpenCV window with hand overlay.")
    parser.add_argument("--source", default="", help="Override camera source (index or URL).")
    args, _ = parser.parse_known_args(argv)

    if not args.live:
        print("Run with --live --show to test real-time hand gestures visually.")
        return 0

    source: int | str | None = None
    if args.source:
        source = int(args.source) if args.source.isdigit() else args.source

    analyzer = GestureAnalyzer()
    print("Starting live gesture test (press Q in window or Ctrl+C to stop)...")
    try:
        with CameraStream(source=source, force=True) as cam:
            while True:
                item = cam.get_latest_frame()
                if item is None:
                    time.sleep(0.03)
                    continue
                _, frame = item
                ev, landmarks = analyzer.analyze(frame, return_landmarks=True)
                if ev.gesture != "NONE":
                    extra = f" tip={ev.pointing_tip_xy}" if ev.pointing_tip_xy else ""
                    print(f"[Gesture] {ev.gesture} (conf={ev.confidence}){extra}")

                if args.show:
                    vis = draw_gesture_overlay(frame, ev, landmarks)
                    cv2.imshow("JARVIS Hand Gestures (Q to quit)", vis)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("q"), 27):
                        break
                else:
                    time.sleep(0.06)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if args.show:
            cv2.destroyAllWindows()
        analyzer.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
