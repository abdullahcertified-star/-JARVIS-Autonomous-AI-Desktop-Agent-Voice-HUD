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
        self._analysis_thread: Optional[threading.Thread] = None
        self._face_thread: Optional[threading.Thread] = None
        self._preview_lock = threading.Lock()
        self._preview_cond = threading.Condition(self._preview_lock)
        self._preview_seq: int = 0
        self._latest_preview_b64: str = ""
        self._latest_jpeg_bytes: bytes = b""
        self._overlay_lock = threading.Lock()
        self._cached_overlay: tuple[Optional[GestureEvent], list[Any], list[Any]] = (None, [], [])
        self._face_lock = threading.Lock()
        self._latest_face: tuple[FaceEyeEvent, list[Any]] = (FaceEyeEvent(), [])

        self.camera_enabled: bool = bool(force or config.CAMERA_ENABLED)
        self.hand_tracking_enabled: bool = True
        self.face_tracking_enabled: bool = True
        self.gesture_actions_enabled: bool = False
        self.show_tracing: bool = True
        self.preview_hd: bool = False

        self.latest_status: dict[str, Any] = {
            "camera_active": False,
            "gesture": "NONE",
            "movement": "STILL",
            "gaze": "CENTER",
            "expression": "NEUTRAL",
            "pointing_tip_xy": None,
            "hand_pointers": [],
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
        self._analysis_thread = threading.Thread(target=self._analysis_loop, daemon=True)
        self._analysis_thread.start()
        self._face_thread = threading.Thread(target=self._face_loop, daemon=True)
        self._face_thread.start()
        return self

    def stop(self) -> None:
        """Stops the vision loop, camera stream, and releases MediaPipe resources."""
        self._stop_event.set()
        with self._preview_cond:
            self._preview_cond.notify_all()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._analysis_thread is not None and self._analysis_thread.is_alive():
            self._analysis_thread.join(timeout=2.0)
        if self._face_thread is not None and self._face_thread.is_alive():
            self._face_thread.join(timeout=2.0)
        self._thread = None
        self._analysis_thread = None
        self._face_thread = None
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
            "camera_mirror": bool(getattr(self.stream, "mirror", False)),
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
        if "camera_mirror" in opts:
            self.stream.mirror = bool(opts["camera_mirror"])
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

    def get_preview_jpeg_bytes(self) -> bytes:
        with self._preview_lock:
            return self._latest_jpeg_bytes

    def wait_for_preview_frame(self, last_seq: int, timeout: float = 0.5) -> tuple[int, bytes]:
        """Blocks until a newer preview JPEG is available or timeout expires."""
        with self._preview_cond:
            if self._preview_seq == last_seq and not self._stop_event.is_set():
                self._preview_cond.wait(timeout=timeout)
            return self._preview_seq, self._latest_jpeg_bytes

    def scan_current_room(self) -> dict[str, Any]:
        """Scans the latest camera frame to map room surfaces & AR spawn zones."""
        from vision_cam.ar_scanner import scan_room_frame

        item = self.stream.get_latest_frame()
        if item is None:
            return {"success": False, "open_zones": [], "obstacles": [], "message": "Camera not active"}
        _, frame = item
        return scan_room_frame(frame)

    def _face_loop(self) -> None:
        """Runs FaceLandmarker independently at ~8 FPS on 256x144 so it never stalls hands."""
        last_ts = 0.0
        interval = 1.0 / 8.0
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            if not self.camera_enabled or not self.face_tracking_enabled:
                with self._face_lock:
                    self._latest_face = (FaceEyeEvent(timestamp=time.time()), [])
                self._stop_event.wait(0.2)
                continue

            item = self.stream.get_latest_frame()
            if item is not None:
                ts, frame = item
                if ts != last_ts:
                    last_ts = ts
                    try:
                        import cv2

                        face_frame = (
                            cv2.resize(frame, (256, 144))
                            if frame.shape[1] > 256 and hasattr(cv2, "resize")
                            else frame
                        )
                        f_ev, face_lms = self.face_analyzer.analyze(face_frame, now=ts, return_landmarks=True)
                        with self._face_lock:
                            self._latest_face = (f_ev, face_lms)
                        with self._overlay_lock:
                            prev_g, prev_hands, _ = self._cached_overlay
                            self._cached_overlay = (prev_g, prev_hands, face_lms)
                    except Exception as exc:
                        logger.debug("VisionRuntime face loop error: %s", exc)

            elapsed = time.monotonic() - t0
            self._stop_event.wait(max(0.03, interval - elapsed))

    def _analysis_loop(self) -> None:
        """Runs HandLandmarker independently with adaptive pacing so gestures stay instant."""
        last_ts = 0.0
        while not self._stop_event.is_set():
            target_fps = float(max(8, min(config.CAMERA_FPS, 15)))
            interval = 1.0 / target_fps
            t0 = time.monotonic()
            if not self.camera_enabled:
                self._stop_event.wait(0.2)
                continue

            item = self.stream.get_latest_frame()
            if item is not None:
                ts, frame = item
                if ts != last_ts:
                    last_ts = ts
                    try:
                        import cv2

                        ai_frame = (
                            cv2.resize(frame, (320, 180))
                            if frame.shape[1] > 320 and hasattr(cv2, "resize")
                            else frame
                        )
                        if self.hand_tracking_enabled:
                            g_ev, hands = self.gesture_analyzer.analyze(ai_frame, now=ts, return_landmarks=True)
                        else:
                            g_ev, hands = GestureEvent(timestamp=ts), []

                        with self._face_lock:
                            f_ev, face_lms = self._latest_face

                        self.fusion.update(g_ev, f_ev, now=ts)
                        if self.gesture_actions_enabled:
                            threading.Thread(
                                target=self.fusion.handle_standalone_gesture,
                                args=(g_ev,),
                                kwargs={"window": self.window, "now": ts},
                                daemon=True,
                            ).start()

                        with self._overlay_lock:
                            self._cached_overlay = (g_ev, hands, face_lms)

                        self.latest_status = {
                            "camera_active": True,
                            "gesture": g_ev.gesture,
                            "movement": g_ev.movement,
                            "gaze": f_ev.gaze,
                            "expression": f_ev.expression,
                            "pointing_tip_xy": g_ev.pointing_tip_xy,
                            "hand_pointers": [
                                {
                                    "gesture": p["gesture"],
                                    "tip_xy": list(p["tip_xy"]),
                                    "palm_xy": list(p["palm_xy"]) if p.get("palm_xy") else list(p["tip_xy"]),
                                    "palm_size": float(p.get("palm_size", 0.14)),
                                    "pinching": bool(p.get("pinching", False)),
                                    "finger_count": int(p.get("finger_count", 0)),
                                    "fingers": p.get("fingers") or {},
                                    "finger_tips": p.get("finger_tips") or {},
                                    "label": p.get("label", ""),
                                }
                                for p in getattr(g_ev, "hand_pointers", [])
                            ],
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
                        logger.debug("VisionRuntime analysis error: %s", exc)

            elapsed = time.monotonic() - t0
            # Always yield briefly (>=15ms) so audio/UI threads never starve on slower CPUs
            remaining = max(0.015, interval - elapsed)
            self._stop_event.wait(remaining)

    def _loop(self) -> None:
        """Encodes live camera preview frames with cached AI overlays at balanced CPU cost."""
        import cv2

        interval = 1.0 / 20.0
        last_ts = 0.0
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            if not self.camera_enabled:
                self._stop_event.wait(0.2)
                continue

            item = self.stream.get_latest_frame()
            if item is not None:
                ts, frame = item
                if ts != last_ts:
                    last_ts = ts
                    try:
                        with self._overlay_lock:
                            g_ev, hands, face_lms = self._cached_overlay

                        if self.preview_hd:
                            if frame.shape[1] > 720 and hasattr(cv2, "resize"):
                                h_f, w_f = frame.shape[:2]
                                base_img = cv2.resize(frame, (720, max(1, int(round(h_f * 720.0 / w_f)))))
                            else:
                                base_img = frame
                            jpeg_q = 72
                        else:
                            base_img = cv2.resize(frame, (480, 270))
                            jpeg_q = 65

                        if self.show_tracing and self.hand_tracking_enabled and g_ev is not None:
                            vis = draw_gesture_overlay(base_img, g_ev, hands)
                        else:
                            vis = base_img

                        if self.show_tracing and self.face_tracking_enabled and len(face_lms) >= 474:
                            if vis is base_img:
                                vis = base_img.copy()
                            h_v, w_v = vis.shape[:2]
                            for idx in (33, 133, 159, 145, 362, 263, 386, 374, 70, 63, 105, 66, 107, 336, 296, 334, 293, 300, 61, 291, 13, 14):
                                px, py = _face_xy(face_lms[idx])
                                cv2.circle(vis, (int(px * w_v), int(py * h_v)), 2, (0, 220, 255), -1)
                            for iris_idx in (468, 473):
                                ix, iy = _face_xy(face_lms[iris_idx])
                                cv2.circle(vis, (int(ix * w_v), int(iy * h_v)), 5, (0, 255, 180), 2)

                        ok_enc, buf = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_q])
                        if ok_enc:
                            raw_jpg = buf.tobytes()
                            with self._preview_cond:
                                self._latest_jpeg_bytes = raw_jpg
                                self._preview_seq += 1
                                self._preview_cond.notify_all()
                    except Exception as exc:
                        logger.debug("VisionRuntime preview error: %s", exc)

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
