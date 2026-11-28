"""Multimodal Fusion Engine: combines Voice + Hand Gestures + Eye Gaze + Expressions."""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Any, Optional

import numpy as np

from vision_cam import config
from vision_cam.face_eye import FaceEyeEvent
from vision_cam.gestures import GestureEvent

_DEICTIC_PATTERNS = (
    r"\bexplain\s+this\b",
    r"\bwhat\s+is\s+this\b",
    r"\bwhat\s+am\s+i\s+pointing\s+at\b",
    r"\bidentify\s+this\b",
    r"\bdescribe\s+this\b",
    r"\bwhat\s+does\s+this\s+do\b",
    r"\bye\s+kya\s+hai\b",
    r"\byeh\s+kya\s+hai\b",
    r"\bisko\s+explain\s+karo\b",
    r"\biske\s+baray\s+mein\b",
    r"\bis\s+cheez\b",
)


def is_deictic_query(text: str) -> bool:
    """Returns True if the spoken transcript refers to an object in front of the camera."""
    lowered = (text or "").lower().strip()
    if not lowered:
        return False
    return any(re.search(pat, lowered) for pat in _DEICTIC_PATTERNS)


class MultimodalFusionEngine:
    """Maintains a rolling multimodal context buffer and fuses voice + vision events."""

    def __init__(self, window_sec: float | None = None, action_cooldown_sec: float = 2.5) -> None:
        self.window_sec = config.FUSION_WINDOW_SEC if window_sec is None else float(window_sec)
        self.action_cooldown_sec = float(action_cooldown_sec)
        self._lock = threading.Lock()
        self._history: deque[tuple[float, Optional[GestureEvent], Optional[FaceEyeEvent]]] = deque(maxlen=40)
        self._prev_gesture: str = "NONE"
        self._last_action_time: dict[str, float] = {}

    def update(
        self,
        gesture_event: Optional[GestureEvent] = None,
        face_event: Optional[FaceEyeEvent] = None,
        now: float | None = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._history.append((ts, gesture_event, face_event))

    def get_recent_pointing(self, now: float | None = None) -> Optional[GestureEvent]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            for item_ts, gest, _face in reversed(self._history):
                if (ts - item_ts) > self.window_sec:
                    break
                if gest is not None and gest.gesture == "POINTING" and gest.pointing_tip_xy is not None:
                    return gest
        return None

    def get_recent_expression(self, now: float | None = None) -> str:
        ts = time.time() if now is None else float(now)
        with self._lock:
            for item_ts, _gest, face in reversed(self._history):
                if (ts - item_ts) > self.window_sec:
                    break
                if face is not None and face.expression != "NEUTRAL":
                    return face.expression
        return "NEUTRAL"

    def prepare_visual_prompt(
        self,
        transcript: str,
        frame_bgr: np.ndarray,
        now: float | None = None,
    ) -> tuple[bytes, str]:
        """Annotates the frame with any recent pointing reticle, encodes JPEG, and builds prompt."""
        import cv2

        ts = time.time() if now is None else float(now)
        vis = frame_bgr.copy()
        h, w = vis.shape[:2]

        pointing = self.get_recent_pointing(now=ts)
        expression = self.get_recent_expression(now=ts)

        notes: list[str] = []
        if pointing is not None and pointing.pointing_tip_xy is not None:
            px = int(pointing.pointing_tip_xy[0] * w)
            py = int(pointing.pointing_tip_xy[1] * h)
            cv2.circle(vis, (px, py), 18, (0, 215, 255), 3)
            cv2.circle(vis, (px, py), 5, (0, 255, 255), -1)
            if pointing.pointing_vector is not None:
                ex = int(px + pointing.pointing_vector[0] * w * 1.4)
                ey = int(py + pointing.pointing_vector[1] * h * 1.4)
                cv2.arrowedLine(vis, (px, py), (ex, ey), (0, 255, 255), 2, tipLength=0.25)
            notes.append(
                f"The user is pointing at normalized coordinates ({pointing.pointing_tip_xy[0]:.2f}, {pointing.pointing_tip_xy[1]:.2f}), marked with a cyan/yellow target reticle."
            )

        if expression in ("CONFUSED", "SAD"):
            notes.append(f"The user's facial expression looks {expression}; keep the explanation clear and simple.")

        ok_enc, buf = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        jpeg_bytes = buf.tobytes() if ok_enc else b""

        if notes:
            enriched_prompt = f"{transcript.strip()}\n[Visual Context: {' '.join(notes)}]"
        else:
            enriched_prompt = transcript.strip()

        return jpeg_bytes, enriched_prompt

    def handle_standalone_gesture(
        self,
        gesture_event: GestureEvent,
        window: Any = None,
        now: float | None = None,
    ) -> Optional[dict[str, Any]]:
        """Maps discrete triggered gestures to safe JARVIS actions with edge-triggering."""
        if not gesture_event:
            self._prev_gesture = "NONE"
            return None

        curr = gesture_event.gesture
        was_same = (curr == self._prev_gesture)
        self._prev_gesture = curr

        if not gesture_event.triggered or was_same:
            return None

        ts = time.time() if now is None else float(now)
        last_t = self._last_action_time.get(curr, -1e9)
        if (ts - last_t) < self.action_cooldown_sec:
            return None

        if curr == "THUMBS_UP" and window is not None:
            if hasattr(window, "has_pending_confirmation") and window.has_pending_confirmation():
                self._last_action_time[curr] = ts
                approved = window.resolve_active_confirmation(True)
                return {"success": bool(approved), "message": "Confirmed via THUMBS_UP gesture"}

        if curr == "OPEN_PALM":
            from dispatcher import dispatch
            self._last_action_time[curr] = ts
            return dispatch({"action": "media", "operation": "play_pause"})

        return None


def main(argv: list[str] | None = None) -> int:
    """Live combined multimodal test: python -m vision_cam.fusion --live --show."""
    import argparse
    import cv2
    from vision_cam.capture import CameraStream
    from vision_cam.face_eye import FaceEyeAnalyzer, _xy as _face_xy
    from vision_cam.gestures import GestureAnalyzer, draw_gesture_overlay

    parser = argparse.ArgumentParser(description="Live combined Gesture + Face/Eye + Fusion test.")
    parser.add_argument("--live", action="store_true", help="Run live multimodal fusion loop.")
    parser.add_argument("--show", action="store_true", help="Show live OpenCV window.")
    parser.add_argument("--source", default="", help="Override camera source (index or URL).")
    args, _ = parser.parse_known_args(argv)

    if not args.live:
        print("Run with --live --show to test combined gestures, eye gaze, and expressions.")
        return 0

    source: int | str | None = None
    if args.source:
        source = int(args.source) if args.source.isdigit() else args.source

    gest_analyzer = GestureAnalyzer()
    face_analyzer = FaceEyeAnalyzer()
    fusion = MultimodalFusionEngine()
    print("Starting combined multimodal test (press Q in window or Ctrl+C to stop)...")
    try:
        with CameraStream(source=source, force=True) as cam:
            while True:
                item = cam.get_latest_frame()
                if item is None:
                    time.sleep(0.03)
                    continue
                _, frame = item
                g_ev, hands = gest_analyzer.analyze(frame, return_landmarks=True)
                f_ev, face_lms = face_analyzer.analyze(frame, return_landmarks=True)
                fusion.update(g_ev, f_ev)

                if args.show:
                    vis = draw_gesture_overlay(frame, g_ev, hands)
                    if len(face_lms) >= 474:
                        for idx in (33, 133, 159, 145, 362, 263, 386, 374, 70, 63, 105, 66, 107, 336, 296, 334, 293, 300, 61, 291, 13, 14):
                            px, py = _face_xy(face_lms[idx])
                            cv2.circle(vis, (int(px * vis.shape[1]), int(py * vis.shape[0])), 2, (0, 220, 255), -1)
                        for iris_idx in (468, 473):
                            ix, iy = _face_xy(face_lms[iris_idx])
                            cv2.circle(vis, (int(ix * vis.shape[1]), int(iy * vis.shape[0])), 5, (0, 255, 180), 2)
                    cv2.rectangle(vis, (10, 54), (540, 88), (12, 18, 28), -1)
                    cv2.putText(
                        vis,
                        f"GAZE: {f_ev.gaze} ({f_ev.gaze_dwell_sec:.1f}s) | EXPR: {f_ev.expression}",
                        (18, 78),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.62,
                        (255, 220, 100),
                        2,
                    )
                    cv2.imshow("JARVIS Multimodal Fusion (Q to quit)", vis)
                    if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                        break
                else:
                    print(f"[Fusion] gesture={g_ev.gesture} gaze={f_ev.gaze} expr={f_ev.expression}")
                    time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if args.show:
            cv2.destroyAllWindows()
        gest_analyzer.close()
        face_analyzer.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
