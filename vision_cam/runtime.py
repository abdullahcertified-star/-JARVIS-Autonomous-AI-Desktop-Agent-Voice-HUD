"""Isolated background VisionRuntime coordinating Capture, Gestures, Face/Eye, and Fusion."""

from __future__ import annotations

import base64
import logging
import threading
import time
from typing import Any, Optional

from vision_cam import config
from vision_cam.capture import CameraStream
from vision_cam.face_eye import FaceEyeAnalyzer, FaceEyeEvent, _xy as _face_xy
from vision_cam.fusion import MultimodalFusionEngine, is_deictic_query
from vision_cam.gestures import GestureAnalyzer, GestureEvent, draw_gesture_overlay

logger = logging.getLogger("jarvis.vision_cam.runtime")


class VisionRuntime:
    """Runs multimodal vision analysis in a daemon thread when CAMERA_ENABLED=true."""

    def __init__(
        self,
        window: Any = None,
        force: bool = False,
        stream: Optional[CameraStream] = None,
        gesture_analyzer: Optional[GestureAnalyzer] = None,
        face_analyzer: Optional[FaceEyeAnalyzer] = None,
        fusion: Optional[MultimodalFusionEngine] = None,
    ) -> None:
        self.window = window
        self.force = force
        self.stream = stream or CameraStream(force=force)
        self.gesture_analyzer = gesture_analyzer or GestureAnalyzer()
        self.face_analyzer = face_analyzer or FaceEyeAnalyzer()
        self.fusion = fusion or MultimodalFusionEngine()

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._preview_lock = threading.Lock()
        self._latest_preview_b64: str = ""

        self.camera_enabled: bool = bool(force or config.CAMERA_ENABLED)
        self.hand_tracking_enabled: bool = True
        self.face_tracking_enabled: bool = True
        self.gesture_actions_enabled: bool = True
        self.show_tracing: bool = True
        self.preview_hd: bool = False

        self.latest_status: dict[str, Any] = {
            "camera_active": False,
            "gesture": "NONE",
            "movement": "STILL",
            "gaze": "CENTER",
            "expression": "NEUTRAL",
        }
        self._last_pushed_status: tuple[bool, str, str, str, str] | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "VisionRuntime":
        """Starts CameraStream and the vision analysis loop if enabled."""
        if not self.force and not config.CAMERA_ENABLED:
            logger.debug("VisionRuntime skipped: JARVIS_CAMERA_ENABLED is false.")
            return self

        if self.is_running:
            return self

        self._stop_event.clear()
        self.stream.start()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        """Stops the vision loop, camera stream, and releases MediaPipe resources."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self.stream.stop()
        self.gesture_analyzer.close()
        self.face_analyzer.close()

    def get_options(self) -> dict[str, bool]:
        return {
            "camera_enabled": self.camera_enabled,
            "hand_tracking_enabled": self.hand_tracking_enabled,
            "face_tracking_enabled": self.face_tracking_enabled,
            "gesture_actions_enabled": self.gesture_actions_enabled,
            "show_tracing": self.show_tracing,
        }

    def set_options(self, opts: dict[str, Any]) -> dict[str, bool]:
        if "hand_tracking_enabled" in opts:
            self.hand_tracking_enabled = bool(opts["hand_tracking_enabled"])
        if "face_tracking_enabled" in opts:
            self.face_tracking_enabled = bool(opts["face_tracking_enabled"])
        if "gesture_actions_enabled" in opts:
            self.gesture_actions_enabled = bool(opts["gesture_actions_enabled"])
        if "show_tracing" in opts:
            self.show_tracing = bool(opts["show_tracing"])
        if "preview_hd" in opts:
            self.preview_hd = bool(opts["preview_hd"])
        if "camera_enabled" in opts:
            want_cam = bool(opts["camera_enabled"])
            if want_cam and not self.camera_enabled:
                self.camera_enabled = True
                self.stream.force = True
                if not self.is_running:
                    self.force = True
                    self.start()
                else:
                    self.stream.start()
            elif not want_cam and self.camera_enabled:
                self.camera_enabled = False
                self.stream.stop()
                with self._preview_lock:
                    self._latest_preview_b64 = ""
                self.latest_status["camera_active"] = False
                if self.window is not None and hasattr(self.window, "set_vision_status"):
                    self.window.set_vision_status(camera_active=False)
        return self.get_options()

    def get_preview_data_url(self) -> str:
        with self._preview_lock:
            return self._latest_preview_b64

    def _loop(self) -> None:
        import cv2
        interval = 1.0 / float(max(1, min(config.CAMERA_FPS, 12)))
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            if not self.camera_enabled:
                self._stop_event.wait(0.2)
                continue

            item = self.stream.get_latest_frame()
            if item is not None:
                ts, frame = item
                try:
                    if self.hand_tracking_enabled:
                        g_ev, hands = self.gesture_analyzer.analyze(frame, now=ts, return_landmarks=True)
                    else:
                        g_ev, hands = GestureEvent(timestamp=ts), []

                    if self.face_tracking_enabled:
                        f_ev, face_lms = self.face_analyzer.analyze(frame, now=ts, return_landmarks=True)
                    else:
                        f_ev, face_lms = FaceEyeEvent(timestamp=ts), []

                    self.fusion.update(g_ev, f_ev, now=ts)
                    if self.gesture_actions_enabled:
                        self.fusion.handle_standalone_gesture(g_ev, window=self.window, now=ts)

                    # Build compact JPEG preview for HUD
                    vis = draw_gesture_overlay(frame, g_ev, hands) if (self.show_tracing and self.hand_tracking_enabled) else frame.copy()
                    if self.show_tracing and self.face_tracking_enabled and len(face_lms) >= 474:
                        h_v, w_v = vis.shape[:2]
                        for idx in (33, 133, 159, 145, 362, 263, 386, 374, 70, 63, 105, 66, 107, 336, 296, 334, 293, 300, 61, 291, 13, 14):
                            px, py = _face_xy(face_lms[idx])
                            cv2.circle(vis, (int(px * w_v), int(py * h_v)), 2, (0, 220, 255), -1)
                        for iris_idx in (468, 473):
                            ix, iy = _face_xy(face_lms[iris_idx])
                            cv2.circle(vis, (int(ix * w_v), int(iy * h_v)), 5, (0, 255, 180), 2)

                    if self.preview_hd:
                        preview_img = vis
                        jpeg_q = 85
                    else:
                        preview_img = cv2.resize(vis, (480, 270))
                        jpeg_q = 72
                    ok_enc, buf = cv2.imencode(".jpg", preview_img, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_q])
                    if ok_enc:
                        b64 = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")
                        with self._preview_lock:
                            self._latest_preview_b64 = b64

                    self.latest_status = {
                        "camera_active": True,
                        "gesture": g_ev.gesture,
                        "movement": g_ev.movement,
                        "gaze": f_ev.gaze,
                        "expression": f_ev.expression,
                    }
                    sig = (True, g_ev.gesture, g_ev.movement, f_ev.gaze, f_ev.expression)
                    if sig != self._last_pushed_status and self.window is not None and hasattr(self.window, "set_vision_status"):
                        self._last_pushed_status = sig
                        self.window.set_vision_status(
                            gesture=g_ev.gesture,
                            movement=g_ev.movement,
                            gaze=f_ev.gaze,
                            expression=f_ev.expression,
                            camera_active=True,
                        )
                except Exception as exc:
                    logger.debug("VisionRuntime frame error: %s", exc)

            remaining = interval - (time.monotonic() - t0)
            if remaining > 0:
                self._stop_event.wait(remaining)

    def get_latest_jpeg(self, annotate_pointing: bool = True) -> Optional[bytes]:
        """Returns the latest camera frame encoded as JPEG (annotated if pointing)."""
        item = self.stream.get_latest_frame()
        if item is None:
            return None
        ts, frame = item
        if annotate_pointing:
            jpeg, _ = self.fusion.prepare_visual_prompt("", frame, now=ts)
            return jpeg or None
        import cv2
        ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
        return buf.tobytes() if ok_enc else None

    def get_visual_context_for_query(self, transcript: str) -> Optional[tuple[bytes, str]]:
        """If transcript is a deictic query ('explain this'), returns (jpeg_bytes, enriched_prompt)."""
        if not is_deictic_query(transcript):
            return None
        item = self.stream.get_latest_frame()
        if item is None:
            return None
        ts, frame = item
        return self.fusion.prepare_visual_prompt(transcript, frame, now=ts)
