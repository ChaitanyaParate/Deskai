# DeskAI

DeskAI is a **self-sufficient, local-first desktop intelligence system** for Linux (X11). It pairs a background desktop perception daemon (`deskai.service`) with a lightweight native **PyQt5** floating popup & region-snip overlay (`deskai-overlay.service`, ~40 MB RAM), a fast CLI (`deskai`), and a local OpenAI/Ollama-compatible HTTP bridge (`http://127.0.0.1:8765`).

It runs fully **offline** by default using **local LLMs through Ollama** (`qwen2.5:3b`), with automatic online routing to **Gemini / OpenAI** when configured and connected.

---

## Demo

https://github.com/user-attachments/assets/cab12ec2-8d8d-494d-8067-d2e57aad13ce

---

## Table of Contents
- [Demo](#demo)
- [Overview](#overview)
- [Why DeskAI?](#why-deskai)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Core Concepts](#core-concepts)
- [Installation](#installation)
- [Native On-Screen Overlay & Region Snip](#native-on-screen-overlay--region-snip)
- [Commands & CLI Usage](#commands--cli-usage)
- [Local HTTP Bridge API](#local-http-bridge-api)
- [Configuration & Environment Variables](#configuration--environment-variables)
- [Services & Startup](#services--startup)
- [Testing](#testing)
- [Error Handling Philosophy](#error-handling-philosophy)
- [Project Structure](#project-structure)
- [Known Limitations](#known-limitations)
- [Future Work](#future-work)
- [License](#license)

---

## Overview

DeskAI runs as two lightweight user-level `systemd` services:
- **`deskai.service`** — tracks your active non-overlay desktop window (`window_id`, `window_title`, workspace context, and visible OCR text), skips redundant OCR on static screens using `64×64` frame-change detection, routes intents via UNIX socket & HTTP SSE, and saves Markdown study notes (`~/DeskAI_Notes/`).
- **`deskai-overlay.service`** — keeps a persistent hidden **PyQt5** popup & frozen-screen region snip overlay ready in the background (`overlay.sock`) for instant `< 20 ms` wakeups via global hotkeys (`Alt+D` / `Ctrl+T`) and a system tray menu.

---

## Why DeskAI?

Most AI assistants:
- Depend exclusively on cloud APIs
- Have no awareness of the PDF, Xournal++ notes, code editor, or terminal currently on your screen
- Require switching windows to copy-paste terms into a browser

DeskAI keeps your entire study and debugging workflow on-screen:
- Highlight any term (`Alt+D`) or drag a box over equations/scanned PDFs (`Ctrl+T`) without leaving your document
- Streams plain-English Markdown bullet explanations (with zero raw LaTeX) directly next to your cursor
- Automatically injects surrounding page/window OCR context so explanations match the exact textbook, paper, or error on screen

---

## What This Project Demonstrates

- Design of long-running user-level Linux daemons (`systemd --user` on `graphical-session.target`)
- Multi-channel IPC: UNIX domain sockets (`deskai.sock`, `overlay.sock`) + `ThreadingHTTPServer` SSE bridge
- In-memory X11 window capture (`python-xlib` + NumPy/OpenCV) with zero temporary disk writes
- Frame-change diffing (`64×64` grayscale fingerprinting) to skip redundant Tesseract OCR subprocesses
- On-device PyTorch + SentenceTransformers context classification with streak-based hysteresis
- Lightweight native `PyQt5` floating HUD + frozen-screen rubber-band OCR snip (~40 MB RAM)
- Local-first inference with automatic online/offline routing and dynamic Markdown note persistence

---

## Architecture

DeskAI decouples long-running desktop perception state from short-lived CLI commands and on-screen popup queries:

```text
  Native PyQt5 Overlay            deskai CLI           OpenAI-Compat Clients
  (Alt+D / Ctrl+T)                                     (Local HTTP / SSE)
         |                             |                          |
         | overlay.sock                | deskai.sock              | HTTP + SSE
         | + HTTP SSE (127.0.0.1:8765) | (UNIX socket)            | (127.0.0.1:8765)
         +-----------------------------+--------------------------+
                                       |
                                       v
   +------------------------------------------------------------+
   |                     DeskAI Daemon (main.py)                |
   |                                                            |
   |  Perception Loop (2s)         GlobalState + InternetState  |
   |   ├─ X11 window & frame        ├─ Active window title/ID   |
   |   ├─ Overlay window filter     ├─ Visible OCR text (3000c) |
   |   ├─ 64x64 frame-diff skip     ├─ ScreenContext + streak   |
   |   └─ Tesseract + PyTorch       └─ Online/offline status    |
   +------------------------------------------------------------+
            |                               |                |
            v                               v                v
   Local LLM (Ollama)            Cloud APIs (Optional)   ~/DeskAI_Notes/
   qwen2.5:3b (keep_alive=30m)    Gemini / OpenAI        <document>.md
```

### Runtime Flow

1. `systemd` starts `deskai.service` and `deskai-overlay.service` with `graphical-session.target` on login.
2. The perception thread captures the window under the cursor (ignoring DeskAI's own lookup/snip overlays), skips unchanged frames, runs Tesseract OCR on changes, and classifies workspace context (`pdf`, `code_editor`, `terminal`, `browser`, `unknown`).
3. The internet watcher thread probes connectivity every 2 seconds.
4. `Alt+D` (`deskai popup`) or `Ctrl+T` (`deskai snip`) signals `overlay.sock`, waking the persistent `PyQt5` popup immediately and streaming SSE tokens from `http://127.0.0.1:8765/v1/chat/completions`.
5. Responses stream token-by-token from local Ollama (`qwen2.5:3b`) or configured cloud APIs; `deskai-study` or clicking **Save** writes structured Markdown notes to `~/DeskAI_Notes/`.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| Language | Python 3.10+ (tested on 3.10–3.12) |
| OS / Display | Linux (X11 via `python-xlib`, `xsel`) |
| Native Overlay UI | `PyQt5` (system Python — frameless Markdown HUD, frozen-screen snip, system tray) |
| Hotkeys | GNOME custom keybindings (`gsettings` via `tools/setup_hotkeys.sh`) |
| OCR | Tesseract (`pytesseract` + CLI snip OCR) + OpenCV `64×64` frame-diff filtering |
| ML / Embeddings | PyTorch (CPU-only wheel in `install.sh`), `all-MiniLM-L6-v2` (SentenceTransformers) |
| LLM (Offline) | Ollama (`qwen2.5:3b`, `keep_alive=30m`, `num_ctx=2048`) |
| LLM (Online, optional) | Google Gemini (`google-genai` fallback cascade) / OpenAI (`openai`) |
| IPC / Bridge | UNIX domain sockets + Python stdlib `ThreadingHTTPServer` (OpenAI SSE & Ollama `/api/tags`) |
| Service Manager | `systemd` (user services) |

---

## Core Concepts

### Daemon State & Perception
A thread-safe `GlobalState` ([state.py](state.py)) tracks:
- `context` (`ScreenContext` label + confidence, smoothed by streak hysteresis)
- `text` (up to `3000` characters of visible OCR text)
- `window_id`, `window_title`, and `last_capture_time`
- `last_text_hash` (avoids re-running PyTorch classification on identical text)

To keep context accurate when using an on-screen popup:
- **Overlay Filtering ([daemon/window_filter.py](daemon/window_filter.py)):** DeskAI ignores its own overlay windows (`DeskAI · Lookup`, `DeskAI · Snip`) so context stays locked to the underlying PDF/IDE/terminal.
- **Frame-Change Detection ([daemon/frame_diff.py](daemon/frame_diff.py)):** Downsamples each captured frame to `64×64` grayscale and skips `pytesseract` + ML inference when mean pixel change is `< 1.5`.

### Automatic Study Notes
When using `deskai-study` or clicking **Save** in the popup, [notes/study_notes.py](notes/study_notes.py) dynamically extracts the document name from the active window title (supporting `.pdf`, `.epub`, and `.xopp` titles across Xournal++, Evince, Okular, Zathura, Chrome, Firefox, and VS Code) and appends formatted Markdown entries to `~/DeskAI_Notes/<document_name>.md`.

### Privacy (Local-First)
By default, DeskAI runs 100% locally:
- No telemetry or background analytics
- No external HTTP calls in offline mode
- If an online LLM key (Gemini / OpenAI) is configured in `llm_providers.csv` (or environment variables), only the active prompt + captured OCR context is sent when online.

---

## Installation

### Requirements
- Linux with X11 (GNOME for automatic hotkey setup)
- Python 3.10+ (with `python3-pyqt5` on system Python for the overlay)
- `systemd` user sessions
- `tesseract-ocr`, `xsel`, `curl`, `git-lfs`

### Install

```bash
git clone https://github.com/ChaitanyaParate/Deskai.git
cd Deskai
chmod +x install.sh
./install.sh
```

### What `install.sh` Does

- Syncs runtime files to `~/.local/share/deskai/` (excluding `.git`, `venv`, `all-MiniLM-L6-v2`, `confi.txt`, and existing `llm_providers.csv` so reinstalls preserve API keys and stay compact)
- Automatically installs required system packages via `apt-get` (`git-lfs`, `tesseract-ocr`, `xsel`, `python3-pyqt5`, `python3-venv`, `libnotify-bin`, `curl`)
- Shallow-clones `sentence-transformers/all-MiniLM-L6-v2` (and strips its `.git` LFS cache)
- Creates `./venv/` and installs **CPU-only PyTorch** (`--index-url https://download.pytorch.org/whl/cpu`) plus `requirements.txt` dependencies
- Prompts for optional Google Gemini / OpenAI API keys (`llm_providers.csv`)
- Installs Ollama if missing, starts `ollama serve`, and pulls `qwen2.5:3b`
- Installs and enables `deskai.service`, `deskai-overlay.service`, and `ollama.service` in `~/.config/systemd/user/`
- Installs the `deskai` CLI wrapper into `~/.local/bin/deskai`
- Registers GNOME hotkeys (`Alt+D`, `Ctrl+T`, `Alt+Shift+E`) via `tools/setup_hotkeys.sh` when `gsettings` is available

---

## Native On-Screen Overlay & Region Snip

DeskAI's native `PyQt5` overlay ([overlay/app.py](overlay/app.py)) runs continuously as a lightweight background service (`deskai-overlay.service`) with a `D` tray icon.

### Global Hotkeys & Triggers
- **`Alt+D`** (`deskai popup`): Reads your X11 `PRIMARY` selection (`xsel -o -p`, cleaning PDF soft-hyphens and line-wrap hyphens, falling back to clipboard) and opens the floating popup near the cursor. If nothing is highlighted, opens ready for manual typing.
- **`Ctrl+T`** (`deskai snip`): Freezes the monitor under your cursor for a rubber-band drag selection (works over **Xournal++**, scanned PDFs, equations, and images), runs Tesseract OCR on the cropped box, and pops up the explanation right beneath it.
- **`Alt+Shift+E`** (`deskai toggle`): Completely deactivates DeskAI (stops `deskai.service` + `deskai-overlay.service` and unloads active Ollama models from GPU VRAM) to free CPU, RAM, and GPU — press again anytime to reactivate.
- To register or re-apply GNOME hotkeys manually:
  ```bash
  bash tools/setup_hotkeys.sh
  ```

### Popup Controls & Modes
- **Header Subtitle:** Displays the actual backend model answering your query alongside the tracked workspace and window title (e.g., `qwen2.5:3b · pdf · *Introduction To Robotics...`).
- **Mode Pills:** Switch modes on the fly (`Dict`, `Explain`, `Study+Save`, `ELI5`, `Debug`, `Offline`) — `Dict` checks live Dictionary/Wikipedia first for instant definitions and falls back offline to `qwen2.5:3b`, while explanation modes format answers in plain-English Markdown bullets with no raw LaTeX.
- **Follow-Up Chat:** Ask follow-up questions in the bottom input bar while preserving conversation and page context.
- **Actions:** `Pin` (keep visible on focus loss), `Copy`, `Save` (writes immediately via `POST /v1/notes/save`), and `Esc` / `×` (cancel stream & hide).

---

## Commands & CLI Usage

### Overlay & Lifecycle Commands
```bash
deskai popup      # Lookup highlighted X11 selection in floating overlay
deskai snip       # Drag-select a screen region for OCR + explanation
deskai toggle     # Toggle DeskAI on/off (stops services + frees GPU VRAM)
deskai off        # Completely stop DeskAI and unload Ollama models from GPU
deskai on         # Start deskai.service and deskai-overlay.service
deskai overlay    # Run the PyQt5 overlay daemon directly
```

### Terminal CLI Commands
```bash
deskai read                  # Print tracked value, context label, and window title
deskai stream summarize      # Stream summary of visible window text
deskai stream explain_error  # Stream root cause & fix for visible terminal/editor errors
```

> **Note:** `deskai stream search` opens a browser search query rather than streaming LLM tokens.

### Check Services & Logs
```bash
systemctl --user status deskai deskai-overlay
systemctl --user restart deskai deskai-overlay
journalctl --user -u deskai -f
```

---

## Local HTTP Bridge API

DeskAI exposes an OpenAI-compatible and Ollama-discoverable streaming HTTP bridge at `http://127.0.0.1:8765` (with CORS enabled), powering the native PyQt5 overlay and any local OpenAI/Ollama-compatible client.

### Supported HTTP Endpoints
- `GET /health` — daemon health, `active_model`, `local_model`, `internet` flag, virtual models, and latest context snapshot
- `GET /api/tags` — Ollama-format model list for automatic model discovery
- `GET /v1/models` — OpenAI-format model list
- `POST /v1/chat/completions` — streaming (`text/event-stream`) and blocking completions with automatic desktop context injection and `X-DeskAI-Backend-Model` response header
- `POST /v1/notes/save` — saves a `{term, explanation}` entry to `~/DeskAI_Notes/<document_name>.md`
- `GET /v1/dictionary?q=<term>` — fast online dictionary/Wikipedia lookup returning formatted Markdown

Verify the bridge is running:
```bash
curl -s http://127.0.0.1:8765/health
```

### Virtual Models

| Model ID | Behavior |
| :--- | :--- |
| `deskai-dict` | Fast dictionary lookup (online DictionaryAPI / Wikipedia summary first, transparent fallback to local Ollama offline or for multi-sentence passages). |
| `deskai-context` | Explains the highlighted term or follow-up question in plain English with symbols breakdown and example using active desktop context; automatically routes online (Gemini/OpenAI) or offline (Ollama). |
| `deskai-study` | Structured study revision notes (`In Plain English`, `Key Terms & Symbols`, `Concrete Example`, `Key Takeaway`), and automatically appends notes to `~/DeskAI_Notes/<document_name>.md`. |
| `deskai-eli5` | Zero-jargon beginner explanation with an everyday analogy tied back to the visible passage. |
| `deskai-debug` | Debugging assistant tailored for highlighted tracebacks or code snippets using visible terminal/editor context. |
| `deskai-offline` | Forces local Ollama (`qwen2.5:3b`) inference with active desktop context even when online. |

---

## Configuration & Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `DESKAI_HTTP_HOST` | `127.0.0.1` | Bind host for the HTTP bridge |
| `DESKAI_HTTP_PORT` | `8765` | Bind port for the HTTP bridge |
| `DESKAI_BRIDGE_URL` | `http://127.0.0.1:8765` | HTTP bridge URL used by the PyQt5 overlay |
| `DESKAI_NOTES_DIR` | `~/DeskAI_Notes` | Output directory for saved Markdown study notes |
| `DESKAI_OLLAMA_MODEL` | `qwen2.5:3b` | Local Ollama model name |
| `DESKAI_OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps the local model loaded in memory/VRAM |
| `DESKAI_OLLAMA_NUM_CTX` | `2048` | Ollama context window size |
| `GEMINI_API_KEY` | *(from `llm_providers.csv`)* | Fallback Gemini API key if not set in CSV |
| `OPENAI_API_KEY` | *(from `llm_providers.csv`)* | Fallback OpenAI API key if not set in CSV |

---

## Services & Startup

DeskAI installs user services in `~/.config/systemd/user/`:
- `deskai.service` (`WantedBy=graphical-session.target`)
- `deskai-overlay.service` (`WantedBy=graphical-session.target`)
- `ollama.service` (optional user service; if system-wide `ollama.service` is already active, user `ollama.service` can remain disabled)

Both `deskai.service` and `deskai-overlay.service` start automatically on desktop login once X11 `DISPLAY` and `XAUTHORITY` are ready.

---

## Testing

Run the unit and HTTP bridge integration suite (uses an in-process mock LLM and temporary notes directory):

```bash
python3 -m unittest discover -s tools -p 'test_http_bridge.py' -v
```

---

## Error Handling Philosophy

- `BrokenPipeError` / `ConnectionResetError` are handled cleanly when CLI or HTTP clients disconnect mid-stream
- Daemon perception loop catches transient X11 errors without crashing background tracking
- `systemd` handles automatic restart on failure (`Restart=always`)
- Client lifecycle is fully decoupled from daemon state

---

## Project Structure

```text
deskai/
├── main.py                        # UNIX socket server + thread orchestration
├── client.py                      # Lightweight CLI client
├── state.py                       # Thread-safe GlobalState and InternetState
├── llm_providers.csv              # API key config (genai / openai)
│
├── capture/
│   ├── backend.py                 # Display server detection (X11 / Wayland)
│   ├── screen.py                  # In-memory X11 window frame capture
│   └── windows.py                 # Active window under cursor (ID, title, PID)
│
├── context_model/
│   ├── context_classifier.pt      # Trained PyTorch classifier weights
│   ├── dataset.py
│   ├── infer.py                   # Offline SentenceTransformer + classifier inference
│   ├── model.py
│   ├── train.py
│   └── type.py
│
├── daemon/
│   ├── dictionary.py              # Hybrid DictionaryAPI + Wikipedia summary lookup
│   ├── frame_diff.py              # 64x64 grayscale frame-change detection
│   ├── http_bridge.py             # OpenAI/Ollama-compatible SSE HTTP bridge
│   ├── internet_check.py          # Periodic connectivity probe
│   ├── loop.py                    # Main X11 -> OCR -> Context perception loop
│   └── window_filter.py           # Filters DeskAI popup/snip overlays
│
├── overlay/
│   ├── __init__.py
│   ├── app.py                     # Persistent overlay daemon, overlay.sock, tray icon
│   ├── client_api.py              # Stdlib HTTP/SSE client for the overlay
│   ├── popup.py                   # PyQt5 floating Markdown lookup & follow-up HUD
│   ├── selection.py               # X11 PRIMARY selection + PDF cleanup + snip OCR
│   └── snip.py                    # Frozen-screen rubber-band region selector
│
├── dataset/
│   └── data.json
│
├── intent/
│   ├── router/
│   │   └── router.py
│   └── executor/
│       ├── handlers/
│       │   ├── explain_error.py
│       │   ├── summarize.py
│       │   └── search.py
│       └── executor.py
│
├── llm/
│   ├── factory.py                 # Online/offline provider selection
│   ├── genai_clint.py             # Gemini streaming client with model fallback
│   ├── local.py                   # Ollama streaming client (qwen2.5:3b, keep_alive, num_ctx)
│   └── openai_clint.py            # OpenAI streaming client
│
├── notes/
│   ├── __init__.py
│   └── study_notes.py             # Dynamic document naming & Markdown note writer
│
├── ocr/
│   ├── engine.py
│   ├── postprocess.py
│   └── types.py
│
├── tools/                         # Tests, hotkey setup & development utilities
│   ├── data_generator.py
│   ├── dataset_test.py
│   ├── debug_capture.py
│   ├── infer_test.py
│   ├── req.py
│   ├── setup_hotkeys.sh           # Idempotent GNOME hotkey registration (Alt+D, Ctrl+T, Alt+Shift+E)
│   └── test_http_bridge.py        # Unit & HTTP bridge integration tests
│
├── media/
│   └── deskai_demo.mp4            # Demo video (1.0x speed with hotkey overlays)
│
├── deskai.sh                      # CLI & overlay wrapper
├── install.sh                     # Installer
├── deskai.service                 # systemd user service (daemon)
├── deskai-overlay.service         # systemd user service (PyQt5 overlay)
├── ollama.service                 # systemd user service (Ollama)
├── future_plan.md                 # C++17/20 & ROS2 migration roadmap
└── requirements.txt
```

---

## Known Limitations

- Linux systems using X11 only (Wayland screen capture is not yet implemented)
- Requires `systemd` user sessions for background service management
- Local LLM latency depends on hardware (first cold-load of `qwen2.5:3b` takes longer before staying warm in VRAM)
- Continuous OCR still runs every 2s when the window under cursor is actively animating/scrolling

---

## Future Work

- Native C++17/20 migration (`libtesseract`, `Xlib`/`XCB`, ONNX/LibTorch, `epoll` UDS server) as detailed in [future_plan.md](future_plan.md)
- Optional vision-based region snip (sending cropped diagrams/equations directly to multimodal models)
- Optional on-demand-only background OCR mode for ~0% CPU even on animated windows
- Wayland capture backend support
- Decoupled persistent state / vector memory across sessions

---

## License

MIT License

---

## Author

Chaitanya Parate  
Built as a systems-level project focused on:
- `systemd` and Linux background services
- IPC & streaming LLM inference
- Context-aware desktop intelligence
