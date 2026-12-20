"""Tests for voice/live_session.py Gemini Live API integration."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from voice import live_session


def test_build_live_config_includes_tools_and_audio() -> None:
    cfg = live_session.build_live_config()
    assert "AUDIO" in (cfg.response_modalities or [])
    assert cfg.tools
    assert cfg.input_audio_transcription is not None
    assert cfg.output_audio_transcription is not None
    assert cfg.realtime_input_config is not None


def test_build_tool_map_contains_core_tools() -> None:
    tools = live_session.build_tool_map()
    assert "open_app" in tools
    assert "execute_windows_command" in tools
    assert "calculate" in tools


def test_live_session_executes_tool_call() -> None:
    window = MagicMock()
    stop_event = threading.Event()
    sess = live_session.LiveVoiceSession(window, stop_event)

    fake_session = MagicMock()
    fake_session.send_tool_response = AsyncMock()
    fake_call = SimpleNamespace(
        function_calls=[
            SimpleNamespace(id="call-1", name="calculate", args={"expression": "6 * 7"})
        ]
    )

    asyncio.run(sess._execute_tool_call(fake_session, fake_call))
    fake_session.send_tool_response.assert_awaited_once()
    sent = fake_session.send_tool_response.call_args.kwargs["function_responses"]
    assert len(sent) == 1
    assert sent[0].name == "calculate"
    assert "42" in sent[0].response["result"]


def test_live_session_falls_back_without_api_key(monkeypatch) -> None:
    monkeypatch.setattr(live_session.config, "GEMINI_API_KEY", "")
    window = MagicMock()
    stop_event = threading.Event()
    outcome = live_session.run_live_session(window, stop_event)
    assert outcome == "fallback"


def test_invoke_tool_adapts_kwarg_aliases() -> None:
    def fake_exec(request: str, confirmed: bool = False) -> str:
        return f"exec:{request}:{confirmed}"

    def fake_drive(letter: str) -> str:
        return f"drive:{letter}"

    def fake_folder(name: str, location: str = "desktop") -> str:
        return f"folder:{name}:{location}"

    def fake_click(label: str, smart_mouse: bool = False) -> str:
        return f"click:{label}:{smart_mouse}"

    assert live_session._invoke_tool(fake_exec, {"command": "cmd"}) == "exec:cmd:False"
    assert live_session._invoke_tool(fake_drive, {"drive": "D"}) == "drive:D"
    assert live_session._invoke_tool(fake_folder, {"folder_name": "Megamaru", "path": "desktop"}) == "folder:Megamaru:desktop"
    assert live_session._invoke_tool(fake_click, {"text": "Go", "smart_mouse": True}) == "click:Go:True"


def test_build_live_tools_is_focused_with_delegator() -> None:
    tools = live_session.build_live_tools()
    names = {fn.__name__ for fn in tools}
    assert "run_desktop_task" in names
    assert "open_app" in names
    assert "speedtest_control" in names
    assert "browser_automate" in names
    assert "system_power" in names
    assert len(tools) < 30


def test_is_terminate_command_handles_variants_and_indic_scripts() -> None:
    from voice.main import _is_terminate_command

    assert _is_terminate_command("terminate yourself")
    assert _is_terminate_command("service terminated yourself.")
    assert _is_terminate_command("टर्मिनेट योरसेल्फ")
    assert _is_terminate_command("ٹرمینیٹ یور سیلف")
    assert not _is_terminate_command("hello how are you")


def test_open_your_browser_fast_path_triggers_playwright(monkeypatch) -> None:
    import agent

    calls: list[tuple[str, str]] = []

    def fake_browser_automate(operation: str, url: str = "", **kwargs) -> str:
        calls.append((operation, url))
        return "Positive sir, built-in browser opened."

    monkeypatch.setattr(agent, "browser_automate", fake_browser_automate)
    res = agent.check_fast_path("Jarvis, open your browser")
    assert res == "Positive sir, built-in browser opened."
    assert calls == [("open_url", "https://www.google.com")]

    assert agent.check_fast_path("apna browser kholo") == "Positive sir, built-in browser opened."
    assert agent.check_fast_path("open playwright browser") == "Positive sir, built-in browser opened."


def test_needs_agent_fallback_catches_hallucinated_browser_claims() -> None:
    assert not live_session._needs_agent_fallback("Hello Jarvis", "Jee Sir, kya hukum hai?")
    assert live_session._needs_agent_fallback(
        "youtube open karo aur cicada 3301 search karo",
        "Jee Sir, YouTube open kar raha hoon aur Cicada 3301 search kar raha hoon.",
    )
    assert live_session._needs_agent_fallback(
        "second number wali video chala do",
        "Second video play ho chuka hai.",
    )
    assert live_session._needs_agent_fallback(
        "back jao",
        "Jee Sir, main previous tab par aa gaya hoon.",
    )


def test_needs_agent_fallback_detects_missed_actions() -> None:
    assert live_session._needs_agent_fallback("open chrome", "I cannot do that right now.") is True
    assert live_session._needs_agent_fallback("No song is playing.", "Sorry, nothing is playing.") is False
    assert live_session._needs_agent_fallback("what is an API?", "An API is an interface.") is False


def test_play_youtube_opens_watch_url_directly(monkeypatch) -> None:
    from actions import browser

    opened: list[str] = []
    monkeypatch.setattr(browser, "_find_first_youtube_video_id", lambda q: "60ItHLz5WEA")
    monkeypatch.setattr(browser, "_open_in_browser", lambda url, br: opened.append(url) or f" in {br}")

    res = browser.play_youtube({"query": "Alan Walker Faded", "browser": "edge"})
    assert res["success"] is True
    assert opened == ["https://www.youtube.com/watch?v=60ItHLz5WEA&autoplay=1"]
