# J.A.R.V.I.S. — Browser Automation Audit Report

## 1. Existing Implementation Discovered
- **Module:** `actions/browser.py` (`open_url`, `search_google`, `search_youtube`, `play_youtube`)
- **Transport:** Win32 `Ctrl+L` + clipboard paste + `Enter`, `os.startfile`, and `webbrowser.open`.
- **Flask API (`app.py`):** Exposes `/execute`, `/chat`, `/chat/reset`, `/`, `/dashboard` with `_security_guard()`. No dedicated browser status/task cancellation endpoints existed.
- **Voice & AI Agent (`agent.py`, `voice/live_session.py`):** Routes natural-language commands through `JarvisAgent` (72 tools) and `LiveVoiceSession` (29 focused core tools).
- **Risk/Approval System (`commands/safety.py`, `voice/ui.py`, `ConfirmationModal.tsx`):** Existing 4-tier `LOW / MEDIUM / HIGH / CRITICAL` risk taxonomy and modal approval gate — previously only wired to shell commands, NOT browser actions.
- **3D HUD (`voice/web/`):** Has `Dashboard`, `Home` (3D Orb), `Chat`, `ARGame`, `AirDraw`. No browser session status, active URL/tab indicator, action progress, approval request badge, or cancel-task control existed.

## 2. Root Causes & Gaps Found
1. **No DOM/Accessibility Engine:** `playwright` was not installed. Clicking buttons, filling forms, reading webpage content, extracting links/tables, and inspecting the accessibility tree were impossible reliably.
2. **Fragile Keyboard Navigation:** Relying on `Ctrl+L` + clipboard hijacked the user's clipboard, failed when focus drifted to another window (e.g., Antigravity IDE), and spawned duplicate tabs.
3. **No Session Lifecycle Management:** No persistent browser context, tab tracking, crash/disconnect detection, safe reconnect, or clean resource shutdown.
4. **No Security Gates on Browser Actions:** Form submission, file uploads, sensitive/account actions, and destructive operations had no `LOW / MEDIUM / HIGH / CRITICAL` classification or explicit confirmation gate.
5. **No Prompt-Injection Boundary:** Webpage text was not marked/sanitized as untrusted data when returned to Gemini.
6. **No HUD Browser Telemetry or Cancellation:** Users could not see the active browser URL, tab, current task, last action, or cancel a running browser operation from the 3D HUD.
7. **No Structured Return Schema or Failure Screenshots:** Browser actions returned short text strings instead of structured dictionaries with `url`, `title`, `tabs`, `risk_level`, `error_code`, and `screenshot_path` on failure.

## 3. Planned Upgrade Architecture
- **`browser_engine/` (new modular package):**
  - `security.py` — 4-tier `BrowserRiskLevel` (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`), URL validation (blocks `file://`, `javascript:`, unsafe schemes), untrusted webpage content framing, sensitive-data scrubbing (cookies/tokens/passwords never returned), and confirmation gate integration with `voice/ui.py`.
  - `manager.py` — Thread-safe Playwright async lifecycle manager (`BrowserManager`) using installed `msedge` / `chrome` / `chromium` with persistent profile support (`%USERPROFILE%\.jarvis\browser_profile`), tab tracking, disconnect detection, safe reconnect, cancellation token (`threading.Event`), failure screenshots, execution logging, and live status snapshots for the HUD and Flask API.
  - `operations.py` — Complete structured browser functions: `open_url`, `search_web` (Google/Bing), `click_element`, `type_text`, `fill_form`, `read_page`, `extract_structured`, `inspect_accessibility`, `scroll_page`, `open_tab`, `close_tab`, `switch_tab`, `list_tabs`, `go_back`, `go_forward`, `refresh_page`, `take_screenshot`, `download_file`, `upload_file` (confirmation-gated), `get_status`, `cancel_task`, `close_browser`.
- **Action & Agent Integration:**
  - Register `browser_auto` action in `dispatcher.py` + `utils/validator.py`.
  - Expose Playwright tools in `agent.py` (keeping existing `open_url` / `search_google` / `search_youtube` / `play_youtube_video` backward compatible).
- **Flask API (`app.py`) & HUD (`voice/ui.py`, `voice/web/components/BrowserPanel.tsx`):**
  - Add `GET /browser/status` and `POST /browser/cancel` (protected by `_security_guard()`).
  - Add a compact, toggleable **Browser Automation** status card in the 3D HUD showing connection status, active browser, URL, active tab, current task, progress, last action, success/failure status, and a **Cancel Task** button.
