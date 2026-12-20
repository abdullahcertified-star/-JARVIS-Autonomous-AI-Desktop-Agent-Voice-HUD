# JARVIS Desktop Automation Server & AI Agent

[![License: GPL-3.0](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)
[![AI: Google GenAI](https://img.shields.io/badge/AI-Google%20GenAI%20SDK-orange.svg)](https://ai.google.dev/)
[![Speech: Edge Neural / Gemini TTS](https://img.shields.io/badge/Voice-Edge%20Neural%20%2F%20Gemini-purple.svg)](voice/)

A local Windows desktop automation engine, voice assistant, and autonomous AI agent powered directly by the **Google GenAI SDK (`google-genai`)** with native Gemini function calling.

Commands can be spoken out loud via the floating **holographic Next.js/Three.js HUD**, queried via natural language (`POST /chat`), or triggered directly via structured JSON (`POST /execute`).

```json
{"message": "Jarvis, find which process is using port 5000"}
```
```json
{"success": true, "reply": "Positive sir, port 5000 is currently free and not in use by any process."}
```

---

## Key Features

- **No Application Lists to Maintain**: Dynamically scans the Start Menu, Desktop, Windows Registry (`App Paths` + `Uninstall`), `PATH`, `Program Files`, and Microsoft Store (UWP) apps on first run with RapidFuzz alias generation.
- **Windows Command Master Knowledge Base**: Integrates **492 reference commands** across 13 Windows administration, networking, developer, and diagnostics families.
- **4-Tier Safety & Risk Classification**: Classifies every command into **`LOW`**, **`MEDIUM`**, **`HIGH`**, or **`CRITICAL`** risk. Destructive operations (`format`, `taskkill`, `del /s`, `reg delete`, `netsh advfirewall`) are strictly gated and require explicit confirmation.
- **Interactive HUD Risk Confirmation Modal**: When a `HIGH` or `CRITICAL` risk command is triggered, an interactive glassmorphic HUD dialog appears with a live countdown timer, glowing amber/crimson safety badges, command preview, and instant Approve/Deny buttons (with dual voice/click authorization).
- **Natural Language Intent Mapping**: Converts conversational requests (*"what's my IP"*, *"find port 5000"*, *"create folder Projects on desktop"*) into validated Windows CLI and PowerShell commands with dynamic parameter binding.
- **Natural Language Result Interpretation**: Formats raw technical `stdout`/`stderr` into concise, humanized spoken responses.
- **Cinematic Marvel-Style Audio (SFX)**: Zero-latency in-memory futuristic audio cues for wake word detection, speech-end acknowledgment, action success/failure tones, standby sleep, and system shutdown.
- **Real-Time Voice Interruption (Barge-In)**: Background microphone energy monitor during TTS playback. If the user speaks while Jarvis is talking, audio cuts off within 50ms and Jarvis seamlessly returns to recording.
- **Proactive Desktop Background Watcher**: Autonomous daemon monitoring system vitals (RAM >90%, disk depletion <10GB, sustained CPU spikes, critical battery) and speaking proactive advisory alerts with intelligent cooldown debouncing.
- **Holographic 3D Voice HUD**: Floating Next.js + Three.js particle sphere reacting to wake words, voice amplitude, and listening states with continuous conversation sessions.
- **Graceful Self-Termination**: Understands natural shutdown commands (*"Jarvis terminate yourself"*, *"shutdown jarvis"*, *"goodbye"*, *"stand down"*), closing the HUD and stopping all background audio loops cleanly.
- **Rich Training Dataset**: Includes **24,110 natural-language training pairs** in `database/jarvis_command_dataset.jsonl` for offline fine-tuning or evaluation.

---

## Setup (Easy Quick Start)

### Option 1: Full Windows Setup (Recommended — Voice, 3D HUD, Playwright Browser, Air Draw & System Control)

```powershell
# 1. Clone the repository
git clone https://github.com/abdullahcertified-star/-JARVIS-Autonomous-AI-Desktop-Agent-Voice-HUD.git
cd -JARVIS-Autonomous-AI-Desktop-Agent-Voice-HUD

# 2. Create a Python virtual environment & install dependencies
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install -r requirements-voice.txt

# 3. Copy the example config and paste your GEMINI_API_KEY inside .env
copy .env.example .env

# 4. Run JARVIS (or double-click Start_JARVIS.bat)
.venv\Scripts\python -m voice.main
```

> **Prerequisites for a fresh PC:** Python 3.10+ (add to PATH) and **Node.js 20+** (used once by `Start_JARVIS.bat` to build the 3D HUD into `voice/web/out/`).
>
> **Auto-Setup:** Both `Start_JARVIS.bat` and `python -m voice.main` automatically create `.env` from `.env.example` if missing, open it in Notepad when `GEMINI_API_KEY` is blank/placeholder, and scan your installed applications and drives on startup.
>
> **Tip:** Playwright automatically uses your installed **Microsoft Edge** or **Google Chrome** with an isolated persistent profile (`%USERPROFILE%\.jarvis\browser_profile`) — your personal browser settings stay untouched.
>
> **DroidCam (optional):** Enable USB Debugging on your phone, open DroidCam, and run `adb forward tcp:4747 tcp:4747`.

First run prints something like:
```text
Scanning installed applications...
Found 1345 applications in 2.9s.
  ✓ Google Chrome
  ✓ Microsoft Edge
  ✓ Microsoft Visual Studio Code (User)
  ✓ Cisco Packet Tracer
Application database loaded.
JARVIS Desktop API Ready.
```

Configure your environment in `.env` (copy from [`.env.example`](.env.example)):
```env
GEMINI_API_KEY=your_gemini_api_key_here
JARVIS_GEMINI_MODEL=gemini-flash-lite-latest
JARVIS_LIVE_API_VOICE=Orus
GEMINI_TTS_MODEL=edge-tts
JARVIS_HOST=0.0.0.0
JARVIS_PORT=5000
```

### Option 2: Docker Setup (Web API & Browser Dashboard)

Docker runs the Flask API server (`app.py` on port `5000`) and the web dashboard (`http://127.0.0.1:5000/dashboard`) in an isolated Linux container. *(For microphone, DroidCam, Air Draw, and Windows app/CMD control, use Option 1 natively on Windows.)*

```powershell
# 1. Build the Docker image
docker build -t jarvis-api .

# 2. Run the container (or click Run in Docker Desktop GUI with Host port 5000 & GEMINI_API_KEY)
docker run -d --name jarvis-api -p 5000:5000 --env-file .env jarvis-api
```

Then open **http://127.0.0.1:5000/dashboard** (or **http://127.0.0.1:5000/** for API status) in your browser.

---

## Windows Command Knowledge Base & Safety Layer

JARVIS embeds an internal command knowledge base covering 13 master Windows categories:

| Category | Commands | Common Uses |
| :--- | :---: | :--- |
| **File & Directory** | 43 | `dir`, `tree`, `mkdir`, `robocopy`, `icacls`, `cipher`, `makecab` |
| **System & Information** | 28 | `ver`, `winver`, `systeminfo`, `hostname`, `whoami`, `msinfo32` |
| **Networking** | 33 | `ipconfig`, `ping`, `netstat`, `nslookup`, `route`, `Test-NetConnection` |
| **Processes, Services & Tasks** | 23 | `tasklist`, `taskkill`, `sc`, `schtasks`, `Get-Service`, `Start-Process` |
| **Users, Groups & Security** | 39 | `net user`, `net localgroup`, `whoami /all`, `cmdkey`, `Get-Acl`, `auditpol` |
| **Disk, Storage & Recovery** | 29 | `diskpart`, `chkdsk`, `defrag`, `format`, `Get-Disk`, `mountvol` |
| **Windows Repair & Administration** | 36 | `sfc`, `dism`, `bootrec`, `bcdedit`, `perfmon`, `resmon`, `reg` |
| **CMD Shell & Batch Scripting** | 44 | `for`, `if`, `set`, `assoc`, `ftype`, `pushd`, `popd`, `redirection` |
| **PowerShell Core / Windows PowerShell** | 89 | `Get-ChildItem`, `Select-String`, `Invoke-WebRequest`, `Get-WinEvent` |
| **Developer & Git** | 49 | `git`, `python`, `pip`, `npm`, `node`, `winget`, `dotnet`, `java` |
| **Windows Package & App Management** | 20 | `winget`, `msiexec`, `Get-AppxPackage`, `DISM /Get-ProvisionedAppxPackages` |
| **Diagnostics, Logs & Performance** | 26 | `eventvwr`, `wevtutil`, `resmon`, `logman`, `pktmon`, `typeperf` |
| **Windows Scripting / Legacy Utilities** | 33 | `cscript`, `wsl`, `powershell`, `pwsh`, `robocopy`, `bitsadmin` |

### Safety Risk Policy

```
User Request ──► Intent Matcher ──► Safety Engine ──► [Risk Check]
                                                           │
              ┌────────────────────────────────────────────┴───────────────────────────┐
              ▼                                                                        ▼
       [LOW / MEDIUM]                                                           [HIGH / CRITICAL]
       Auto-executed                                                            Confirmation Required
       • ipconfig, ping, tasklist                                               • taskkill, del /s, rd /s
       • dir, systeminfo, whoami                                                • format, diskpart, bcdedit
       • mkdir, winget install                                                  • reg delete, netsh advfirewall
```

For full details, see [`COMMANDS_GUIDE.md`](COMMANDS_GUIDE.md).

---

## API Reference

### Endpoints
- `POST /chat`: Multi-turn conversational interaction with JARVIS (supports automatic function calling). Body: `{"message": "string"}`.
- `POST /chat/reset`: Clears conversation history.
- `POST /execute`: Direct low-level JSON action dispatcher.
- `GET /`: Health status and count of indexed applications.
- `GET /dashboard`: Web telemetry dashboard.

### Core Dispatcher Actions

| Action | Required Fields | Description |
| :--- | :--- | :--- |
| `command` | `operation` (`execute` / `match` / `search` / `info`) | Natural-language Windows command executor, intent matcher, and knowledge base search. |
| `open_app` | `target` (aliases: `app`, `app_name`) | Fuzzy-matches and launches any installed desktop or Store application. |
| `refresh_apps` | — | Rescans the system and updates `database/apps.json`. |
| `open_url` | `url` (+optional `browser`) | Opens a web page in default or specified browser. |
| `search_google` | `query` (+optional `browser`) | Performs a Google search. |
| `search_youtube` | `query` (+optional `browser`) | Searches YouTube. |
| `get_news` | optional `topic`, `limit` | Fetches live Google News RSS headlines. |
| `keyboard` | `operation`: `type` / `press` / `hotkey` | Keystroke and text typing automation. |
| `mouse` | `operation`: `move` / `click` / `scroll` / `position` | Cursor movement and clicks. |
| `clipboard` | `operation`: `copy` / `paste` / `clear` | Windows clipboard management. |
| `explorer` | `operation`: `open` / `reveal` / `read` / `create` / `update` / `delete` | File/folder CRUD. Deletions safely route to Recycle Bin via `send2trash`. |
| `system` | `operation`: `status` / `volume_up` / `volume_down` / `set_volume` / `mute` / `run_command` / `shutdown` / `restart` / `lock` / `sleep` | Controls system hardware, audio, power states, and executes validated shell commands. |
| `media` | `operation`: `play_pause` / `next` / `previous` / `mute` | Standard media playback virtual keys. |
| `screenshot` | `operation`: `capture` (+optional `region`) | Captures and saves desktop screenshots to `screenshots/`. |
| `ocr` | `operation`: `read_screen` / `read_region` | Optical character recognition (requires Tesseract). |

---

## Holographic Voice HUD

JARVIS includes a floating desktop HUD featuring a Next.js/Three.js interactive particle sphere.

### Running the Voice Client
```powershell
.venv\Scripts\pip install -r requirements-voice.txt
.venv\Scripts\python -m voice.main
```

### Voice Interaction Features
- **Wake Word**: Offline detection of *"Hey Jarvis"* via `openWakeWord`.
- **Speech Recognition**: Local Whisper transcription (`faster-whisper`) with automated speech-to-text phonetic repair.
- **Speech Synthesis**: Ultra-natural Edge Neural TTS / Gemini TTS with natural humanized punctuation pauses.
- **Real-Time Voice Barge-In**: Background microphone monitor during playback; speaking immediately cuts off audio playback within 50ms and transitions directly to recording.
- **Continuous Conversation**: Stays awake for 45 seconds after wake-up so you don't have to repeat *"Hey Jarvis"* for follow-up queries.
- **Voice Control & Standby**:
  - Say *"go to sleep"*, *"stand by"*, *"dismissed"*, or *"goodbye"* to enter standby mode.
  - Say *"Jarvis terminate yourself"*, *"shutdown jarvis"*, or *"exit"* to close the application and stop all background processes cleanly.


### Bilingual Auto-Switch & Humanized Voice (English, Hinglish & Urdu)
- **Seamless Multilingual Listening**: Multilingual Whisper (`faster-whisper`) automatically transcribes and understands English, Urdu Nastaliq, Roman Urdu, and Hinglish with zero manual language switching.
- **Dynamic Multi-Engine Speech Synthesis**: Intelligently auto-switches TTS voices in real-time:
  - **English**: Deep cinematic tone via `en-US-ChristopherNeural` (`-4Hz`, `-2%`).
  - **Hinglish / Roman Urdu**: Natural, in-flow humanized conversational delivery via Microsoft `hi-IN-MadhurNeural` (`-2Hz`, `-3%`).
  - **Nastaliq Urdu Script**: Cultured Pakistani baritone delivery via `ur-PK-AsadNeural` (`-2Hz`, `-4%`).
- **Clean Hinglish Text & Natural Flow**:
  - **Hinglish Script Output**: In Urdu mode, JARVIS writes in natural Hinglish / Roman Urdu (Latin alphabet) rather than Arabic script, ensuring clean display on terminal/HUD.
  - **Acoustic Breath Pauses**: Converts commas and clause transitions into acoustic breathing pauses (`... `), giving the neural model natural vocal decay and conversational cadence instead of flat, monotone rush.
  - **Warm Conversational Pitch**: Tuned to `-2Hz` pitch and `-3%` tempo to remove metallic synthesizer resonance and provide a rich, relaxed butler cadence.
- **Conversational Language Mirroring**: Speaks to Sir Abdullah in whichever language he addresses the assistant in:
  - English: *"Positive sir, Google Chrome has been launched."*
  - Hinglish / Roman Urdu: *"Jee Sir Abdullah, Google Chrome khol diya hai. Farmaiye, aur kya khidmat karoon?"*
- **0ms Bilingual Fast-Paths**: Instant zero-latency responses for greetings (*"kya haal hai"*, *"kaise ho"*), time/date (*"kya time hai"*, *"aaj kya tareekh hai"*), volume controls (*"awaz barhao"*, *"awaz kam karo"*, *"awaz band karo"*), and maintenance (*"recycle bin saaf karo"*).
- **Clean Zero-Beep Audio**: Silent, professional voice UX without distracting speech-start or speech-end beeps.
- **Authentic Pakistani Neural Voice**: Uses `ur-PK-AsadNeural` with behind-the-scenes Nastaliq phonetic transliteration for 100% native pronunciation and emotional inflection, while preserving clean Latin Roman Urdu / Hinglish on screen.

### Network, IP & Hardware Addressing Engine
- **Local Private IPv4**: Instant lookup via active network routing socket (`ipconfig`).
- **Public WAN IP**: External discovery via secure routing endpoints (`https://api.ipify.org`, `ifconfig.me`).
- **Physical Hardware MAC Address**: Automatically discovers the physical adapter's MAC address (e.g. Ethernet `FC-AA-14-E0-E9-4D`) while cleanly filtering out virtual adapters (VMware, VirtualBox, vEthernet).
- **Default Gateway**: Queries and reports the active network gateway IP (`192.168.1.1`).
- **Methodology & Command Explanations**: When asked *how* it finds your IP or MAC address or what commands are used (*"how do you find my public IP"*, *"what commands you use to find the IP address"*), JARVIS explains the exact diagnostic process and Windows CLI/PowerShell commands (`ipconfig`, `curl ifconfig.me`, `getmac /v`) instead of merely repeating the address value.

### Multimodal Screen Perception & Vision QA (Gemini VLM)
- **Visual Desktop QA**: Ask *"Jarvis, what is on my screen?"*, *"Describe my screen"*, or *"What do you see?"* for an instant, natural summary of active windows and visual content.
- **Smart Error Debugger**: Ask *"Jarvis, explain this error"* — JARVIS scans the screen for error dialogs, red terminal stack traces, or exception popups, identifies the root cause, and provides a direct fix.
- **Pure-Software Text Extraction**: Transcribe readable text directly from the screen via Gemini Vision without requiring local Tesseract binaries.
- **Ultra-Fast Path**: Regex triggers bypass conversational LLM overhead, capturing and analyzing the screen immediately.

### Multi-Step Macro Orchestrator & Workflow Automation
- **Built-in Workflows**:
  - `dev_workspace`: *"Jarvis, prepare dev workspace"* launches VS Code, Terminal, GitHub, and sets audio volume to 30%.
  - `goodnight_routine`: *"Goodnight routine"* pauses media playback, sets volume to 0%, minimizes all windows, and dims screen brightness.
  - `meeting_mode`: *"Meeting mode"* silences background media, adjusts conversational volume, and cleans up window clutter.
  - `gaming_mode`: *"Gaming mode"* maximizes display brightness and boosts gaming audio.
  - `morning_briefing`: *"Morning routine"* sets volume, reads top technology news, and reports battery/network status.
- **Custom User Macros**: Create, save, and delete custom chained desktop sequences saved persistently in `database/workflows.json`.

### Ambient Context, Focus / DND & Quiet Hours
- **Focus & Do-Not-Disturb Mode**: Say *"Jarvis, enter focus mode on machine learning"* to activate focus tracking and silence non-critical background notifications. Ask *"How long have I been focusing?"* for live session duration reports.
- **Intelligent Alert Suppression**: Proactive background alerts (RAM/disk warnings) are automatically suppressed during active focus sessions and quiet hours, while critical safety alerts (e.g. low battery reserve) always break through.
- **Windows User Presence & Idle Detection**: Queries native `GetLastInputInfo` (0ms overhead) to classify state as *active* (<1 min), *idle* (1–5 min), or *away* (>5 min).
- **Quiet Hours**: Automatically enforces nighttime quiet periods (default: 23:00 to 07:00) with configurable start/end hours.

---

### Multimodal HCI, Live Camera QA, Spatial AR Game & Air Draw (`vision_cam/`)
- **Gemini Live API Real-Time Voice & Vision**: Bidirectional WebSocket `20ms` non-blocking 16kHz PCM audio + 1 FPS camera streaming (`voice/live_session.py`) with `Orus` voice, `thinking_budget=0`, `350ms` high-sensitivity VAD, 24kHz low-latency playback, `[Latency]` timing logs, native tool calling across all 58 tools, and echo-gated barge-in interruption (with automatic fallback to local Whisper + Edge-TTS).
- **Zero-Buffer Phone Camera & Webcam Support (`vision_cam/capture.py`, `vision_cam/camera_probe.py`)**: Works with local webcams or Android phones over USB Debugging (`adb forward tcp:4747 tcp:4747` via DroidCam) using a zero-buffer HTTP MJPEG reader, studio brightness enhancement, and configurable mirroring (`JARVIS_CAMERA_MIRROR`).
- **Full-Res Camera Object QA (`actions/vision.py`)**: Asking *"Jarvis, what is this?"* while the camera is active routes directly to the full-resolution live camera frame instead of a desktop screenshot.
- **Hand Gestures, Movements & 2-Hand 3D Pointing (`vision_cam/gestures.py`)**: MediaPipe `HandLandmarker` (up to 2 hands) with 3D landmark distances recognizing `OPEN_PALM`, `FIST`, `POINTING` (with ray + target reticle), `PINCH`, `OK`, `THUMBS_UP`, `THUMBS_DOWN`, `PEACE`, `ROCK`, `CALL_ME`, plus `SWIPE_LEFT/RIGHT/UP/DOWN` and `WAVE`.
- **Air Draw Mode (`voice/web/components/AirDraw.tsx`)**: Full-screen AR air canvas powered by a 40Hz `/vision.status` stream, One-Euro adaptive jitter filtering, Chaikin spline smoothing, 1- or 2-hand `1-FINGER` / `PINCH` drawing, `NEON` / `RAINBOW` / `MARKER` brushes, `FREEHAND` / `LINE` / `RECT` / `CIRCLE` shapes, `MIRROR` toggle, `UNDO` / `CLEAR`, and `SAVE PNG` export.
- **Eye Gaze & Facial Expressions (`vision_cam/face_eye.py`)**: MediaPipe `FaceLandmarker` tracking iris gaze (`CENTER`, `LEFT`, `RIGHT`, `UP`, `DOWN`, dwell time) and expressions (`NEUTRAL`, `HAPPY`, `SAD`, `CRYING`, `ANGRY`, `SURPRISED`, `CONFUSED`, `TIRED`, `WINK_LEFT/RIGHT`).
- **Spatial AR Room Game (`vision_cam/ar_scanner.py`, `voice/web/components/ARGame.tsx`)**: Scans the physical room via your camera to map open spawn zones and obstacles, then lets you aim and shoot AR targets using hand pointing + pinch/fist gestures or mouse clicks over the live `/vision.mjpeg` feed.
- **Live HUD Camera Panel (`voice/web/`, `voice/ui.py`)**: Streams live MJPEG over `/vision.mjpeg` into an expandable corner/HD widget with `CAM`, `HANDS`, `FACE/EYE`, `TRACING`, `MIRROR`, and `ACTIONS` toggles (with `ACTIONS` off by default to prevent accidental media triggers).

### Playwright Browser Engine, Workspace Automation, Drive/Network Suite & SQLite Memory
- **Playwright Browser Engine (`browser_engine/`, `actions/browser_auto.py`)**: Isolated persistent Edge/Chrome automation with DOM & accessibility-tree inspection, form filling, downloads/uploads, tab control, failure screenshots, untrusted webpage framing (`[UNTRUSTED_WEBPAGE_DATA]`), and 4-tier `LOW/MEDIUM/HIGH/CRITICAL` approval gates. Includes a stateful **Speedtest.net** runner (`speedtest_control`: `start` / `status` / `result` / `cancel`) and a live 3D HUD **Browser Status Badge** (`GET /browser/status`, `POST /browser/cancel`).
- **Workspace & Desktop Operator (`actions/window_workspace.py`, `actions/gui_operator.py`)**: Named window control (`focus`, `close`, `minimize`, `maximize`, `snap_left`, `snap_right`), multi-window layouts (`side_by_side`, `tile`, `swap_sides`, `undo`), browser tab switching/closing, Gmail compose drafts, real Windows Desktop `create_folder`/`open_folder` (Registry-resolved, OneDrive-safe), and zero-quota local Tesseract OCR word clicking (`click_ui_element`).
- **Drive, Cleanup & Networking Suite (`actions/sys_admin.py`)**: Fast iterative `os.scandir()` folder-size scanning (`drive_top_items`), drive overview & health, temp cleanup preview & cleaner, listening ports, adapters, ARP/routing tables, DNS flush, ping, and traceroute.
- **Persistent Local SQLite Memory (`memory_store.py`)**: Zero-latency local database stored at `~/.jarvis/memory.db` keeping searchable facts/preferences and the last `500` conversation turns (automatically blocks secrets like passwords, OTPs, tokens, and API keys).
- **Live API Voice Upgrades (`voice/live_session.py`)**: IPv4-preferred handshake (fixes slow IPv6 timeouts), automatic reconnect on transient `1011` drops, streaming WSOLA pitch-preserving live mid-sentence speed control, and async multilingual turn transcription (Arabic Tashkeel, Urdu, Roman Hinglish, English).

---

## Architecture

![JARVIS Multimodal Architecture](docs/architecture.png)

```text
app.py                  Flask HTTP API (/chat, /execute, /dashboard) with origin & token guard
agent.py                Gemini AI Agent with 58 native function-calling tools & 0ms fast-paths
dispatcher.py           Central router, request validator, and latency logger
config.py               Configuration, paths, environment variables
actions/                18 action domain handlers (context, macro, vision, command, apps, etc.)
commands/               Windows Command Master reference knowledge base (492 commands) & safety engine
scanner/                Windows filesystem, Start Menu, Registry, and Store app scanner
search/                 RapidFuzz indexing over installed applications
vision_cam/             Isolated Multimodal HCI & AR Scanner (capture, probe, gestures, face_eye, fusion, ar_scanner, runtime)
voice/                  Voice client: Gemini Live API, wake word, Whisper STT, TTS, and pywebview HUD
  web/                  Next.js 16 + Three.js holographic orb, Vision Cam HUD, AR Game & Air Draw
tests/                  Pytest suite (202 automated unit and integration tests)
```

---

## Automated Tests

Run the full automated test suite:

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest tests/ -q
```

```text
======================= 202 passed, 1 warning in 24.04s =======================
```

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](LICENSE) file for details.
Copyright (C) 2026 Abdullah.
