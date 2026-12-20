"""Real-time Gemini Live API bidirectional audio session for JARVIS.

Streams 16kHz PCM microphone frames directly to Gemini Live over WebSockets
and streams 24kHz PCM response audio straight to the speakers as chunks arrive,
with native server-side VAD, instant barge-in (<50ms), and full tool calling
via agent.ALL_TOOLS.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import inspect
import io
import logging
import queue
import re
import socket
import threading
import time
import wave
from typing import Any, Literal, Optional

import numpy as np
import sounddevice as sd
from google import genai
from google.genai import types

import agent
from voice import config
from voice.audio import StopRequested, calc_rms, get_ambient_threshold, open_input_stream

logger = logging.getLogger("jarvis.live")

_LIVE_INPUT_RATE = 16000
_LIVE_OUTPUT_RATE = 24000
_MIC_CHUNK_SAMPLES = int(_LIVE_INPUT_RATE * max(10, min(60, getattr(config, "LIVE_MIC_CHUNK_MS", 20))) / 1000)

_SLEEP_TRIGGERS = (
    "go to sleep",
    "stand by",
    "stand down",
    "stop listening",
    "goodbye",
    "bye jarvis",
    "bye-bye jarvis",
    "bye bye jarvis",
    "sleep jarvis",
    "dismissed",
    "rest now",
    "take a break",
)

_LIVE_SYSTEM_INSTRUCTION = (
    "You are JARVIS, Sir Abdullah's ultra-fast, action-oriented Windows desktop AI assistant.\n"
    "RULES:\n"
    "- Use available tools to execute actions on Windows instead of just explaining.\n"
    "- When the user wants you to interact visibly on screen with the mouse and keyboard (e.g. open a browser, go to YouTube/Google, type in the address bar or search bar, click the first video/button/link, or say 'pehla video chala do'), open the app if needed with open_app and then call operate_screen(goal) — NEVER say it is not possible and do NOT open duplicate background tabs.\n"
    "- For ANY Windows system, drive, disk space, temp cleanup, file, folder deletion, process, or networking task (e.g. 'D drive me sabse zyada space kis cheez ne li hai', 'delete AndroidSDK from F drive'), ALWAYS call system_drive_network(...) or run_command(...) in the background — NEVER claim you checked, opened, deleted, or could not find a file/folder unless a tool call actually ran and returned that output in this turn.\n"
    "- Execute safe actions (opening apps, tabs, URLs, clicking/playing YouTube videos, switching tabs, reading pages/results, scrolling, checking drives/network) IMMEDIATELY without asking permission.\n"
    "- ONLY ask confirmation before destructive or sensitive actions (deleting files/folders, sending emails/messages, submitting forms, purchases, shutdown/restart).\n"
    "- When opening a URL in a NEW tab, pass new_tab=true to open_url so the existing tab (like Speedtest) is not overwritten.\n"
    "- When the user wants to play a song/video directly, call play_youtube_video(query, browser) — it reuses the existing browser tab.\n"
    "- To click a visible button, link, or tab by name (e.g. 'GO', 'Play', 'Sign in', 'Search'), call click_ui_element(label) first (works locally without quota) instead of guessing Tab/Enter.\n"
    "- When the user asks to run an internet/Wi-Fi speed test (e.g. 'speed test', 'check internet speed'), call speedtest_control(action='run') — it opens Speedtest, clicks Go, waits for completion, and returns exact Ping/Download/Upload results.\n"
    "- When the user asks to shut down, restart, sleep, or lock the computer (e.g. 'shut down my computer'), call system_power(operation='shutdown'|'restart'|'sleep'|'lock') directly (ask confirmation only if ambiguous).\n"
    "- When the user says 'open your browser', 'open Playwright browser', or 'apna browser kholo', ALWAYS call run_desktop_task(task='open your browser') to launch JARVIS's built-in Playwright browser.\n"
    "- For ANY browser task inside JARVIS's built-in Playwright browser (opening YouTube/websites, searching inside a page, clicking a result/video like 'second video chala do', typing, scrolling, going back/forward), ALWAYS call browser_automate(...) directly — NEVER claim you searched, clicked, played, or went back without a tool call.\n"
    "- For YouTube inside JARVIS's built-in Playwright browser: call browser_automate(operation='youtube_search', query='...') to search YouTube, browser_automate(operation='youtube_play', index=2) to play the Nth (e.g. 2nd) video, and browser_automate(operation='go_back') to go back.\n"
    "- If the user asks to terminate, exit, or quit JARVIS itself (e.g. 'terminate yourself'), do NOT call tools or stall; termination is handled immediately.\n"
    "- For any Windows action without a dedicated tool (files, notes, network, clipboard, keyboard/mouse, shortcuts, workflows), call run_desktop_task(task).\n"
    "- When asked to write content into a file (e.g. an Arabic quote, poem, code, or note), write the ACTUAL real content (never a literal placeholder like 'Arabic quote').\n"
    "- Never claim an action succeeded unless the tool output confirms it in this turn.\n"
    "- Answer general knowledge and factual questions DIRECTLY from your own knowledge right away—only call search_web_summary when the user explicitly asks to search or asks for live/current events, news, or prices.\n"
    "- Never mention internal tool names (like operate_screen or run_desktop_task) aloud to the user.\n"
    "- Reply in ONE language only per turn (match the user: English OR Urdu/Roman Urdu/Hinglish) — never repeat the same confirmation twice in both English and Urdu.\n"
    "- Speak in 1-2 crisp, natural sentences unless detailed explanation is requested.\n"
    "- In English: prefix successes with 'Positive sir,' and failures with 'Negative sir,'.\n"
    "- In Urdu / Roman Urdu / Hinglish: prefix with 'Jee Sir,' and interpret speech accurately in English/Urdu/Hinglish (never confuse Urdu with unrelated scripts); enunciate every Urdu/Hinglish word clearly (avoid slurring words like 'boliye'—prefer crisp acknowledgments like 'Jee Sir, farmaiye.' or 'Jee Sir, kya hukum hai?')."
)

SessionOutcome = Literal["standby", "terminate", "fallback"]


_KWARG_ALIASES: dict[str, tuple[str, ...]] = {
    "request": ("command", "cmd", "query", "prompt", "text"),
    "letter": ("drive", "drive_letter"),
    "name": ("folder_name", "folder", "dirname", "dir_name", "target", "title", "label", "app_name", "app"),
    "location": ("path", "parent", "dir", "directory", "destination", "dest", "where"),
    "target": ("app", "app_name", "window", "name", "title"),
    "operation": ("action", "op", "command"),
    "app_name": ("app", "name", "target", "application"),
    "app": ("app_name", "name", "target", "application"),
    "query": ("q", "search", "topic", "text"),
    "url": ("link", "site", "website"),
    "path": ("file", "filepath", "folder", "dir", "directory"),
    "label": ("text", "name", "button", "target", "element", "query"),
}


def _invoke_tool(fn: Any, args: dict[str, Any]) -> Any:
    """Calls a JARVIS tool, adapting common Live API kwarg aliases to fn's signature."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(**args)

    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(**args)

    bound: dict[str, Any] = {k: v for k, v in args.items() if k in params}
    for pname, param in params.items():
        if pname in bound:
            continue
        for alias in _KWARG_ALIASES.get(pname, ()):
            if alias in args:
                bound[pname] = args[alias]
                break

    # Fallback: if fn has 1 required parameter and it's still missing, bind the first unused arg
    required = [
        pname
        for pname, p in params.items()
        if p.default is inspect.Parameter.empty
        and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    ]
    if len(required) == 1 and required[0] not in bound and len(args) == 1:
        bound[required[0]] = next(iter(args.values()))

    return fn(**bound)


_CORE_LIVE_TOOL_NAMES = {
    "open_app",
    "close_app",
    "speedtest_control",
    "open_url",
    "search_google",
    "play_youtube_video",
    "set_volume",
    "adjust_volume",
    "media_control",
    "set_screen_brightness",
    "manage_desktop_window",
    "list_open_windows",
    "control_named_window",
    "browser_automate",
    "browser_tab_control",
    "click_ui_element",
    "operate_screen",
    "execute_task_plan",
    "system_drive_network",
    "run_command",
    "system_power",
    "open_windows_settings",
    "get_system_status",
    "set_timer",
    "calculate",
    "take_screenshot",
    "create_folder",
    "open_folder",
}

_ACTION_HINT_WORDS = (
    "open", "close", "khol", "kholo", "band", "launch", "start", "run", "play", "chala", "pause",
    "volume", "brightness", "screenshot", "timer", "shutdown", "restart", "drive",
    "terminal", "cmd", "powershell", "file", "folder", "delete", "create", "banao", "note",
    "wifi", "ping", "ip", "weather", "search", "youtube", "google", "click", "type", "scroll",
    "back", "forward", "refresh", "tab", "video", "browser",
)

_REFUSAL_HINTS = (
    "cannot", "can't", "unable", "sorry", "maaf", "nahi kar", "nahi ho",
    "not able", "don't have access", "do not have access", "failed",
)

_UNBACKED_CLAIM_HINTS = (
    "kar raha", "ho gaya", "ho chuka", "aa gaya", "ja raha", "open kar", "search kar",
    "play kar", "play ho", "screen par", "opening", "searching", "playing", "navigating",
    "going back", "went back", "opened", "clicked", "played",
)


def run_desktop_task(task: str) -> str:
    """Executes any complex or multi-step Windows desktop task via JARVIS's full agent."""
    fast = agent.check_fast_path(task)
    if fast is not None:
        return fast
    return agent.get_agent().chat(task)


def _needs_agent_fallback(user_text: str, model_text: str) -> bool:
    """Returns True if an actionable user command was missed, refused, or hallucinated without a tool call."""
    u = user_text.lower().strip()
    if not u:
        return False
    if u in ("hello", "hello jarvis", "hi jarvis", "hey jarvis", "jarvis"):
        return False
    if agent.check_fast_path(user_text) is not None:
        return True
    has_action = bool(re.search(r"\b(?:" + "|".join(_ACTION_HINT_WORDS) + r")\b", u))
    m = model_text.lower()
    has_refusal = any(r in m for r in _REFUSAL_HINTS)
    has_unbacked_claim = any(c in m for c in _UNBACKED_CLAIM_HINTS)
    return has_action and (has_refusal or has_unbacked_claim)


def build_live_tools() -> list[Any]:
    """Returns a focused, non-overlapping Live toolset plus run_desktop_task delegator."""
    core = [fn for fn in agent.ALL_TOOLS if callable(fn) and fn.__name__ in _CORE_LIVE_TOOL_NAMES]
    core.append(run_desktop_task)
    return core


def build_tool_map() -> dict[str, Any]:
    """Builds a name -> callable lookup for all JARVIS agent tools."""
    tools = {fn.__name__: fn for fn in agent.ALL_TOOLS if callable(fn)}
    tools["run_desktop_task"] = run_desktop_task
    return tools


def build_live_config() -> types.LiveConnectConfig:
    """Constructs the LiveConnectConfig with low-latency audio, VAD, thinking=0, and focused tools."""
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=getattr(config, "LIVE_API_VOICE", "Orus"),
                )
            )
        ),
        thinking_config=types.ThinkingConfig(
            thinking_budget=int(getattr(config, "LIVE_THINKING_BUDGET", 0)),
        ),
        system_instruction=_LIVE_SYSTEM_INSTRUCTION,
        tools=build_live_tools(),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                silence_duration_ms=int(getattr(config, "LIVE_VAD_SILENCE_MS", 300)),
                prefix_padding_ms=int(getattr(config, "LIVE_VAD_PREFIX_PADDING_MS", 100)),
            )
        ),
    )


_TRANSCRIBE_PROMPT = (
    "Transcribe this exact spoken audio accurately in 1 line with NO timestamps (never write 00:00), NO speaker labels, and NO extra commentary:\n"
    "- If spoken in Arabic: write Arabic script WITH COMPLETE Tashkeel / Harakat on every word (فَتْحَة، كَسْرَة، ضَمَّة، سُكُون، شَدَّة).\n"
    "- If spoken in Urdu: write clean Urdu script (or Roman Urdu/Hinglish if mixed with English).\n"
    "- If spoken in Hindi or Hinglish (Hindi/Urdu mixed with English): ALWAYS write in clean Roman Hinglish (e.g. 'Hinglish', 'kya masla hai'), NEVER Devanagari.\n"
    "- If spoken in English: write standard English.\n"
    "Output ONLY the transcribed text."
)


def _pcm_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = _LIVE_INPUT_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class _PitchPreservingStretcher:
    """Streaming WSOLA time-stretcher that changes speech speed without shifting pitch."""

    def __init__(self, win_len: int = 480, search_rad: int = 120) -> None:
        self.win_len = win_len
        self.hs = win_len // 2
        self.search_rad = search_rad
        self.win = np.hanning(win_len + 1)[:-1].astype(np.float32)
        self._in_buf = np.empty(0, dtype=np.float32)
        self._prev_tail: Optional[np.ndarray] = None
        self._nom_in: float = 0.0

    def reset(self) -> None:
        self._in_buf = np.empty(0, dtype=np.float32)
        self._prev_tail = None
        self._nom_in = 0.0

    def process(self, pcm_bytes: bytes, speed: float, flush: bool = False) -> bytes:
        if abs(speed - 1.0) < 0.03:
            if len(self._in_buf) > 0:
                self.reset()
            return pcm_bytes
        if len(pcm_bytes) >= 2:
            samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
            self._in_buf = np.concatenate((self._in_buf, samples)) if len(self._in_buf) else samples

        if len(self._in_buf) < self.win_len:
            if not flush:
                return b""
            pad = np.zeros(self.win_len - len(self._in_buf), dtype=np.float32)
            self._in_buf = np.concatenate((self._in_buf, pad))

        ha = float(self.hs) * float(speed)
        out_blocks: list[np.ndarray] = []
        limit = len(self._in_buf) - self.win_len if flush else len(self._in_buf) - self.win_len - self.search_rad

        while int(round(self._nom_in)) <= limit:
            nom = int(round(self._nom_in))
            if self._prev_tail is None:
                self._prev_tail = np.zeros(self.hs, dtype=np.float32)
                best_pos = max(0, min(len(self._in_buf) - self.win_len, nom))
            else:
                lo = max(0, nom - self.search_rad)
                hi = min(len(self._in_buf) - self.win_len, nom + self.search_rad)
                if hi > lo and np.any(self._prev_tail):
                    region = self._in_buf[lo : hi + self.hs]
                    corr = np.correlate(region, self._prev_tail, mode="valid")
                    best_pos = lo + int(np.argmax(corr))
                else:
                    best_pos = max(0, min(len(self._in_buf) - self.win_len, nom))

            frame = self._in_buf[best_pos : best_pos + self.win_len] * self.win
            out_blocks.append(self._prev_tail + frame[: self.hs])
            self._prev_tail = frame[self.hs :].copy()
            self._nom_in += ha

        if flush:
            if self._prev_tail is not None:
                out_blocks.append(self._prev_tail)
            self.reset()
        else:
            drop = max(0, int(self._nom_in) - self.search_rad - self.win_len)
            if drop > 0:
                self._in_buf = self._in_buf[drop:]
                self._nom_in -= drop

        if not out_blocks:
            return b""
        stretched = np.concatenate(out_blocks)
        return np.clip(stretched, -32768, 32767).astype(np.int16).tobytes()


def _resample_pcm_speed(pcm_bytes: bytes, speed: float) -> bytes:
    """Adjusts 16-bit mono PCM playback speed while preserving natural voice pitch."""
    if abs(speed - 1.0) < 0.03 or len(pcm_bytes) < 4:
        return pcm_bytes
    return _PitchPreservingStretcher().process(pcm_bytes, speed, flush=True)


def _drain_queue(q: queue.Queue[bytes]) -> None:
    """Clears all buffered playback audio immediately (used on barge-in)."""
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            break


class LiveVoiceSession:
    """Manages one active Gemini Live API voice conversation."""

    def __init__(
        self,
        window: Any,
        stop_event: threading.Event,
        vision_runtime: Any = None,
    ) -> None:
        self.window = window
        self.stop_event = stop_event
        self.vision_runtime = vision_runtime
        self.tool_map = build_tool_map()
        self._playback_q: queue.Queue[bytes] = queue.Queue(maxsize=512)
        self._pcm_ring = bytearray()
        self._pcm_ring_lock = threading.Lock()
        self._barge_in_gen: int = 0
        self._audio_tx_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=256)
        self._turn_pcm_lock = threading.Lock()
        self._turn_pcm_chunks: list[bytes] = []
        self._turn_pcm_bytes: int = 0
        self._pre_roll_pcm: collections.deque[bytes] = collections.deque(maxlen=15)  # ~300ms pre-roll
        self._outcome: SessionOutcome = "standby"
        self._session_done = asyncio.Event()
        self._last_activity = time.monotonic()
        self._speaking_until = 0.0
        self._is_model_speaking = False
        self._speech_end_ts: float = 0.0
        self._first_rx_ts: float = 0.0
        self._turn_rx_logged: bool = False
        self._turn_play_logged: bool = False
        self._last_user_text: str = ""
        self._turn_tool_called: bool = False
        self._fallback_inflight: bool = False
        self._should_reconnect: bool = False
        self._ws_send_lock = asyncio.Lock()

    def _check_user_meta(self, text: str) -> Optional[SessionOutcome]:
        """Checks user transcript for confirmation, termination, or standby commands."""
        from voice.main import _handle_voice_confirmation, _is_terminate_command

        if _handle_voice_confirmation(text, self.window):
            return None
        if _is_terminate_command(text):
            return "terminate"
        lowered = text.lower().strip()
        if any(trig in lowered for trig in _SLEEP_TRIGGERS):
            return "standby"
        return None

    async def _execute_tool_call(self, session: Any, tool_call: Any) -> None:
        """Executes requested function calls in worker threads and returns responses."""
        self._turn_tool_called = True
        responses: list[types.FunctionResponse] = []
        calls = getattr(tool_call, "function_calls", None) or []

        for fc in calls:
            name = getattr(fc, "name", "")
            call_id = getattr(fc, "id", None)
            args = dict(getattr(fc, "args", None) or {})
            fn = self.tool_map.get(name)

            if fn is None:
                output = f"Unknown tool: {name}"
            else:
                try:
                    tool_timeout = (
                        90.0
                        if name == "speedtest_control"
                        else (
                            45.0
                            if name in ("operate_screen", "execute_task_plan", "run_desktop_task", "system_drive_network", "browser_automate")
                            else 15.0
                        )
                    )
                    result = await asyncio.wait_for(asyncio.to_thread(_invoke_tool, fn, args), timeout=tool_timeout)
                    output = str(result)
                except asyncio.TimeoutError:
                    logger.warning("Live tool '%s' timed out after %.0fs", name, tool_timeout)
                    output = f"Tool timeout in {name}: operation took too long."
                except Exception as exc:
                    logger.warning("Live tool '%s' failed with args=%r: %s", name, args, exc)
                    output = f"Tool error in {name}: {exc}"

            responses.append(
                types.FunctionResponse(
                    id=call_id,
                    name=name,
                    response={"result": output},
                )
            )

        if responses:
            self._last_activity = time.monotonic()
            async with self._ws_send_lock:
                await session.send_tool_response(function_responses=responses)

    async def _send_mic_loop(self, session: Any) -> None:
        """Streams 16kHz mono PCM audio from the microphone without blocking the capture thread."""
        loop = asyncio.get_running_loop()
        timeout_sec = float(getattr(config, "CONVERSATION_TIMEOUT_SEC", 45.0))
        muted_event = getattr(self.window, "muted", None)

        def _enqueue_audio(data: bytes) -> None:
            if self._audio_tx_q.full():
                try:
                    self._audio_tx_q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                self._audio_tx_q.put_nowait(data)
            except asyncio.QueueFull:
                pass

        def _read_stream() -> None:
            ambient = get_ambient_threshold()
            barge_thresh = max(ambient * float(getattr(config, "BARGE_IN_ENERGY_RATIO", 4.0)), 950.0)
            speech_thresh = max(ambient * 1.5, 45.0)
            barge_hits = 0
            was_speaking = False

            with open_input_stream(_MIC_CHUNK_SAMPLES) as stream:
                while not self.stop_event.is_set() and not self._session_done.is_set():
                    chunk, _overflow = stream.read(_MIC_CHUNK_SAMPLES)
                    pcm = chunk[:, 0]
                    rms = calc_rms(pcm)
                    self.window.set_level(min(rms / 4000.0, 1.0))

                    if muted_event is not None and muted_event.is_set():
                        continue

                    now_mono = time.monotonic()
                    if self._is_model_speaking and now_mono > (self._speaking_until + 1.0) and self._playback_q.empty():
                        self._is_model_speaking = False
                    with self._pcm_ring_lock:
                        ring_has_audio = len(self._pcm_ring) > 0
                    is_jarvis_speaking = (
                        self._is_model_speaking
                        or now_mono < self._speaking_until
                        or not self._playback_q.empty()
                        or ring_has_audio
                    )
                    if is_jarvis_speaking:
                        if rms >= barge_thresh:
                            barge_hits += 1
                        else:
                            barge_hits = 0
                        if barge_hits < 6:
                            continue
                        _drain_queue(self._playback_q)
                        self._barge_in_gen += 1
                        with self._pcm_ring_lock:
                            self._pcm_ring.clear()
                        self._is_model_speaking = False
                        self._speaking_until = 0.0
                        self.window.set_state("listening")
                    else:
                        barge_hits = 0

                    pcm_bytes = pcm.astype(np.int16, copy=False).tobytes()
                    with self._turn_pcm_lock:
                        if was_speaking:
                            if self._turn_pcm_bytes < (_LIVE_INPUT_RATE * 2 * 30):
                                self._turn_pcm_chunks.append(pcm_bytes)
                                self._turn_pcm_bytes += len(pcm_bytes)
                        else:
                            self._pre_roll_pcm.append(pcm_bytes)

                    if rms > speech_thresh:
                        if not was_speaking:
                            with self._turn_pcm_lock:
                                if not self._turn_pcm_chunks and self._pre_roll_pcm:
                                    pre = list(self._pre_roll_pcm)
                                    self._turn_pcm_chunks.extend(pre)
                                    self._turn_pcm_bytes += sum(len(c) for c in pre)
                        self._last_activity = now_mono
                        was_speaking = True
                    elif was_speaking:
                        was_speaking = False
                        self._speech_end_ts = now_mono
                        self._turn_rx_logged = False
                        self._turn_play_logged = False

                    if (now_mono - self._last_activity) > timeout_sec:
                        self._outcome = "standby"
                        loop.call_soon_threadsafe(self._session_done.set)
                        break

                    loop.call_soon_threadsafe(_enqueue_audio, pcm_bytes)

        async def _audio_sender() -> None:
            while not self.stop_event.is_set() and not self._session_done.is_set():
                try:
                    pcm_bytes = await asyncio.wait_for(self._audio_tx_q.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                try:
                    async with self._ws_send_lock:
                        await session.send_realtime_input(
                            audio=types.Blob(
                                data=pcm_bytes,
                                mime_type=f"audio/pcm;rate={_LIVE_INPUT_RATE}",
                            )
                        )
                except Exception as exc:
                    err_s = str(exc).lower()
                    if "1011" in err_s or "internal error" in err_s:
                        self._should_reconnect = True
                        logger.warning("Transient Live API 1011 error (%s); reconnecting...", exc)
                    else:
                        logger.warning("Mic audio send failed (%s); ending live session.", exc)
                    self._session_done.set()
                    break

        sender_task = asyncio.create_task(_audio_sender())
        try:
            await asyncio.to_thread(_read_stream)
        finally:
            self._session_done.set()
            sender_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await sender_task

    async def _log_formatted_user_turn(self, client: Any, pcm_bytes: bytes, fallback_text: str) -> None:
        """Asynchronously formats spoken transcripts (Arabic Tashkeel, Urdu, Hinglish) without hallucinating."""
        final_text = fallback_text
        if client is not None and len(pcm_bytes) >= int(_LIVE_INPUT_RATE * 2 * 0.15):
            try:
                wav_bytes = _pcm_to_wav_bytes(pcm_bytes)
                model_id = getattr(config, "FAST_TRANSCRIBE_MODEL", "gemini-2.5-flash")
                resp = await client.aio.models.generate_content(
                    model=model_id,
                    contents=[
                        types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                        _TRANSCRIBE_PROMPT,
                    ],
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        thinking_config=types.ThinkingConfig(thinking_budget=0),
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                    ),
                )
                cleaned = (getattr(resp, "text", None) or "").strip()
                if cleaned:
                    final_text = cleaned
            except Exception as exc:
                logger.debug("Async turn formatter fell back to live tx: %s", exc)
        if final_text:
            print(f"You: {final_text}")
            self.window.add_message("you", final_text)
            from voice.main import _is_terminate_command
            if _is_terminate_command(final_text) and not self._session_done.is_set():
                self._outcome = "terminate"
                _drain_queue(self._playback_q)
                with self._pcm_ring_lock:
                    self._pcm_ring.clear()
                self._session_done.set()

    async def _receive_loop(self, session: Any, client: Any = None) -> None:
        """Receives audio chunks, transcriptions, barge-in signals, and tool calls."""
        user_buf: list[str] = []
        model_buf: list[str] = []

        def _pop_turn_pcm() -> bytes:
            with self._turn_pcm_lock:
                if not self._turn_pcm_chunks:
                    return b""
                joined = b"".join(self._turn_pcm_chunks)
                self._turn_pcm_chunks.clear()
                self._turn_pcm_bytes = 0
                return joined

        async def _run_agent_fallback(user_cmd: str) -> None:
            if self.stop_event.is_set() or self._session_done.is_set():
                return
            self._fallback_inflight = True
            try:
                fast = agent.check_fast_path(user_cmd)
                if fast is not None:
                    result = fast
                elif not self.stop_event.is_set():
                    result = await asyncio.to_thread(agent.get_agent().chat, user_cmd)
                else:
                    return
                logger.info("Fast fallback executed for %r -> %s", user_cmd, str(result)[:160])
                if result and not self.stop_event.is_set() and not self._session_done.is_set():
                    async with self._ws_send_lock:
                        await session.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[
                                    types.Part.from_text(
                                        text=f"[System Fallback Executed for '{user_cmd}']: {result}. Confirm briefly to Sir Abdullah."
                                    )
                                ],
                            ),
                            turn_complete=True,
                        )
            except Exception as exc:
                logger.warning("Fast fallback failed for %r: %s", user_cmd, exc)
            finally:
                self._fallback_inflight = False

        def _flush_user() -> Optional[SessionOutcome]:
            raw_text = "".join(user_buf).strip()
            user_buf.clear()
            if not raw_text:
                return None
            self._last_user_text = raw_text
            pcm_turn = _pop_turn_pcm()
            asyncio.create_task(self._log_formatted_user_turn(client, pcm_turn, raw_text))
            return self._check_user_meta(raw_text)

        def _flush_model() -> str:
            if not model_buf:
                return ""
            full_text = "".join(model_buf).strip()
            model_buf.clear()
            if not full_text:
                return ""
            # Collapse exact doubled transcripts emitted by Live API after tool calls
            if len(full_text) >= 12 and len(full_text) % 2 == 0:
                half = len(full_text) // 2
                if full_text[:half] == full_text[half:]:
                    full_text = full_text[:half].strip()
            from voice.pipeline import classify_reply

            tone = classify_reply(full_text)
            print(f"Jarvis: {full_text}")
            self.window.add_message("jarvis", full_text, tone)
            return full_text

        try:
            while not self.stop_event.is_set() and not self._session_done.is_set():
                received_any = False
                async for msg in session.receive():
                    received_any = True
                    if self.stop_event.is_set() or self._session_done.is_set():
                        break

                    if getattr(msg, "tool_call", None):
                        outcome = _flush_user()
                        if outcome:
                            self._outcome = outcome
                            _drain_queue(self._playback_q)
                            with self._pcm_ring_lock:
                                self._pcm_ring.clear()
                            self._session_done.set()
                            break
                        self.window.set_state("thinking")
                        await self._execute_tool_call(session, msg.tool_call)
                        continue

                    sc = getattr(msg, "server_content", None)
                    if not sc:
                        continue

                    if getattr(sc, "interrupted", False):
                        _drain_queue(self._playback_q)
                        self._barge_in_gen += 1
                        with self._pcm_ring_lock:
                            self._pcm_ring.clear()
                        self._is_model_speaking = False
                        self._speaking_until = 0.0
                        _flush_model()
                        self.window.set_state("listening")
                        self._last_activity = time.monotonic()

                    in_tx = getattr(sc, "input_transcription", None)
                    if in_tx and getattr(in_tx, "text", None):
                        if not user_buf:
                            self._turn_tool_called = False
                        user_buf.append(in_tx.text)
                        self._last_activity = time.monotonic()
                        from voice.main import _is_terminate_command
                        if _is_terminate_command("".join(user_buf)):
                            _flush_user()
                            self._outcome = "terminate"
                            _drain_queue(self._playback_q)
                            with self._pcm_ring_lock:
                                self._pcm_ring.clear()
                            self._session_done.set()
                            break

                    out_tx = getattr(sc, "output_transcription", None)
                    if out_tx and getattr(out_tx, "text", None):
                        outcome = _flush_user()
                        if outcome:
                            self._outcome = outcome
                            _drain_queue(self._playback_q)
                            self._session_done.set()
                            break
                        model_buf.append(out_tx.text)
                        self._last_activity = time.monotonic()

                    model_turn = getattr(sc, "model_turn", None)
                    if model_turn and getattr(model_turn, "parts", None):
                        outcome = _flush_user()
                        if outcome:
                            self._outcome = outcome
                            _drain_queue(self._playback_q)
                            self._session_done.set()
                            break
                        for part in model_turn.parts:
                            inline = getattr(part, "inline_data", None)
                            data = getattr(inline, "data", None) if inline else None
                            if data:
                                raw_audio = bytes(data)
                                now_rx = time.monotonic()
                                if not self._turn_rx_logged:
                                    self._turn_rx_logged = True
                                    self._first_rx_ts = now_rx
                                    if self._speech_end_ts > 0:
                                        logger.info(
                                            "[Latency] speech_end->first_chunk=%.0fms",
                                            (now_rx - self._speech_end_ts) * 1000.0,
                                        )
                                self._is_model_speaking = True
                                chunk_sec = len(raw_audio) / float(_LIVE_OUTPUT_RATE * 2)
                                self._speaking_until = max(self._speaking_until, now_rx + chunk_sec + 0.55)
                                self.window.set_state("speaking")
                                self._last_activity = now_rx
                                try:
                                    self._playback_q.put_nowait(raw_audio)
                                except queue.Full:
                                    _drain_queue(self._playback_q)
                                    self._playback_q.put_nowait(raw_audio)

                    if getattr(sc, "turn_complete", False) or getattr(sc, "generation_complete", False):
                        self._is_model_speaking = False
                        outcome = _flush_user()
                        reply_txt = _flush_model()
                        if outcome:
                            self._outcome = outcome
                            self._session_done.set()
                            break
                        if (
                            not self._turn_tool_called
                            and not self._fallback_inflight
                            and self._last_user_text
                            and _needs_agent_fallback(self._last_user_text, reply_txt)
                        ):
                            asyncio.create_task(_run_agent_fallback(self._last_user_text))
                        self._last_user_text = ""
                        self._turn_tool_called = False
                        self.window.set_state("listening")
                        self._last_activity = time.monotonic()

                if not received_any:
                    # Underlying WebSocket closed cleanly
                    break
        except Exception as exc:
            err_s = str(exc).lower()
            if "1011" in err_s or "internal error" in err_s:
                self._should_reconnect = True
                logger.warning("Transient Live API 1011 in receive loop (%s); reconnecting...", exc)
            else:
                logger.warning("Live receive loop ended (%s)", exc)

        self._session_done.set()

    async def _playback_loop(self) -> None:
        """Streams 24kHz PCM audio chunks via a jitter-buffered callback stream with live mid-sentence speed."""
        def _play() -> None:
            stretcher = _PitchPreservingStretcher()
            raw_pending = bytearray()
            last_gen = self._barge_in_gen
            jitter_ready = False
            jitter_wait_start = 0.0
            # ~160ms raw pre-buffer + 280ms ring capacity prevents WebSocket burst stutter
            jitter_target_bytes = int(_LIVE_OUTPUT_RATE * 2 * 0.16)
            max_ring_bytes = int(_LIVE_OUTPUT_RATE * 2 * 0.28)
            slice_bytes = int(_LIVE_OUTPUT_RATE * 2 * 0.04)  # ~40ms slices

            def _audio_cb(outdata: bytearray, frames: int, _time_info: Any, _status: Any) -> None:
                need = frames * 2
                with self._pcm_ring_lock:
                    avail = len(self._pcm_ring)
                    if not jitter_ready or avail == 0:
                        outdata[:] = b"\x00" * need
                        return
                    take = min(need, avail)
                    outdata[:take] = self._pcm_ring[:take]
                    del self._pcm_ring[:take]
                if take < need:
                    outdata[take:] = b"\x00" * (need - take)

            with sd.RawOutputStream(
                samplerate=_LIVE_OUTPUT_RATE,
                channels=1,
                dtype="int16",
                blocksize=0,
                latency="high",
                callback=_audio_cb,
            ):
                while not self.stop_event.is_set() and (
                    not self._session_done.is_set() or not self._playback_q.empty() or len(raw_pending) > 0
                ):
                    if self._barge_in_gen != last_gen:
                        last_gen = self._barge_in_gen
                        raw_pending.clear()
                        stretcher.reset()
                        jitter_ready = False

                    # Drain all currently queued network chunks into raw_pending without blocking
                    pulled = False
                    while True:
                        try:
                            chunk = self._playback_q.get_nowait()
                        except queue.Empty:
                            break
                        if chunk:
                            pulled = True
                            now = time.monotonic()
                            if not self._turn_play_logged:
                                self._turn_play_logged = True
                                stretcher.reset()
                                jitter_ready = False
                                jitter_wait_start = now
                                rx_to_play = (now - self._first_rx_ts) * 1000.0 if self._first_rx_ts > 0 else 0.0
                                total_ms = (now - self._speech_end_ts) * 1000.0 if self._speech_end_ts > 0 else rx_to_play
                                print(
                                    f"  [Latency] first_chunk->audio_play={rx_to_play:.0f}ms | total_reply_latency={total_ms:.0f}ms"
                                )
                            raw_pending.extend(chunk)
                            self._last_activity = now

                    now = time.monotonic()
                    if not jitter_ready and len(raw_pending) > 0:
                        if len(raw_pending) >= jitter_target_bytes or (now - jitter_wait_start) >= 0.14:
                            jitter_ready = True

                    with self._pcm_ring_lock:
                        ring_len = len(self._pcm_ring)

                    if len(raw_pending) > 0 and ring_len < max_ring_bytes:
                        take = min(slice_bytes, len(raw_pending))
                        raw_slice = bytes(raw_pending[:take])
                        del raw_pending[:take]
                        speed = max(0.75, min(1.5, float(getattr(config, "LIVE_VOICE_SPEED", 1.0))))
                        out_chunk = stretcher.process(raw_slice, speed) if abs(speed - 1.0) >= 0.03 else raw_slice
                        if out_chunk:
                            with self._pcm_ring_lock:
                                self._pcm_ring.extend(out_chunk)
                            chunk_sec = len(out_chunk) / float(_LIVE_OUTPUT_RATE * 2)
                            self._speaking_until = max(self._speaking_until, now + chunk_sec + 0.65)
                        continue

                    if not pulled:
                        if jitter_ready and ring_len == 0 and len(raw_pending) == 0 and not self._is_model_speaking:
                            jitter_ready = False
                        time.sleep(0.005)

                # Wait briefly for remaining ring buffer to finish playing on clean shutdown
                while not self.stop_event.is_set():
                    with self._pcm_ring_lock:
                        if not self._pcm_ring:
                            break
                    time.sleep(0.02)

        await asyncio.to_thread(_play)

    async def _send_video_loop(self, session: Any) -> None:
        """Streams lightweight JPEG frames (0.5 FPS) without ever starving mic audio."""
        def _shrink_jpeg(raw: bytes) -> bytes:
            if len(raw) <= 24000:
                return raw
            try:
                import cv2

                arr = np.frombuffer(raw, dtype=np.uint8)
                img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if img is None:
                    return raw
                small = cv2.resize(img, (320, 180))
                ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 45])
                return buf.tobytes() if ok else raw
            except Exception:
                return raw

        while not self.stop_event.is_set() and not self._session_done.is_set():
            rt = self.vision_runtime or getattr(self.window, "vision_runtime", None)
            if rt is None or not getattr(rt, "camera_enabled", True):
                await asyncio.sleep(0.5)
                continue
            # Never compete with active mic audio or model speech playback
            if self._is_model_speaking or not self._audio_tx_q.empty():
                await asyncio.sleep(0.4)
                continue
            try:
                jpeg_bytes = await asyncio.to_thread(rt.get_latest_jpeg, True)
                if jpeg_bytes:
                    jpeg_bytes = await asyncio.to_thread(_shrink_jpeg, jpeg_bytes)
                    async with self._ws_send_lock:
                        await asyncio.wait_for(
                            session.send_realtime_input(
                                video=types.Blob(data=jpeg_bytes, mime_type="image/jpeg")
                            ),
                            timeout=0.8,
                        )
            except Exception as exc:
                logger.debug("Live video frame send skipped: %s", exc)
            await asyncio.sleep(2.0)

    async def run(self) -> SessionOutcome:
        """Connects to Gemini Live API and runs the full-duplex voice session."""
        if not config.GEMINI_API_KEY:
            return "fallback"

        model_name = getattr(config, "LIVE_API_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025")
        live_cfg = build_live_config()
        candidates: list[tuple[str, Optional[str]]] = []
        for pair in (
            (model_name, "v1beta"),
            (model_name, None),
            ("gemini-3.8-live", "v1beta"),
            ("gemini-3.1-flash-live-preview", "v1beta"),
            ("gemini-2.5-flash-native-audio-latest", "v1beta"),
            ("gemini-2.5-flash-native-audio-preview-12-2025", "v1beta"),
            ("gemini-2.5-flash-native-audio-preview-09-2025", "v1beta"),
            (model_name, "v1alpha"),
        ):
            if pair not in candidates:
                candidates.append(pair)

        self.window.set_state("listening")
        for cand_model, api_ver in candidates:
            client = (
                genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(api_version=api_ver))
                if api_ver
                else genai.Client(api_key=config.GEMINI_API_KEY)
            )
            retrying_this = False
            is_reconnect = False
            for attempt in range(4):
                try:
                    async with client.aio.live.connect(model=cand_model, config=live_cfg) as session:
                        if not is_reconnect:
                            with contextlib.suppress(Exception):
                                async with self._ws_send_lock:
                                    await session.send_client_content(
                                        turns=types.Content(
                                            role="user",
                                            parts=[
                                                types.Part.from_text(
                                                    text="[Session Started]: Greet Sir Abdullah briefly with 'At your service, Sir Abdullah.'"
                                                )
                                            ],
                                        ),
                                        turn_complete=True,
                                    )
                        tasks = [
                            asyncio.create_task(self._send_mic_loop(session)),
                            asyncio.create_task(self._receive_loop(session, client=client)),
                            asyncio.create_task(self._playback_loop()),
                            asyncio.create_task(self._send_video_loop(session)),
                        ]
                        await self._session_done.wait()
                        for t in tasks:
                            t.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await asyncio.gather(*tasks, return_exceptions=True)
                    if self._should_reconnect and attempt < 3 and not self.stop_event.is_set():
                        self._should_reconnect = False
                        is_reconnect = True
                        self._is_model_speaking = False
                        self._speaking_until = 0.0
                        _drain_queue(self._playback_q)
                        while not self._audio_tx_q.empty():
                            try:
                                self._audio_tx_q.get_nowait()
                            except asyncio.QueueEmpty:
                                break
                        self._session_done.clear()
                        await asyncio.sleep(0.3)
                        continue
                    retrying_this = False
                    break
                except Exception as exc:
                    err_s = str(exc).lower()
                    if attempt == 0 and not self.stop_event.is_set() and "handshake" in err_s:
                        logger.warning("Gemini Live handshake timed out; retrying once...")
                        self._session_done.clear()
                        await asyncio.sleep(0.4)
                        continue
                    if "404" in err_s or "not found" in err_s:
                        logger.warning(
                            "Gemini Live 404 for model=%s api_version=%s (%s); trying next fallback...",
                            cand_model,
                            api_ver or "default",
                            exc,
                        )
                        retrying_this = True
                        break
                    logger.warning("Gemini Live API session failed (model=%s, %s); falling back to local pipeline.", cand_model, exc)
                    return "fallback"
            if not retrying_this:
                break
        else:
            logger.warning("Gemini Live API returned 404 for all model/version candidates; falling back to local pipeline.")
            return "fallback"

        if self.stop_event.is_set():
            raise StopRequested
        return self._outcome


def _prefer_ipv4_for_gemini() -> None:
    """Forces IPv4 DNS resolution for generativelanguage.googleapis.com to avoid broken IPv6 handshakes."""
    orig = getattr(socket, "_jarvis_orig_getaddrinfo", None)
    if orig is not None:
        return
    orig_getaddrinfo = socket.getaddrinfo

    def _getaddrinfo(host: Any, port: Any, family: int = 0, type: int = 0, proto: int = 0, flags: int = 0):
        if isinstance(host, (str, bytes)) and "generativelanguage.googleapis.com" in (
            host.decode("utf-8", "ignore") if isinstance(host, bytes) else host
        ):
            try:
                return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
            except OSError:
                pass
        return orig_getaddrinfo(host, port, family, type, proto, flags)

    socket._jarvis_orig_getaddrinfo = orig_getaddrinfo  # type: ignore[attr-defined]
    socket.getaddrinfo = _getaddrinfo


def run_live_session(
    window: Any,
    stop_event: threading.Event,
    vision_runtime: Any = None,
) -> SessionOutcome:
    """Synchronous entry point for running a LiveVoiceSession from the voice thread."""
    _prefer_ipv4_for_gemini()
    session = LiveVoiceSession(window, stop_event, vision_runtime=vision_runtime)
    return asyncio.run(session.run())
