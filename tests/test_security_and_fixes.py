"""Tests for security, concurrency, and logical bug fixes."""

from __future__ import annotations

from unittest.mock import patch

import agent
from actions import context as ctx_mod
from actions import macro, system
from app import create_app
from commands.safety import RiskLevel, SafetyEngine
from voice.watcher import SystemWatcher


def test_calculate_safe_ast_valid_and_blocked() -> None:
    assert "144" in agent.calculate("12^2")
    assert "37" in agent.calculate("sqrt(144) + 25")
    assert "6" in agent.calculate("2 x 3")

    blocked = agent.calculate("().__class__.__bases__[0].__subclasses__()")
    assert "Could not calculate" in blocked

    huge_pow = agent.calculate("9^999999")
    assert "Could not calculate" in huge_pow


def test_download_file_rejects_non_http_scheme() -> None:
    res = agent.download_file_from_web("file:///C:/Windows/System32/drivers/etc/hosts")
    assert "unsupported or invalid URL scheme" in res


def test_safety_engine_catches_single_ampersand_backtick_and_newline() -> None:
    for cmd in ("echo hi & whoami", "echo `whoami`", "echo $(whoami)", "echo hi\nwhoami"):
        report = SafetyEngine.analyze(cmd)
        assert report.risk_level == RiskLevel.HIGH
        assert report.requires_confirmation is True


def test_system_operations_and_ping_validation() -> None:
    assert "minimize_all" in system._OPERATIONS
    assert "set_brightness" in system._OPERATIONS

    bad_ping = system._ping({"host": "-t 127.0.0.1"})
    assert bad_ping["success"] is False
    assert "Invalid ping host" in bad_ping["message"]


def test_macro_default_workflows_use_valid_params() -> None:
    goodnight_ops = [s.get("operation") for s in macro.DEFAULT_WORKFLOWS["goodnight_routine"]["steps"]]
    assert "screen_brightness" in goodnight_ops
    assert "minimize_all" in goodnight_ops

    news_step = next(s for s in macro.DEFAULT_WORKFLOWS["morning_briefing"]["steps"] if s["action"] == "get_news")
    assert news_step.get("topic") == "technology"


def test_api_token_and_origin_guard(monkeypatch) -> None:
    import config

    monkeypatch.setattr(config, "API_TOKEN", "secret-test-token")
    app = create_app()
    app.config.update(TESTING=True)
    client = app.test_client()

    # Cross-origin blocked
    r_cors = client.post(
        "/execute",
        json={"action": "get_news"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert r_cors.status_code == 403

    # Missing token blocked
    r_no_auth = client.post("/execute", json={"action": "get_news"})
    assert r_no_auth.status_code == 401

    # Valid Bearer token allowed (validation runs)
    r_ok = client.post(
        "/execute",
        json={"action": "unknown_action_xyz"},
        headers={"Authorization": "Bearer secret-test-token"},
    )
    assert r_ok.status_code == 200


def test_watcher_respects_focus_mode_suppression() -> None:
    ctx_mod.enable_focus("deep work")
    try:
        watcher = SystemWatcher()
        with patch("voice.watcher.psutil.virtual_memory") as mock_mem, \
             patch("voice.watcher.psutil.disk_usage") as mock_disk, \
             patch("voice.watcher.psutil.cpu_percent", return_value=10.0), \
             patch("voice.watcher.psutil.sensors_battery", return_value=None):
            mock_mem.return_value.percent = 92.0  # warning (<95), should be suppressed in focus mode
            mock_mem.return_value.used = 14 * 1024**3
            mock_mem.return_value.total = 16 * 1024**3
            mock_disk.return_value.free = 50 * 1024**3

            alerts = watcher.check_metrics()
            assert alerts == []
    finally:
        ctx_mod.disable_focus()
