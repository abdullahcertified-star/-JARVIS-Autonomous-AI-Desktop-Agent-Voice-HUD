"""JARVIS interface: a Next.js/Three.js app (voice/web/) rendered in a
native pywebview window, showing a glowing particle sphere that reacts to
voice state (booting/idle/listening/thinking/speaking/error), plus a real
scrolling conversation log and a dashboard view.

Python still does 100% of the actual work (mic, wake word, transcription,
TTS) -- this module is purely the visual layer plus the thin bridge that
drives it. voice/main.py calls JarvisWindow.set_state()/set_level()/
add_message() exactly as before; those still map to the same-named global
JS functions (see voice/web/lib/bridge.ts), just running inside the
Next.js page instead of a hand-written HTML string now.
"""

from __future__ import annotations

import functools
import http.server
import json
import logging
import os
import threading
from pathlib import Path
from typing import Literal, Optional

import webview

logger = logging.getLogger("jarvis.ui")

State = Literal["booting", "idle", "listening", "thinking", "speaking", "error"]

_WEB_OUT_DIR = Path(__file__).parent / "web" / "out"

_active_window_instance: Optional["JarvisWindow"] = None


def get_active_window() -> Optional["JarvisWindow"]:
    """Returns the active JarvisWindow instance if the HUD is open."""
    return _active_window_instance



def _start_static_server(directory: Path) -> int:
    """Serves the Next.js static export and /vision.mjpeg on 127.0.0.1 on a free port."""
    import time

    class _HudHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/browser.status"):
                from browser_engine import get_browser_manager

                payload = json.dumps({"success": True, **get_browser_manager().get_status()}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path.startswith("/browser.cancel"):
                from browser_engine import get_browser_manager

                payload = json.dumps(get_browser_manager().cancel_current_task()).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path.startswith("/vision.status"):
                win = get_active_window()
                rt = getattr(win, "vision_runtime", None) if win else None
                payload = json.dumps(
                    {
                        "camera_active": bool(rt and getattr(rt, "camera_enabled", False)),
                        "camera_mirror": bool(rt and getattr(getattr(rt, "stream", None), "mirror", False)),
                        "status": getattr(rt, "latest_status", None) if rt else None,
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path.startswith("/vision.mjpeg"):
                import socket
                try:
                    self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except Exception:
                    pass
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.end_headers()
                last_seq = -1
                last_sent = b""
                try:
                    self.wfile.write(b"--frame\r\n")
                    self.wfile.flush()
                    while True:
                        win = get_active_window()
                        rt = getattr(win, "vision_runtime", None) if win else None
                        if rt is not None and hasattr(rt, "wait_for_preview_frame"):
                            last_seq, jpg = rt.wait_for_preview_frame(last_seq, timeout=0.5)
                        else:
                            jpg = rt.get_preview_jpeg_bytes() if rt else b""
                            if not jpg or jpg is last_sent:
                                time.sleep(0.03)
                                continue
                        if jpg and jpg is not last_sent:
                            last_sent = jpg
                            self.wfile.write(
                                b"Content-Type: image/jpeg\r\nContent-Length: "
                                + str(len(jpg)).encode("ascii")
                                + b"\r\n\r\n"
                                + jpg
                                + b"\r\n--frame\r\n"
                            )
                            self.wfile.flush()
                except Exception:
                    return
            super().do_GET()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HudHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server.server_address[1]


class _Api:
    def __init__(
        self,
        window: webview.Window,
        muted_event: threading.Event,
        window_wrapper: Optional["JarvisWindow"] = None,
    ) -> None:
        self._window = window
        self._muted_event = muted_event
        self._window_wrapper = window_wrapper
        self._is_fullscreen = False
        self._is_maximized = False

    def close(self) -> None:
        self._window.destroy()

    def minimize(self) -> None:
        try:
            self._window.minimize()
        except Exception:
            pass

    def maximize(self) -> bool:
        try:
            if self._is_maximized:
                self._window.restore()
                self._is_maximized = False
            else:
                self._window.maximize()
                self._is_maximized = True
            return self._is_maximized
        except Exception:
            return self._is_maximized

    def toggle_fullscreen(self) -> bool:
        try:
            self._window.toggle_fullscreen()
            self._is_fullscreen = not self._is_fullscreen
            return self._is_fullscreen
        except Exception:
            return False

    def restore_window(self) -> None:
        try:
            self._window.restore()
        except Exception:
            pass

    def resize_window(self, width: int, height: int) -> None:
        try:
            self._window.restore()
        except Exception:
            pass
        try:
            self._window.resize(width, height)
        except Exception:
            pass

    def toggle_mute(self) -> None:
        if self._muted_event.is_set():
            self._muted_event.clear()
        else:
            self._muted_event.set()
        self._window.evaluate_js(f"setMuted({'true' if self._muted_event.is_set() else 'false'})")

    def toggle_system_mute(self) -> dict:
        try:
            from actions.system import volume_mute
            return volume_mute({})
        except Exception as exc:
            return {"success": False, "message": str(exc)}

    def set_volume(self, level: int) -> dict:
        try:
            from actions.system import _set_volume
            return _set_volume({"level": level})
        except Exception as exc:
            return {"success": False, "message": str(exc)}

    def get_voice_speed(self) -> float:
        try:
            from voice import config as vconfig
            return float(getattr(vconfig, "LIVE_VOICE_SPEED", 1.0))
        except Exception:
            return 1.0

    def set_voice_speed(self, speed: float) -> float:
        try:
            from voice import config as vconfig
            clamped = round(max(0.75, min(1.5, float(speed))), 2)
            vconfig.LIVE_VOICE_SPEED = clamped
            return clamped
        except Exception:
            return 1.0

    def get_system_telemetry(self) -> dict:
        try:
            from dispatcher import dispatch
            import config
            from voice import config as vconfig
            import psutil
            import socket
            import ctypes

            status = dispatch({"action": "system", "operation": "status"})
            
            disk_percent = 0.0
            disk_free_gb = 0.0
            disk_total_gb = 0.0
            try:
                sys_drive = os.getenv("SystemDrive", "C:") + "\\"
                disk = psutil.disk_usage(sys_drive)
                disk_percent = round(disk.percent, 1)
                disk_free_gb = round(disk.free / (1024**3), 1)
                disk_total_gb = round(disk.total / (1024**3), 1)
            except Exception as exc:
                logger.debug("Telemetry disk check failed: %s", exc)

            mem_used_gb = 0.0
            mem_total_gb = 0.0
            try:
                mem = psutil.virtual_memory()
                mem_used_gb = round(mem.used / (1024**3), 1)
                mem_total_gb = round(mem.total / (1024**3), 1)
            except Exception:
                pass

            ip_addr = "127.0.0.1"
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.settimeout(0.1)
                s.connect(("8.8.8.8", 80))
                ip_addr = s.getsockname()[0]
                s.close()
            except Exception:
                pass

            active_window = "JARVIS System Core"
            try:
                hwnd = ctypes.windll.user32.GetForegroundWindow()
                length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    ctypes.windll.user32.GetWindowTextW(hwnd, buff, length + 1)
                    if buff.value:
                        active_window = buff.value[:45]
            except Exception:
                pass

            volume_val = status.get("volume_percent")
            if volume_val is None:
                volume_val = status.get("volume", 50)

            return {
                "success": True,
                "cpu_percent": round(status.get("cpu_percent", 0), 1),
                "memory_percent": round(status.get("memory_percent", 0), 1),
                "memory_used_gb": mem_used_gb,
                "memory_total_gb": mem_total_gb,
                "disk_percent": disk_percent,
                "disk_free_gb": disk_free_gb,
                "disk_total_gb": disk_total_gb,
                "battery_percent": status.get("battery_percent"),
                "uptime_seconds": status.get("uptime_seconds", 0),
                "volume": volume_val,
                "system_muted": status.get("muted", False),
                "mic_muted": self._muted_event.is_set(),
                "process_count": len(psutil.pids()),
                "ip_address": ip_addr,
                "active_window": active_window,
                "agent_model": getattr(config, "JARVIS_GEMINI_MODEL", "gemini-3.5-flash-lite"),
                "tts_voice": getattr(vconfig, "EDGE_VOICE", "en-GB-RyanNeural"),
                "tts_pitch": getattr(vconfig, "EDGE_PITCH", "-35Hz"),
                "whisper_model": getattr(vconfig, "WHISPER_MODEL_SIZE", "base.en"),
            }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def execute_action(self, payload: dict) -> dict:
        try:
            from dispatcher import dispatch
            return dispatch(payload)
        except Exception as exc:
            return {"success": False, "message": str(exc)}

    def send_chat(self, text: str) -> dict:
        try:
            from voice.pipeline import send_to_jarvis, Speaker, classify_reply
            clean_text = text.strip()
            if not clean_text:
                return {"success": False, "message": "Empty message"}

            self._window.evaluate_js(f"addMessage('you', {json.dumps(clean_text)}, 'positive')")
            self._window.evaluate_js("setState('thinking')")
            
            reply = send_to_jarvis(clean_text)
            tone = classify_reply(reply or "")
            html_reply = (reply or "").replace("\n", "<br>")

            displayed = False
            def on_speech_start() -> None:
                nonlocal displayed
                if not displayed:
                    self._window.evaluate_js(f"addMessage('jarvis', {json.dumps(html_reply)}, {json.dumps(tone)})")
                    self._window.evaluate_js("setState('speaking')")
                    displayed = True

            try:
                Speaker().say(reply, on_start=on_speech_start)
            except Exception as exc:
                logger.debug("HUD Speaker error: %s", exc)

            if not displayed:
                self._window.evaluate_js(f"addMessage('jarvis', {json.dumps(html_reply)}, {json.dumps(tone)})")

            self._window.evaluate_js("setState('idle')")
            return {"success": True, "reply": reply}
        except Exception as exc:
            self._window.evaluate_js("setState('error')")
            return {"success": False, "message": str(exc)}

    def resolve_confirmation(self, confirmation_id: str, approved: bool) -> dict:
        if self._window_wrapper:
            return self._window_wrapper.resolve_confirmation(confirmation_id, approved)
        return {"success": False, "message": "Window wrapper not connected"}

    def get_vision_frame(self) -> dict:
        rt = getattr(self._window_wrapper, "vision_runtime", None) if self._window_wrapper else None
        if rt is None:
            return {"success": False, "frame": "", "options": {}}
        return {
            "success": True,
            "frame": rt.get_preview_data_url(),
            "options": rt.get_options(),
            "status": rt.latest_status,
        }

    def set_vision_options(self, opts: dict) -> dict:
        rt = getattr(self._window_wrapper, "vision_runtime", None) if self._window_wrapper else None
        if rt is None:
            from vision_cam.runtime import VisionRuntime
            rt = VisionRuntime(window=self._window_wrapper, force=bool(opts.get("camera_enabled")))
            if self._window_wrapper is not None:
                self._window_wrapper.vision_runtime = rt
            if opts.get("camera_enabled"):
                rt.start()
        return {"success": True, "options": rt.set_options(opts)}

    def scan_room(self) -> dict:
        rt = getattr(self._window_wrapper, "vision_runtime", None) if self._window_wrapper else None
        if rt is None:
            return {"success": False, "open_zones": [], "obstacles": [], "message": "Vision runtime not started"}
        return rt.scan_current_room()



class JarvisWindow:
    """Thin wrapper around the pywebview window + JS calls to drive it."""

    def __init__(self) -> None:
        if not (_WEB_OUT_DIR / "index.html").exists():
            raise RuntimeError(
                f"{_WEB_OUT_DIR} doesn't have a built app. Run:\n"
                "  cd voice/web && npm install && npm run build"
            )

        # Set by the mute button; voice/audio.py's WakeWordListener checks
        # this and just discards mic frames while it's set, without closing
        # the stream -- muting doesn't stop the app, just pauses listening.
        self.muted = threading.Event()

        port = _start_static_server(_WEB_OUT_DIR)
        self._window = webview.create_window(
            "JARVIS",
            url=f"http://127.0.0.1:{port}/",
            width=1240,
            height=820,
            resizable=True,
            min_size=(460, 580),
            frameless=True,
            easy_drag=False,
            on_top=True,
            shadow=True,
            background_color="#04060a",
        )
        global _active_window_instance
        _active_window_instance = self
        self._pending_confirmations: dict[str, dict] = {}
        self._confirmation_lock = threading.Lock()
        self.current_state: State = "booting"
        self._bridge_ready = threading.Event()
        self._closed = threading.Event()
        self._pending_messages: list[tuple[str, str, str]] = []
        self.vision_runtime: Any = None
        if hasattr(self._window, "events") and hasattr(self._window.events, "closed"):
            self._window.events.closed += self._closed.set

        api = _Api(self._window, self.muted, self)
        self._window.expose(
            api.close,
            api.minimize,
            api.maximize,
            api.toggle_fullscreen,
            api.restore_window,
            api.resize_window,
            api.toggle_mute,
            api.toggle_system_mute,
            api.set_volume,
            api.get_voice_speed,
            api.set_voice_speed,
            api.get_system_telemetry,
            api.execute_action,
            api.send_chat,
            api.resolve_confirmation,
            api.get_vision_frame,
            api.set_vision_options,
            api.scan_room,
        )

    def on_close(self, callback) -> None:
        """Registers callback() to run when the window starts closing --
        the only reliable shutdown signal for a background-thread voice
        loop, since Ctrl+C in the console never reaches a background thread."""
        self._window.events.closing += lambda: callback()

    def start(self, target, args: tuple = ()) -> None:
        """Blocks the calling (main) thread running the native GUI loop;
        `target` runs on a background thread once the window is ready."""
        def _boot_and_run(*inner_args) -> None:
            threading.Thread(target=self._wait_and_sync_bridge, daemon=True).start()
            target(*inner_args)

        webview.start(_boot_and_run, args, gui="edgechromium")

    def close(self) -> None:
        global _active_window_instance
        _active_window_instance = None
        try:
            self._window.destroy()
        except Exception:
            pass

    def show_confirmation(
        self,
        req_id: str,
        command: str,
        shell: str,
        risk_level: str,
        reason: str,
        timeout_seconds: int = 20,
    ) -> None:
        try:
            cmd_clean = command.replace("\n", " ")
            reason_clean = reason.replace("\n", " ")
            self._window.evaluate_js(
                f"showConfirmation({json.dumps(req_id)}, {json.dumps(cmd_clean)}, {json.dumps(shell)}, {json.dumps(risk_level)}, {json.dumps(reason_clean)}, {int(timeout_seconds)})"
            )
        except Exception as exc:
            logger.debug("show_confirmation JS call failed: %s", exc)

    def hide_confirmation(self) -> None:
        try:
            self._window.evaluate_js("hideConfirmation()")
        except Exception:
            pass

    def resolve_confirmation(self, confirmation_id: str, approved: bool) -> dict:
        with self._confirmation_lock:
            info = self._pending_confirmations.get(confirmation_id)
            if info:
                info["approved"] = approved
                info["event"].set()
                return {"success": True, "approved": approved}
        return {"success": False, "message": "No matching confirmation pending"}

    def resolve_active_confirmation(self, approved: bool) -> bool:
        """Resolves whatever confirmation is currently pending (e.g. triggered via voice recognition)."""
        resolved = False
        with self._confirmation_lock:
            for _req_id, info in list(self._pending_confirmations.items()):
                info["approved"] = approved
                info["event"].set()
                resolved = True
                break
        if resolved:
            self.hide_confirmation()
        return resolved

    def has_pending_confirmation(self) -> bool:
        with self._confirmation_lock:
            return bool(self._pending_confirmations)

    def wait_for_confirmation(
        self,
        command: str,
        shell: str = "cmd",
        risk_level: str = "HIGH",
        reason: str = "",
        timeout_seconds: int = 20,
    ) -> bool:
        """Shows the confirmation dialog in the HUD and blocks until approved, denied, or timed out."""
        import uuid
        req_id = f"conf_{uuid.uuid4().hex[:8]}"
        done_event = threading.Event()
        info = {
            "id": req_id,
            "command": command,
            "shell": shell,
            "risk_level": risk_level,
            "reason": reason,
            "approved": False,
            "event": done_event,
        }

        with self._confirmation_lock:
            self._pending_confirmations[req_id] = info

        self.show_confirmation(req_id, command, shell, risk_level, reason, timeout_seconds)

        try:
            done_event.wait(timeout=float(timeout_seconds) + 0.5)
            self.hide_confirmation()
            return info["approved"]
        finally:
            with self._confirmation_lock:
                self._pending_confirmations.pop(req_id, None)


    def _wait_and_sync_bridge(self) -> None:
        """Waits for React's useBridge() to mount, ensures window visibility, and replays queued state."""
        import time
        time.sleep(1.0)
        for _ in range(150):
            try:
                if self._window.evaluate_js("typeof window.setState === 'function'"):
                    break
            except Exception:
                pass
            time.sleep(0.1)

        try:
            self._window.restore()
            self._window.show()
            self._window.focus()
            import ctypes
            hwnd = ctypes.windll.user32.FindWindowW(None, "JARVIS")
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 5)  # SW_SHOW
                ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0040 | 0x0001 | 0x0002)  # HWND_TOPMOST | SWP_SHOWWINDOW | NOMOVE | NOSIZE
                ctypes.windll.user32.BringWindowToTop(hwnd)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception as exc:
            logger.debug("Window show/focus failed: %s", exc)

        self._bridge_ready.set()
        self.set_state(self.current_state)
        pending = list(self._pending_messages)
        self._pending_messages.clear()
        for who, text, tone in pending:
            self.add_message(who, text, tone)  # type: ignore[arg-type]

    def set_state(self, state: State) -> None:
        self.current_state = state
        if self._closed.is_set():
            return
        try:
            self._window.evaluate_js(f"if (window.setState) window.setState({json.dumps(state)})")
        except Exception:
            pass

    def set_level(self, level: float) -> None:
        if self._closed.is_set():
            return
        try:
            self._window.evaluate_js(f"if (window.setLevel) window.setLevel({level})")
        except Exception:
            pass

    def set_vision_status(
        self,
        gesture: str = "NONE",
        movement: str = "STILL",
        gaze: str = "CENTER",
        expression: str = "NEUTRAL",
        camera_active: bool = True,
    ) -> None:
        if self._closed.is_set():
            return
        try:
            payload = json.dumps(
                {
                    "camera_active": camera_active,
                    "gesture": gesture,
                    "movement": movement,
                    "gaze": gaze,
                    "expression": expression,
                }
            )
            self._window.evaluate_js(f"if (window.setVisionStatus) window.setVisionStatus({payload})")
        except Exception:
            pass

    def add_message(
        self,
        who: Literal["you", "jarvis"],
        text: str,
        tone: Literal["positive", "negative"] = "positive",
    ) -> None:
        if self._closed.is_set():
            return
        if not self._bridge_ready.is_set():
            self._pending_messages.append((who, text, tone))
            return
        try:
            html_text = text.replace("\n", "<br>")
            self._window.evaluate_js(
                f"if (window.addMessage) window.addMessage({json.dumps(who)}, {json.dumps(html_text)}, {json.dumps(tone)})"
            )
        except Exception as exc:
            logger.debug("add_message JS call failed: %s", exc)

    def clear_log(self) -> None:
        if self._closed.is_set():
            return
        try:
            self._window.evaluate_js("clearLog()")
        except Exception:
            pass
