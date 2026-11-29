"""Thread-safe, isolated background camera capture stream for JARVIS."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

import numpy as np

from vision_cam import config
from vision_cam.camera_probe import _open_capture, setup_adb_usb_forward

logger = logging.getLogger("jarvis.vision_cam.capture")


_GAMMA_LUT: np.ndarray | None = None


def _get_gamma_lut(gamma: float = 0.86) -> np.ndarray:
    global _GAMMA_LUT
    if _GAMMA_LUT is None:
        table = np.array([((i / 255.0) ** gamma) * 255 for i in range(256)], dtype=np.uint8)
        _GAMMA_LUT = table
    return _GAMMA_LUT


def enhance_frame(frame: np.ndarray, cv2_mod: Any) -> np.ndarray:
    """Applies fast (<2ms) studio brightness lift without slowing capture."""
    try:
        bright = cv2_mod.LUT(frame, _get_gamma_lut(0.88))
        return cv2_mod.convertScaleAbs(bright, alpha=1.04, beta=3)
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
            out = frame.copy()
        return ts, out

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

        # Smart fallback: if default index 0 has no local webcam, try DroidCam USB stream
        if self.source == 0:
            ok_adb, url = setup_adb_usb_forward(4747)
            fallback_url = url if ok_adb else "http://127.0.0.1:4747/video"
            cap2, _ = _open_capture(cv2_mod, fallback_url)
            if cap2 is not None and cap2.isOpened():
                if hasattr(cv2_mod, "CAP_PROP_BUFFERSIZE"):
                    cap2.set(cv2_mod.CAP_PROP_BUFFERSIZE, 1)
                self.source = fallback_url
                return cap2
            if cap2 is not None:
                cap2.release()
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

                # Real cameras block naturally on cap.read(); sleeping frame_interval
                # causes driver ring-buffer lag when camera FPS > 1/frame_interval.
                # Only yield briefly if cap.read() returned instantaneously (e.g. mocks).
                if not is_stream_url:
                    elapsed = time.monotonic() - t_start
                    if elapsed < 0.002:
                        self._stop_event.wait(0.005)
        finally:
            if cap is not None:
                cap.release()
