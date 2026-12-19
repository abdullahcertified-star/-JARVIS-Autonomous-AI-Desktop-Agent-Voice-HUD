"""Unit tests for browser_engine.speedtest state machine, DOM parser, and voice fast-paths."""

from __future__ import annotations

import agent
from browser_engine.speedtest import SpeedtestRunner, SpeedtestState, parse_speedtest_text


def test_parse_speedtest_text_extracts_verified_metrics_only() -> None:
    sample = (
        "DOWNLOAD Mbps\n48.25\n"
        "UPLOAD Mbps\n19.40\n"
        "Ping ms\n14\n"
        "Jitter ms\n2.3\n"
        "Packet Loss 0.0%\n"
    )
    parsed = parse_speedtest_text(sample)
    assert parsed["download_mbps"] == 48.25
    assert parsed["upload_mbps"] == 19.40
    assert parsed["ping_ms"] == 14.0
    assert parsed["jitter_ms"] == 2.3
    assert parsed["packet_loss"] == "0.0%"

    empty = parse_speedtest_text("Connecting to optimal server...")
    assert empty["download_mbps"] is None
    assert empty["upload_mbps"] is None
    assert empty["ping_ms"] is None
    assert empty["running_hint"] is True


def test_speedtest_runner_state_machine_and_cancel() -> None:
    runner = SpeedtestRunner()
    assert runner.get_status()["state"] == SpeedtestState.IDLE.value
    assert runner.get_result()["success"] is False

    # Simulate an active test state and verify status/cancel never start a duplicate
    runner._set_state(SpeedtestState.TEST_RUNNING, "Running: DL 30.0 Mbps")
    st = runner.get_status()
    assert st["state"] == SpeedtestState.TEST_RUNNING.value
    assert "30.0" in st["message"]

    cn = runner.cancel()
    assert cn["success"] is True
    assert runner.get_status()["state"] == SpeedtestState.CANCELLED.value


def test_voice_fast_paths_do_not_duplicate_speedtest(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(agent, "speedtest_control", lambda op="start": calls.append(op) or f"op:{op}")

    assert agent.check_fast_path("Jarvis, do the speed test") == "op:start"
    assert agent.check_fast_path("How is the speed test going?") == "op:status"
    assert agent.check_fast_path("What was the speed test result?") == "op:result"
    assert agent.check_fast_path("Stop the speed test") == "op:cancel"
    assert calls == ["start", "status", "result", "cancel"]
