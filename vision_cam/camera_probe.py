"""Camera hardware & virtual webcam probe (including USB/Wi-Fi phone cameras)."""

from __future__ import annotations

import platform
import subprocess
import sys
import threading
import urllib.request
from typing import Any


class _HttpMjpegCapture:
    """Zero-buffer HTTP MJPEG reader that drains the socket and keeps only the latest frame."""

    def __init__(self, url: str, cv2_mod: Any, timeout: float = 3.0) -> None:
        self._url = url
        self._cv2 = cv2_mod
        self._cond = threading.Condition()
        self._stop_event = threading.Event()
        self._latest_jpg: bytes = b""
        self._seq: int = 0
        self._opened = False
        self._resp: Any = None
        self._thread: threading.Thread | None = None

        req = urllib.request.Request(url, headers={"Connection": "keep-alive"})
        resp = urllib.request.urlopen(req, timeout=timeout)
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "multipart" not in ctype and "jpeg" not in ctype and "mjpeg" not in ctype:
            resp.close()
            raise ValueError(f"Not an MJPEG Content-Type: {ctype}")

        self._resp = resp
        self._opened = True
        self._thread = threading.Thread(target=self._drain_loop, daemon=True)
        self._thread.start()

    def _drain_loop(self) -> None:
        buf = bytearray()
        read_fn = getattr(self._resp, "read1", None) or self._resp.read
        try:
            while not self._stop_event.is_set():
                chunk = read_fn(65536)
                if not chunk:
                    break
                buf.extend(chunk)

                # Extract all complete JPEGs in buf, keeping only the newest one
                newest_jpg: bytes | None = None
                while True:
                    soi = buf.find(b"\xff\xd8")
                    if soi == -1:
                        if len(buf) > 65536:
                            del buf[:-2]
                        break
                    eoi = buf.find(b"\xff\xd9", soi + 2)
                    if eoi == -1:
                        if soi > 0:
                            del buf[:soi]
                        break
                    newest_jpg = bytes(buf[soi : eoi + 2])
                    del buf[: eoi + 2]

                if newest_jpg is not None:
                    with self._cond:
                        self._latest_jpg = newest_jpg
                        self._seq += 1
                        self._cond.notify_all()
        except Exception:
            pass
        finally:
            self._opened = False
            with self._cond:
                self._cond.notify_all()

    def isOpened(self) -> bool:
        return self._opened

    def set(self, _prop: int, _value: float) -> bool:
        return True

    def get(self, _prop: int) -> float:
        return 0.0

    def read(self) -> tuple[bool, Any]:
        import numpy as np

        with self._cond:
            if not self._opened and not self._latest_jpg:
                return False, None
            start_seq = self._seq
            if self._latest_jpg == b"" or start_seq == getattr(self, "_last_read_seq", 0):
                self._cond.wait(timeout=2.0)
            if not self._latest_jpg or self._seq == getattr(self, "_last_read_seq", 0):
                return False, None
            jpg = self._latest_jpg
            self._last_read_seq = self._seq

        arr = np.frombuffer(jpg, dtype=np.uint8)
        frame = self._cv2.imdecode(arr, self._cv2.IMREAD_COLOR)
        if frame is None or getattr(frame, "size", 0) == 0:
            return False, None
        return True, frame

    def release(self) -> None:
        self._stop_event.set()
        self._opened = False
        try:
            if self._resp is not None:
                self._resp.close()
        except Exception:
            pass
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)


def _open_capture(cv2_mod: Any, source: int | str) -> tuple[Any, str]:
    """Opens a VideoCapture from an index or stream URL (e.g. DroidCam http://<ip>:4747/video)."""
    if isinstance(source, str):
        if source.lower().startswith(("http://", "https://")) and hasattr(cv2_mod, "imdecode"):
            try:
                cap = _HttpMjpegCapture(source, cv2_mod)
                if cap.isOpened():
                    return cap, "HTTP_MJPEG"
            except Exception:
                pass
        cap = cv2_mod.VideoCapture(source)
        return cap, "STREAM_URL"

    if platform.system() == "Windows" and hasattr(cv2_mod, "CAP_DSHOW"):
        cap = cv2_mod.VideoCapture(source, cv2_mod.CAP_DSHOW)
        if cap is not None and cap.isOpened():
            if not hasattr(cv2_mod, "imdecode"):
                return cap, "CAP_DSHOW"
            ret, frame = cap.read()
            if ret and frame is not None and getattr(frame, "size", 0) > 0 and int(frame.max()) > 0:
                return cap, "CAP_DSHOW"
            cap.release()
        elif cap is not None:
            cap.release()
        return None, "NONE"

    cap = cv2_mod.VideoCapture(source)
    return cap, "DEFAULT"


def probe_stream_url(url: str, test_frames: int = 5) -> dict[str, Any] | None:
    """Tests reading frames from an HTTP/RTSP camera stream URL (e.g. DroidCam / IP Webcam)."""
    import cv2

    cap = None
    try:
        cap, backend = _open_capture(cv2, url)
        if cap is None or not cap.isOpened():
            return None
        frames_read = 0
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        for _ in range(test_frames):
            ret, frame = cap.read()
            if ret and frame is not None and getattr(frame, "size", 0) > 0:
                frames_read += 1
                if width == 0 or height == 0:
                    height, width = frame.shape[:2]
        if frames_read == 0:
            return None
        return {
            "index": url,
            "width": width,
            "height": height,
            "fps": round(fps, 1),
            "frames_read": frames_read,
            "test_frames": test_frames,
            "backend": backend,
        }
    finally:
        if cap is not None:
            cap.release()


def probe_cameras(max_index: int = 5, test_frames: int = 5) -> list[dict[str, Any]]:
    """Scans camera indices 0..max_index and returns working devices."""
    import cv2

    working: list[dict[str, Any]] = []
    for idx in range(max_index + 1):
        cap = None
        try:
            cap, backend = _open_capture(cv2, idx)
            if cap is None or not cap.isOpened():
                continue

            frames_read = 0
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)

            for _ in range(test_frames):
                ret, frame = cap.read()
                if ret and frame is not None and getattr(frame, "size", 0) > 0:
                    frames_read += 1
                    if width == 0 or height == 0:
                        height, width = frame.shape[:2]

            if frames_read > 0:
                working.append(
                    {
                        "index": idx,
                        "width": width,
                        "height": height,
                        "fps": round(fps, 1),
                        "frames_read": frames_read,
                        "test_frames": test_frames,
                        "backend": backend,
                    }
                )
        finally:
            if cap is not None:
                cap.release()

    return working


def setup_adb_usb_forward(port: int = 4747) -> tuple[bool, str]:
    """Sets up ADB TCP port forwarding for DroidCam over USB debugging."""
    try:
        dev_res = subprocess.run(
            ["adb", "devices"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        lines = [ln.strip() for ln in (dev_res.stdout or "").splitlines()[1:] if ln.strip()]
        attached = [ln for ln in lines if ln.endswith("\tdevice") or " device" in ln]
        if not attached:
            return False, "No authorized Android device found via 'adb devices'. Plug in USB & accept USB Debugging prompt."

        fwd_res = subprocess.run(
            ["adb", "forward", f"tcp:{port}", f"tcp:{port}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if fwd_res.returncode != 0:
            return False, f"adb forward failed: {(fwd_res.stderr or fwd_res.stdout).strip()}"
        return True, f"http://127.0.0.1:{port}/video"
    except FileNotFoundError:
        return False, "'adb' not found in PATH. Install Android Platform Tools."
    except Exception as exc:
        return False, f"ADB error: {exc}"


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for probing connected webcams and phone virtual cameras."""
    import argparse

    parser = argparse.ArgumentParser(description="Probe local/virtual webcams or DroidCam stream URL.")
    parser.add_argument("--url", default="", help="Optional stream URL, e.g. http://192.168.1.10:4747/video")
    parser.add_argument("--usb", action="store_true", help="Forward DroidCam over ADB USB debugging and probe localhost:4747")
    args, _ = parser.parse_known_args(argv)

    try:
        if args.usb:
            ok_adb, info = setup_adb_usb_forward(4747)
            if not ok_adb:
                print(info)
                return 1
            cam = probe_stream_url(info)
            cameras = [cam] if cam else []
        elif args.url:
            cam = probe_stream_url(args.url)
            cameras = [cam] if cam else []
        else:
            cameras = probe_cameras()
    except ImportError as exc:
        print(f"Missing dependency: {exc}. Install with: .venv\\Scripts\\python -m pip install opencv-python")
        return 1

    if not cameras:
        print("No working cameras found (scanned indices 0..5).")
        print("DroidCam option A: Install DroidCam PC Client & connect via Wi-Fi/USB, then re-run.")
        print("DroidCam option B: Run with your phone's DroidCam URL: .venv\\Scripts\\python -m vision_cam.camera_probe --url http://<PHONE_IP>:4747/video")
        return 1

    print(f"Found {len(cameras)} working camera(s):")
    for cam in cameras:
        print(
            f"  Source {cam['index']}: {cam['width']}x{cam['height']} @ {cam['fps']}fps "
            f"({cam['frames_read']}/{cam['test_frames']} frames ok, {cam['backend']})"
        )
    print(f"\nTip: Add JARVIS_CAMERA_SOURCE={cameras[0]['index']} to your .env file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
