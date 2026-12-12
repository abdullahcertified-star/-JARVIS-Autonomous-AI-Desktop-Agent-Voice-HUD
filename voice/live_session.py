"""Real-time Gemini Live API bidirectional audio session for JARVIS.

Streams 16kHz PCM microphone frames directly to Gemini Live over WebSockets
and streams 24kHz PCM response audio straight to the speakers as chunks arrive,
with native server-side VAD, instant barge-in (<50ms), and full tool calling
via agent.ALL_TOOLS.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import queue
import threading
import time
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
    "- Never claim an action succeeded unless the tool output confirms it.\n"
    "- Speak in 1-2 crisp, natural sentences unless detailed explanation is requested.\n"
    "- In English: prefix successes with 'Positive sir,' and failures with 'Negative sir,'.\n"
    "- In Urdu / Roman Urdu / Hinglish: prefix with 'Jee Sir,' and interpret speech accurately in English/Urdu/Hinglish (never confuse Urdu with unrelated scripts).\n"
    "- Answer factual questions directly using your knowledge or search_web_summary."
)

SessionOutcome = Literal["standby", "terminate", "fallback"]


_KWARG_ALIASES: dict[str, tuple[str, ...]] = {
    "request": ("command", "cmd", "query", "prompt", "text"),
    "letter": ("drive", "drive_letter"),
    "app_name": ("app", "name", "target", "application"),
    "app": ("app_name", "name", "target", "application"),
    "query": ("q", "search", "topic", "text"),
    "url": ("link", "site", "website"),
    "path": ("file", "filepath", "folder", "dir", "directory"),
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


def build_tool_map() -> dict[str, Any]:
    """Builds a name -> callable lookup for all JARVIS agent tools."""
    return {fn.__name__: fn for fn in agent.ALL_TOOLS if callable(fn)}


def build_live_config() -> types.LiveConnectConfig:
    """Constructs the LiveConnectConfig with low-latency audio, VAD, thinking=0, and tools."""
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
        tools=agent.ALL_TOOLS,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                silence_duration_ms=int(getattr(config, "LIVE_VAD_SILENCE_MS", 350)),
                prefix_padding_ms=int(getattr(config, "LIVE_VAD_PREFIX_PADDING_MS", 150)),
            )
        ),
    )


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
        self._audio_tx_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=256)
        self._outcome: SessionOutcome = "standby"
        self._session_done = asyncio.Event()
        self._last_activity = time.monotonic()
        self._speaking_until = 0.0
        self._is_model_speaking = False
        self._speech_end_ts: float = 0.0
        self._first_rx_ts: float = 0.0
        self._turn_rx_logged: bool = False
        self._turn_play_logged: bool = False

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
                    result = await asyncio.wait_for(asyncio.to_thread(_invoke_tool, fn, args), timeout=15.0)
                    output = str(result)
                except asyncio.TimeoutError:
                    logger.warning("Live tool '%s' timed out after 15s", name)
                    output = f"Tool timeout in {name}: operation took too long."
                except Exception as exc:
                    logger.warning("Live tool '%s' failed: %s", name, exc)
                    output = f"Tool error in {name}: {exc}"

            responses.append(
                types.FunctionResponse(
                    id=call_id,
                    name=name,
                    response={"result": output},
                )
            )

        if responses:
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
            barge_thresh = max(ambient * float(getattr(config, "BARGE_IN_ENERGY_RATIO", 4.0)), 550.0)
            speech_thresh = max(ambient, 120.0)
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
                    is_jarvis_speaking = (
                        self._is_model_speaking
                        or now_mono < self._speaking_until
                        or not self._playback_q.empty()
                    )
                    if is_jarvis_speaking:
                        if rms >= barge_thresh:
                            barge_hits += 1
                        else:
                            barge_hits = 0
                        if barge_hits < 7:
                            continue
                        _drain_queue(self._playback_q)
                        self._is_model_speaking = False
                        self._speaking_until = 0.0
                        self.window.set_state("listening")
                    else:
                        barge_hits = 0

                    if rms > speech_thresh:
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

                    pcm_bytes = pcm.astype(np.int16, copy=False).tobytes()
                    loop.call_soon_threadsafe(_enqueue_audio, pcm_bytes)

        async def _audio_sender() -> None:
            while not self.stop_event.is_set() and not self._session_done.is_set():
                try:
                    pcm_bytes = await asyncio.wait_for(self._audio_tx_q.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                try:
                    await session.send_realtime_input(
                        audio=types.Blob(
                            data=pcm_bytes,
                            mime_type=f"audio/pcm;rate={_LIVE_INPUT_RATE}",
                        )
                    )
                except Exception as exc:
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

    async def _receive_loop(self, session: Any) -> None:
        """Receives audio chunks, transcriptions, barge-in signals, and tool calls."""
        user_buf: list[str] = []
        model_buf: list[str] = []

        def _flush_user() -> Optional[SessionOutcome]:
            if not user_buf:
                return None
            full_text = "".join(user_buf).strip()
            user_buf.clear()
            if not full_text:
                return None
            print(f"You: {full_text}")
            self.window.add_message("you", full_text)
            return self._check_user_meta(full_text)

        def _flush_model() -> None:
            if not model_buf:
                return
            full_text = "".join(model_buf).strip()
            model_buf.clear()
            if not full_text:
                return
            from voice.pipeline import classify_reply

            tone = classify_reply(full_text)
            print(f"Jarvis: {full_text}")
            self.window.add_message("jarvis", full_text, tone)

        while not self.stop_event.is_set() and not self._session_done.is_set():
            received_any = False
            async for msg in session.receive():
                received_any = True
                if self.stop_event.is_set() or self._session_done.is_set():
                    break

                if getattr(msg, "tool_call", None):
                    self.window.set_state("thinking")
                    await self._execute_tool_call(session, msg.tool_call)
                    continue

                sc = getattr(msg, "server_content", None)
                if not sc:
                    continue

                if getattr(sc, "interrupted", False):
                    _drain_queue(self._playback_q)
                    self._is_model_speaking = False
                    self._speaking_until = 0.0
                    _flush_model()
                    self.window.set_state("listening")
                    self._last_activity = time.monotonic()

                in_tx = getattr(sc, "input_transcription", None)
                if in_tx and getattr(in_tx, "text", None):
                    user_buf.append(in_tx.text)
                    self._last_activity = time.monotonic()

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
                    _flush_model()
                    if outcome:
                        self._outcome = outcome
                        self._session_done.set()
                        break
                    self.window.set_state("listening")
                    self._last_activity = time.monotonic()

            if not received_any:
                # Underlying WebSocket closed cleanly
                break

        self._session_done.set()

    async def _playback_loop(self) -> None:
        """Streams 24kHz PCM audio chunks to the speaker with minimal latency."""
        def _play() -> None:
            with sd.RawOutputStream(
                samplerate=_LIVE_OUTPUT_RATE,
                channels=1,
                dtype="int16",
                blocksize=480,
                latency="low",
            ) as out_stream:
                while not self.stop_event.is_set() and (not self._session_done.is_set() or not self._playback_q.empty()):
                    try:
                        chunk = self._playback_q.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if chunk:
                        now = time.monotonic()
                        if not self._turn_play_logged:
                            self._turn_play_logged = True
                            rx_to_play = (now - self._first_rx_ts) * 1000.0 if self._first_rx_ts > 0 else 0.0
                            total_ms = (now - self._speech_end_ts) * 1000.0 if self._speech_end_ts > 0 else rx_to_play
                            print(
                                f"  [Latency] first_chunk->audio_play={rx_to_play:.0f}ms | total_reply_latency={total_ms:.0f}ms"
                            )
                        self._last_activity = now
                        # Keep echo gate active for chunk duration + 450ms room decay
                        chunk_sec = len(chunk) / float(_LIVE_OUTPUT_RATE * 2)
                        self._speaking_until = max(self._speaking_until, now + chunk_sec + 0.45)
                        out_stream.write(chunk)

        await asyncio.to_thread(_play)

    async def _send_video_loop(self, session: Any) -> None:
        """Streams 1 FPS JPEG frames from VisionRuntime to Gemini Live when enabled."""
        while not self.stop_event.is_set() and not self._session_done.is_set():
            rt = self.vision_runtime or getattr(self.window, "vision_runtime", None)
            if rt is None or not getattr(rt, "camera_enabled", True):
                await asyncio.sleep(0.5)
                continue
            try:
                jpeg_bytes = await asyncio.to_thread(rt.get_latest_jpeg, True)
                if jpeg_bytes:
                    await asyncio.wait_for(
                        session.send_realtime_input(
                            video=types.Blob(data=jpeg_bytes, mime_type="image/jpeg")
                        ),
                        timeout=3.0,
                    )
            except Exception as exc:
                logger.debug("Live video frame send skipped: %s", exc)
            await asyncio.sleep(1.0)

    async def run(self) -> SessionOutcome:
        """Connects to Gemini Live API and runs the full-duplex voice session."""
        if not config.GEMINI_API_KEY:
            return "fallback"

        client = genai.Client(api_key=config.GEMINI_API_KEY)
        model_name = getattr(config, "LIVE_API_MODEL", "gemini-2.5-flash-native-audio-preview-12-2025")
        live_cfg = build_live_config()

        self.window.set_state("listening")
        try:
            async with client.aio.live.connect(model=model_name, config=live_cfg) as session:
                tasks = [
                    asyncio.create_task(self._send_mic_loop(session)),
                    asyncio.create_task(self._receive_loop(session)),
                    asyncio.create_task(self._playback_loop()),
                    asyncio.create_task(self._send_video_loop(session)),
                ]
                await self._session_done.wait()
                for t in tasks:
                    t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as exc:
            logger.warning("Gemini Live API session failed (%s); falling back to local pipeline.", exc)
            return "fallback"

        if self.stop_event.is_set():
            raise StopRequested
        return self._outcome


def run_live_session(
    window: Any,
    stop_event: threading.Event,
    vision_runtime: Any = None,
) -> SessionOutcome:
    """Synchronous entry point for running a LiveVoiceSession from the voice thread."""
    session = LiveVoiceSession(window, stop_event, vision_runtime=vision_runtime)
    return asyncio.run(session.run())
