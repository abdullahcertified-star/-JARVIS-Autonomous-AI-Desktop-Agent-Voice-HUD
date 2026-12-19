"""Tests for Jiwa-inspired workspace, window control, tab control, task plan, and memory."""

from __future__ import annotations

import agent
from actions import window_workspace as ww


def test_context_memory_filters_sensitive_text() -> None:
    mem = ww._ContextMemory(maxlen=16, ttl_sec=60.0)
    mem.record("open chrome", "Positive sir, opened Chrome.")
    mem.record("my password is secret123456", "ok")
    mem.record("otp is 482910", "ok")
    mem.record("what is the weather", "Sunny")

    recent = mem.recent()
    assert len(recent) == 2
    assert recent[0]["question"] == "open chrome"
    assert recent[1]["question"] == "what is the weather"


def test_arrange_window_layout_side_by_side_and_undo(monkeypatch) -> None:
    ww._LAYOUT_HISTORY.clear()
    fake_wins = [
        {"hwnd": 101, "title": "Google Chrome", "app": "chrome.exe", "pid": 1, "rect": (10, 10, 800, 600)},
        {"hwnd": 202, "title": "Untitled - Notepad", "app": "notepad.exe", "pid": 2, "rect": (100, 50, 700, 500)},
    ]
    moved: list[tuple[int, int, int, int, int]] = []

    class FakeUser32:
        def IsWindow(self, hwnd: int) -> bool:
            return True

    monkeypatch.setattr(ww, "list_open_windows", lambda limit=30: fake_wins)
    monkeypatch.setattr(ww, "_get_work_area", lambda: (0, 0, 1920, 1040))
    monkeypatch.setattr(ww, "_move_hwnd", lambda hwnd, x, y, w, h: moved.append((hwnd, x, y, w, h)))
    monkeypatch.setattr(ww, "_user32", lambda: FakeUser32())

    res = ww.arrange_window_layout("side_by_side", ["chrome", "notepad"])
    assert res["success"] is True
    assert moved == [(101, 0, 0, 960, 1040), (202, 960, 0, 960, 1040)]

    moved.clear()
    undo_res = ww.arrange_window_layout("undo")
    assert undo_res["success"] is True
    assert moved == [(101, 10, 10, 800, 600), (202, 100, 50, 700, 500)]


def test_browser_tab_control_second_tab_close(monkeypatch) -> None:
    sent_keys: list[str] = []
    monkeypatch.setattr(ww, "_find_window", lambda name: {"hwnd": 1, "title": "Chrome"} if name == "chrome" else None)
    monkeypatch.setattr(ww, "_focus_hwnd", lambda hwnd: None)
    monkeypatch.setattr("keyboard.send", lambda combo: sent_keys.append(combo))

    res = ww.browser_tab_control("close_tab", "index:2")
    assert res["success"] is True
    assert sent_keys == ["ctrl+2", "ctrl+w"]


def test_check_fast_path_jiwa_hinglish_commands(monkeypatch) -> None:
    monkeypatch.setattr(agent, "arrange_window_layout", lambda layout, apps=None: f"layout:{layout}:{apps}")
    monkeypatch.setattr(agent, "control_named_window", lambda tgt, op: f"win:{tgt}:{op}")
    monkeypatch.setattr(agent, "browser_tab_control", lambda act, tgt="current", browser="": f"tab:{act}:{tgt}")

    assert agent.check_fast_path("Chrome aur Notepad side by side laga do") == "layout:side_by_side:['chrome', 'notepad']"
    assert agent.check_fast_path("Chrome ko left side mein laga do") == "win:chrome:snap_left"
    assert agent.check_fast_path("second tab band karo") == "tab:close_tab:index:2"
    assert agent.check_fast_path("undo last layout") == "layout:undo:None"


def test_execute_task_plan_runs_sequential_steps(monkeypatch) -> None:
    monkeypatch.setattr(agent, "check_fast_path", lambda s: f"done:{s}")
    out = agent.execute_task_plan(["step one", "step two"])
    assert "1. done:step one" in out
    assert "2. done:step two" in out


def test_scroll_with_memory_and_compose_gmail(monkeypatch) -> None:
    wheeled: list[float] = []
    opened_urls: list[str] = []
    monkeypatch.setattr("mouse.wheel", lambda amt: wheeled.append(amt))
    monkeypatch.setattr("webbrowser.open", lambda url: opened_urls.append(url) or True)

    r1 = ww.scroll_with_memory("up", steps=4)
    r2 = ww.scroll_with_memory("same")
    assert r1["success"] is True and r2["success"] is True
    assert wheeled == [4.0, 4.0]

    g_ok = ww.compose_gmail("test@example.com", subject="Hi", body="Hello")
    g_bad = ww.compose_gmail("not-an-email")
    assert g_ok["success"] is True and "to=test%40example.com" in opened_urls[0]
    assert g_bad["success"] is False

    monkeypatch.setattr(agent, "open_user_folder", lambda name: f"folder:{name}")
    assert agent.check_fast_path("downloads kholo") == "folder:downloads"
    assert "Scrolled up" in agent.check_fast_path("thoda aur")


def test_operate_screen_moves_mouse_and_types(monkeypatch) -> None:
    from types import SimpleNamespace
    from actions import gui_operator

    moved: list[tuple[int, int]] = []
    clicked: list[str] = []
    typed: list[str] = []
    sent: list[str] = []

    monkeypatch.setattr(gui_operator.config, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gui_operator, "_encode_screen_jpeg", lambda max_width=1280: (b"jpeg", 1000, 1000))
    monkeypatch.setattr(gui_operator, "_ensure_goal_app_focused", lambda _g: None)
    monkeypatch.setattr(gui_operator, "_foreground_process_name", lambda: "msedge.exe")
    monkeypatch.setattr("mouse.move", lambda x, y, absolute=True, duration=0: moved.append((x, y)))
    monkeypatch.setattr("mouse.click", lambda btn="left": clicked.append(btn))
    monkeypatch.setattr("keyboard.write", lambda txt, delay=0: typed.append(txt))
    monkeypatch.setattr("keyboard.send", lambda k: sent.append(k))
    monkeypatch.setattr(gui_operator.time, "sleep", lambda _s: None)

    responses = iter([
        SimpleNamespace(text='{"action":"click_and_type","x":400,"y":100,"text":"Alan Walker Faded","press_enter":true,"reason":"search"}'),
        SimpleNamespace(text='{"action":"click","x":300,"y":350,"reason":"play video"}'),
        SimpleNamespace(text='{"action":"done","summary":"Playing Alan Walker Faded on YouTube"}'),
    ])

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.models = SimpleNamespace(generate_content=lambda **_kw: next(responses))

    monkeypatch.setattr(gui_operator.genai, "Client", FakeClient)

    res = gui_operator.operate_screen("Search Alan Walker Faded on YouTube and click the video", move_cursor=True)
    assert res["success"] is True
    assert moved == [(400, 100), (300, 350)]
    assert clicked == ["left", "left"]
    assert typed == ["Alan Walker Faded"]
    assert "enter" in sent


def test_operate_screen_background_pixel_click_does_not_move_cursor(monkeypatch) -> None:
    from types import SimpleNamespace
    from actions import gui_operator

    bg_clicks: list[tuple[int, int, bool]] = []
    moved: list[tuple[int, int]] = []

    monkeypatch.setattr(gui_operator.config, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gui_operator, "_encode_screen_jpeg", lambda max_width=1280: (b"jpeg", 1000, 1000))
    monkeypatch.setattr(gui_operator, "_ensure_goal_app_focused", lambda _g: None)
    monkeypatch.setattr(gui_operator, "_foreground_process_name", lambda: "msedge.exe")
    monkeypatch.setattr(gui_operator, "_background_click", lambda x, y, double=False: bg_clicks.append((x, y, double)) or True)
    monkeypatch.setattr("mouse.move", lambda x, y, absolute=True, duration=0: moved.append((x, y)))
    monkeypatch.setattr(gui_operator.time, "sleep", lambda _s: None)

    responses = iter([
        SimpleNamespace(text='{"action":"click","x":500,"y":400,"reason":"click first website"}'),
        SimpleNamespace(text='{"action":"done","summary":"Clicked link in background"}'),
    ])

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.models = SimpleNamespace(generate_content=lambda **_kw: next(responses))

    monkeypatch.setattr(gui_operator.genai, "Client", FakeClient)

    res = gui_operator.operate_screen("Click first website")
    assert res["success"] is True
    assert bg_clicks == [(500, 400, False)]
    assert moved == []


def test_create_folder_and_open_folder_on_real_desktop(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(ww, "_get_windows_folder", lambda _name: tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(ww.os, "startfile", lambda p: opened.append(p))

    res = ww.create_folder("Megamaru", location="desktop")
    assert res["success"] is True
    assert (tmp_path / "Megamaru").is_dir()

    op_res = ww.open_folder("megamaru", location="desktop")
    assert op_res["success"] is True
    assert opened[0].lower() == str(tmp_path / "Megamaru").lower()

    missing = ww.open_folder("DoesNotExist", location="desktop")
    assert missing["success"] is False


def test_operate_screen_aborts_repeat_and_wrong_window(monkeypatch) -> None:
    from types import SimpleNamespace
    from actions import gui_operator

    monkeypatch.setattr(gui_operator.config, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gui_operator, "_encode_screen_jpeg", lambda max_width=960: (b"jpeg", 1000, 1000))
    monkeypatch.setattr(gui_operator, "_ensure_goal_app_focused", lambda _g: None)
    monkeypatch.setattr(gui_operator, "_background_click", lambda x, y, double=False: True)
    monkeypatch.setattr(gui_operator.time, "sleep", lambda _s: None)
    monkeypatch.setattr("keyboard.send", lambda _k: None)
    monkeypatch.setattr("keyboard.write", lambda _t, delay=0: None)

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.models = SimpleNamespace(
                generate_content=lambda **_kw: SimpleNamespace(
                    text='{"action":"click_and_type","x":400,"y":60,"text":"youtube.com","press_enter":true,"reason":"go"}'
                )
            )

    monkeypatch.setattr(gui_operator.genai, "Client", FakeClient)

    monkeypatch.setattr(gui_operator, "_foreground_process_name", lambda: "antigravity.exe")
    res_wrong = gui_operator.operate_screen("Open youtube.com in Edge")
    assert res_wrong["success"] is False
    assert "Antigravity" in res_wrong["message"]

    monkeypatch.setattr(gui_operator, "_foreground_process_name", lambda: "msedge.exe")
    res_rep = gui_operator.operate_screen("Open youtube.com in Edge")
    assert res_rep["success"] is False
    assert "Stopped repeating" in res_rep["message"]


def test_ocr_click_label_clicks_word_without_api(monkeypatch) -> None:
    import types
    import shutil
    from actions import screenshot

    moved: list[tuple[int, int]] = []
    clicked: list[str] = []

    monkeypatch.setattr(shutil, "which", lambda _name: "C:\\tesseract.exe")
    monkeypatch.setattr(screenshot, "capture_image", lambda: object())
    monkeypatch.setattr("mouse.get_position", lambda: (10, 20))
    monkeypatch.setattr("mouse.move", lambda x, y, absolute=True, duration=0: moved.append((x, y)))
    monkeypatch.setattr("mouse.click", lambda btn="left": clicked.append(btn))
    monkeypatch.setattr(ww.time, "sleep", lambda _s: None)

    fake_data = {
        "text": ["Speedtest", "GO", "Settings"],
        "left": [100, 500, 800],
        "top": [50, 300, 50],
        "width": [120, 80, 90],
        "height": [30, 60, 30],
    }
    fake_pytesseract = types.SimpleNamespace(
        Output=types.SimpleNamespace(DICT="dict"),
        image_to_data=lambda _img, output_type=None: fake_data,
    )
    monkeypatch.setitem(__import__("sys").modules, "pytesseract", fake_pytesseract)

    res = ww._ocr_click_label("GO", smart_mouse=True)
    assert res is not None and res["success"] is True
    assert res["method"] == "ocr"
    assert moved == [(540, 330), (10, 20)]
    assert clicked == ["left"]
