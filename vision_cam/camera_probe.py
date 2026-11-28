"""Camera hardware & virtual webcam probe (including USB/Wi-Fi phone cameras)."""

from __future__ import annotations

import platform
import subprocess
import sys
from typing import Any


def _open_capture(cv2_mod: Any, source: int | str) -> tuple[Any, str]:
    """Opens a VideoCapture from an index or stream URL (e.g. DroidCam http://<ip>:4747/video)."""
    if isinstance(source, str):
        cap = cv2_mod.VideoCapture(source)
        return cap, "STREAM_URL"

    if platform.system() == "Windows" and hasattr(cv2_mod, "CAP_DSHOW"):
        cap = cv2_mod.VideoCapture(source, cv2_mod.CAP_DSHOW)
        if cap is not None and cap.isOpened():
            return cap, "CAP_DSHOW"
        if cap is not None:
            cap.release()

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
