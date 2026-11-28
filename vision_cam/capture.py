"""Thread-safe, isolated background camera capture stream for JARVIS."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

import numpy as np

from vision_cam import config
from vision_cam.camera_probe import _open_capture

logger = logging.getLogger("jarvis.vision_cam.capture")


_GAMMA_LUT: np.ndarray | None = None


def _get_gamma_lut(gamma: float = 0.86) -> np.ndarray:
    global _GAMMA_LUT
    if _GAMMA_LUT is None:
        table = np.array([((i / 255.0) ** gamma) * 255 for i in range(256)], dtype=np.uint8)
        _GAMMA_LUT = table
    return _GAMMA_LUT


def enhance_frame(frame: np.ndarray, cv2_mod: Any) -> np.ndarray:
    """Applies natural studio brightness lift, grain smoothing, and clean sharpness."""
    try:
        # 1. Gentle gamma lift for brighter, clearer face lighting without HDR halos
        bright = cv2_mod.LUT(frame, _get_gamma_lut(0.86))
        # 2. Light bilateral smoothing to reduce webcam grain while keeping edges crisp
        if hasattr(cv2_mod, "bilateralFilter"):
            smooth = cv2_mod.bilateralFilter(bright, 5, 30, 30)
        else:
            smooth = bright
        # 3. Subtle contrast + clean micro-sharpening
        adjusted = cv2_mod.convertScaleAbs(smooth, alpha=1.05, beta=4)
        blurred = cv2_mod.GaussianBlur(adjusted, (0, 0), 1.0)
        return cv2_mod.addWeighted(adjusted, 1.12, blurred, -0.12, 0)
    except Exception:
        return frame


class CameraStream:
    """Daemon-threaded camera reader keeping only the latest frame in memory."""

    def __init__(
        self,
        source: int | str | None = None,
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
        force: bool = False,
    ) -> None:
        self.source: int | str = config.CAMERA_SOURCE if source is None else source
        self.width = config.CAMERA_WIDTH if width is None else width
        self.height = config.CAMERA_HEIGHT if height is None else height
        self.fps = max(1, config.CAMERA_FPS if fps is None else fps)
        self.mirror = config.CAMERA_MIRROR
        self.enhance = config.CAMERA_ENHANCE
        self.force = force

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._latest: Optional[tuple[float, np.ndarray]] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "CameraStream":
        """Starts the background capture thread if CAMERA_ENABLED or force=True."""
        if not self.force and not config.CAMERA_ENABLED:
            logger.debug("CameraStream skipped: JARVIS_CAMERA_ENABLED is false.")
            return self

        if self.is_running:
            return self

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        """Stops the capture thread and waits cleanly for release."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def __enter__(self) -> "CameraStream":
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()

    def get_latest_frame(self) -> Optional[tuple[float, np.ndarray]]:
        """Returns (timestamp, frame_copy) or None if no frame is available."""
        with self._lock:
            if self._latest is None:
                return None
            ts, frame = self._latest
            return ts, frame.copy()

    def _open_device(self, cv2_mod: Any) -> Any:
        cap, _backend = _open_capture(cv2_mod, self.source)
        if cap is not None and cap.isOpened():
            if hasattr(cv2_mod, "CAP_PROP_BUFFERSIZE"):
                cap.set(cv2_mod.CAP_PROP_BUFFERSIZE, 1)
            if isinstance(self.source, int):
                cap.set(cv2_mod.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2_mod.CAP_PROP_FRAME_HEIGHT, self.height)
                cap.set(cv2_mod.CAP_PROP_FPS, self.fps)
            return cap
        if cap is not None:
            cap.release()
        return None

    def _capture_loop(self) -> None:
        import cv2

        is_stream_url = isinstance(self.source, str)
        frame_interval = 1.0 / float(self.fps)
        cap = None
        consecutive_failures = 0

        try:
            while not self._stop_event.is_set():
                if cap is None:
                    cap = self._open_device(cv2)
                    if cap is None:
                        self._stop_event.wait(1.0)
                        continue
                    consecutive_failures = 0

                t_start = time.monotonic()
                ret, frame = cap.read()
                if ret and frame is not None and getattr(frame, "size", 0) > 0:
                    if self.mirror and hasattr(cv2, "flip"):
                        frame = cv2.flip(frame, 1)
                    if self.enhance and hasattr(cv2, "LUT"):
                        frame = enhance_frame(frame, cv2)
                    consecutive_failures = 0
                    with self._lock:
                        self._latest = (time.time(), frame)
                else:
                    consecutive_failures += 1
                    if consecutive_failures >= 5:
                        logger.warning("CameraStream lost signal (%d failures); reconnecting...", consecutive_failures)
                        cap.release()
                        cap = None
                        self._stop_event.wait(0.5)
                        continue

                # Stream URLs (DroidCam MJPEG) block naturally on cap.read();
                # sleeping here causes FFmpeg/TCP buffer backlog (10-15s lag).
                if not is_stream_url:
                    elapsed = time.monotonic() - t_start
                    remaining = frame_interval - elapsed
                    if remaining > 0:
                        self._stop_event.wait(remaining)
        finally:
            if cap is not None:
                cap.release()
