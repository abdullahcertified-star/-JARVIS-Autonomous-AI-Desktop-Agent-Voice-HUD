"""Eye Movement & Facial Expression Engine using MediaPipe Tasks FaceLandmarker."""

from __future__ import annotations

import time
import urllib.request
from collections import Counter, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

_MODEL_DIR = Path(__file__).resolve().parent / "models"
_FACE_MODEL_PATH = _MODEL_DIR / "face_landmarker.task"
_FACE_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)


@dataclass
class FaceEyeEvent:
    """Represents smoothed eye gaze, blink, dwell, and facial expression state."""

    gaze: str = "CENTER"
    expression: str = "NEUTRAL"
    is_blinking: bool = False
    gaze_dwell_sec: float = 0.0
    confidence: float = 0.0
    timestamp: float = 0.0


def _xy(lm: Any) -> tuple[float, float]:
    if isinstance(lm, dict):
        return float(lm["x"]), float(lm["y"])
    return float(lm.x), float(lm.y)


def estimate_gaze_from_ratios(h_ratio: float, v_ratio: float) -> str:
    """Classifies normalized iris ratios into CENTER, LEFT, RIGHT, UP, or DOWN."""
    if h_ratio < 0.40:
        return "LEFT"
    if h_ratio > 0.60:
        return "RIGHT"
    if v_ratio < 0.30:
        return "UP"
    if v_ratio > 0.66:
        return "DOWN"
    return "CENTER"


def estimate_gaze(landmarks: Sequence[Any], blendshapes: dict[str, float] | None = None) -> str:
    """Estimates gaze direction using horizontal iris corners + vertical eyeLook blendshapes."""
    h_avg = 0.5
    v_avg = 0.5
    if len(landmarks) >= 474:
        def _eye_ratios(outer_idx: int, inner_idx: int, top_idx: int, bot_idx: int, iris_idx: int) -> tuple[float, float]:
            ox, _ = _xy(landmarks[outer_idx])
            ix, _ = _xy(landmarks[inner_idx])
            _, ty = _xy(landmarks[top_idx])
            _, by = _xy(landmarks[bot_idx])
            cx, cy = _xy(landmarks[iris_idx])

            min_x, max_x = min(ox, ix), max(ox, ix)
            min_y, max_y = min(ty, by), max(ty, by)
            w = max(max_x - min_x, 1e-5)
            h = max(max_y - min_y, 1e-5)
            return (cx - min_x) / w, (cy - min_y) / h

        lh, lv = _eye_ratios(33, 133, 159, 145, 468)
        rh, rv = _eye_ratios(263, 362, 386, 374, 473)
        h_avg = (lh + rh) / 2.0
        v_avg = (lv + rv) / 2.0

    # Check horizontal gaze first (immune to eyelid droop and camera tilt)
    if h_avg < 0.42:
        return "LEFT"
    if h_avg > 0.58:
        return "RIGHT"

    if blendshapes:
        look_up = (float(blendshapes.get("eyeLookUpLeft", 0.0)) + float(blendshapes.get("eyeLookUpRight", 0.0))) / 2.0
        look_down = (float(blendshapes.get("eyeLookDownLeft", 0.0)) + float(blendshapes.get("eyeLookDownRight", 0.0))) / 2.0
        if look_up > 0.22 and look_up > look_down + 0.05:
            return "UP"
        if look_down > 0.35 and look_down > look_up + 0.10:
            return "DOWN"
        return "CENTER"

    if len(landmarks) < 474:
        return "CENTER"
    return estimate_gaze_from_ratios(h_avg, v_avg)


def classify_expression(
    blendshapes: dict[str, float],
    landmarks: Sequence[Any] | None = None,
    gaze: str = "CENTER",
    gaze_dwell_sec: float = 0.0,
) -> tuple[str, bool]:
    """Classifies facial expression and blink state from MediaPipe blendshapes + gaze."""
    blink_l = float(blendshapes.get("eyeBlinkLeft", 0.0))
    blink_r = float(blendshapes.get("eyeBlinkRight", 0.0))
    is_blinking = blink_l > 0.45 and blink_r > 0.45

    # Wink detection (one eye closed, other open)
    if blink_l > 0.45 and blink_r < 0.20:
        return "WINK_LEFT", False
    if blink_r > 0.45 and blink_l < 0.20:
        return "WINK_RIGHT", False

    smile = float(blendshapes.get("mouthSmileLeft", 0.0)) + float(blendshapes.get("mouthSmileRight", 0.0))
    if smile > 0.38:
        return "HAPPY", is_blinking

    brow_up = float(blendshapes.get("browInnerUp", 0.0))
    jaw_open = float(blendshapes.get("jawOpen", 0.0))
    eye_wide = float(blendshapes.get("eyeWideLeft", 0.0)) + float(blendshapes.get("eyeWideRight", 0.0))
    if (brow_up > 0.25 and jaw_open > 0.14) or eye_wide > 0.45:
        return "SURPRISED", is_blinking

    brow_down_l = float(blendshapes.get("browDownLeft", 0.0))
    brow_down_r = float(blendshapes.get("browDownRight", 0.0))
    brow_down = brow_down_l + brow_down_r
    nose_sneer = float(blendshapes.get("noseSneerLeft", 0.0)) + float(blendshapes.get("noseSneerRight", 0.0))
    mouth_press = float(blendshapes.get("mouthPressLeft", 0.0)) + float(blendshapes.get("mouthPressRight", 0.0))
    if brow_down > 0.34 and (nose_sneer > 0.15 or mouth_press > 0.22):
        return "ANGRY", is_blinking

    frown = float(blendshapes.get("mouthFrownLeft", 0.0)) + float(blendshapes.get("mouthFrownRight", 0.0))
    squint = float(blendshapes.get("eyeSquintLeft", 0.0)) + float(blendshapes.get("eyeSquintRight", 0.0))
    shrug = float(blendshapes.get("mouthShrugLower", 0.0))
    mouth_stretch = float(blendshapes.get("mouthStretchLeft", 0.0)) + float(blendshapes.get("mouthStretchRight", 0.0))

    # Crying / weeping: raised inner brows + squinting/blinking + frown/mouth tension
    if brow_up > 0.30 and (squint > 0.40 or is_blinking) and (frown > 0.15 or mouth_stretch > 0.18 or shrug > 0.25):
        return "CRYING", is_blinking

    # Sad: mouth frown, or raised inner brows paired with subtle frown/pout (avoids neutral head-turn false positives)
    lower_down = float(blendshapes.get("mouthLowerDownLeft", 0.0)) + float(blendshapes.get("mouthLowerDownRight", 0.0))
    if frown > 0.22 or (brow_up > 0.25 and smile < 0.12 and (frown > 0.04 or shrug > 0.16 or lower_down > 0.12)):
        return "SAD", is_blinking

    if brow_down > 0.24 or abs(brow_down_l - brow_down_r) > 0.15:
        return "CONFUSED", is_blinking

    if is_blinking or squint > 0.70:
        return "TIRED", is_blinking

    return "NEUTRAL", is_blinking


def ensure_face_model(model_path: Path = _FACE_MODEL_PATH) -> Path:
    """Downloads the MediaPipe FaceLandmarker model file once if missing."""
    if model_path.exists() and model_path.stat().st_size > 0:
        return model_path
    model_path.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(_FACE_MODEL_URL, str(model_path))
    return model_path


class FaceEyeAnalyzer:
    """Wraps MediaPipe FaceLandmarker with 5-frame smoothing and dwell tracking."""

    def __init__(
        self,
        model_path: Path = _FACE_MODEL_PATH,
        smoothing_window: int = 5,
        landmarker: Any = None,
    ) -> None:
        self.model_path = Path(model_path)
        self._landmarker = landmarker
        self._gaze_hist: deque[str] = deque(maxlen=max(1, smoothing_window))
        self._expr_hist: deque[str] = deque(maxlen=max(1, smoothing_window))
        self._last_gaze: str = "CENTER"
        self._gaze_since: float | None = None

    def _ensure_landmarker(self) -> Any:
        if self._landmarker is not None:
            return self._landmarker
        from mediapipe.tasks.python import BaseOptions, vision

        model_file = ensure_face_model(self.model_path)
        options = vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_file)),
            running_mode=vision.RunningMode.IMAGE,
            num_faces=1,
            output_face_blendshapes=True,
            min_face_detection_confidence=0.55,
            min_face_presence_confidence=0.55,
            min_tracking_confidence=0.55,
        )
        self._landmarker = vision.FaceLandmarker.create_from_options(options)
        return self._landmarker

    def analyze(
        self,
        frame_bgr: np.ndarray,
        now: float | None = None,
        return_landmarks: bool = False,
    ) -> FaceEyeEvent | tuple[FaceEyeEvent, list[Any]]:
        """Detects smoothed gaze direction, blink, dwell, and facial expression."""
        ts = time.time() if now is None else float(now)
        if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
            ev = FaceEyeEvent(timestamp=ts)
            return (ev, []) if return_landmarks else ev

        import cv2
        import mediapipe as mp

        landmarker = self._ensure_landmarker()
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = landmarker.detect(mp_image)

        faces = getattr(result, "face_landmarks", None) or []
        if not faces:
            self._gaze_hist.clear()
            self._expr_hist.clear()
            self._gaze_since = None
            ev = FaceEyeEvent(timestamp=ts)
            return (ev, []) if return_landmarks else ev

        landmarks = faces[0]

        bs_list = getattr(result, "face_blendshapes", None) or []
        bs_dict: dict[str, float] = {}
        if bs_list and bs_list[0]:
            for cat in bs_list[0]:
                name = getattr(cat, "category_name", "")
                score = float(getattr(cat, "score", 0.0))
                if name:
                    bs_dict[name] = score

        raw_gaze = estimate_gaze(landmarks, blendshapes=bs_dict)

        self._gaze_hist.append(raw_gaze)
        smooth_gaze = Counter(self._gaze_hist).most_common(1)[0][0]

        if smooth_gaze != self._last_gaze or self._gaze_since is None:
            self._last_gaze = smooth_gaze
            self._gaze_since = ts
        dwell = round(max(0.0, ts - self._gaze_since), 2)

        raw_expr, is_blinking = classify_expression(
            bs_dict,
            landmarks=landmarks,
            gaze=smooth_gaze,
            gaze_dwell_sec=dwell,
        )
        self._expr_hist.append(raw_expr)
        smooth_expr = Counter(self._expr_hist).most_common(1)[0][0]

        ev = FaceEyeEvent(
            gaze=smooth_gaze,
            expression=smooth_expr,
            is_blinking=is_blinking,
            gaze_dwell_sec=dwell,
            confidence=1.0,
            timestamp=ts,
        )
        return (ev, list(landmarks)) if return_landmarks else ev

    def close(self) -> None:
        if self._landmarker is not None and hasattr(self._landmarker, "close"):
            try:
                self._landmarker.close()
            except Exception:
                if hasattr(self._landmarker, "_handle"):
                    self._landmarker._handle = None
        self._landmarker = None


def draw_face_eye_overlay(
    frame_bgr: np.ndarray,
    event: FaceEyeEvent,
    landmarks: Sequence[Any],
) -> np.ndarray:
    """Draws iris centers, eye corners, and gaze/expression status on a frame copy."""
    import cv2

    vis = frame_bgr.copy()
    h, w = vis.shape[:2]

    if len(landmarks) >= 474:
        # Eyes + eyebrows + mouth key points for visual feedback
        key_pts = (
            33, 133, 159, 145, 362, 263, 386, 374,  # eyes
            70, 63, 105, 66, 107, 336, 296, 334, 293, 300,  # eyebrows
            61, 291, 13, 14, 78, 308,  # mouth
        )
        for idx in key_pts:
            px, py = _xy(landmarks[idx])
            cv2.circle(vis, (int(px * w), int(py * h)), 2, (0, 220, 255), -1)
        for iris_idx in (468, 473):
            ix, iy = _xy(landmarks[iris_idx])
            cv2.circle(vis, (int(ix * w), int(iy * h)), 5, (0, 255, 180), 2)

    blink_tag = " | BLINK" if event.is_blinking else ""
    label = f"GAZE: {event.gaze} ({event.gaze_dwell_sec:.1f}s) | EXPR: {event.expression}{blink_tag}"
    cv2.rectangle(vis, (10, 10), (580, 48), (12, 18, 28), -1)
    cv2.putText(vis, label, (18, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 180), 2)
    return vis


def main(argv: list[str] | None = None) -> int:
    """Live camera smoke test: python -m vision_cam.face_eye --live --show."""
    import argparse
    import cv2
    from vision_cam.capture import CameraStream

    parser = argparse.ArgumentParser(description="Live eye gaze & facial expression test.")
    parser.add_argument("--live", action="store_true", help="Run live face/eye loop.")
    parser.add_argument("--show", action="store_true", help="Show live OpenCV window with overlay.")
    parser.add_argument("--source", default="", help="Override camera source (index or URL).")
    args, _ = parser.parse_known_args(argv)

    if not args.live:
        print("Run with --live --show to test eye gaze and expressions visually.")
        return 0

    source: int | str | None = None
    if args.source:
        source = int(args.source) if args.source.isdigit() else args.source

    analyzer = FaceEyeAnalyzer()
    print("Starting live face & eye test (press Q in window or Ctrl+C to stop)...")
    try:
        with CameraStream(source=source, force=True) as cam:
            while True:
                item = cam.get_latest_frame()
                if item is None:
                    time.sleep(0.03)
                    continue
                _, frame = item
                ev, landmarks = analyzer.analyze(frame, return_landmarks=True)
                if args.show:
                    vis = draw_face_eye_overlay(frame, ev, landmarks)
                    cv2.imshow("JARVIS Face & Eye Tracking (Q to quit)", vis)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("q"), 27):
                        break
                else:
                    print(f"[FaceEye] gaze={ev.gaze} dwell={ev.gaze_dwell_sec}s expr={ev.expression} blink={ev.is_blinking}")
                    time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if args.show:
            cv2.destroyAllWindows()
        analyzer.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
