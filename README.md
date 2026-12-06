# DeskAI

DeskAI is a **local-first desktop intelligence daemon** that continuously observes your active desktop context on X11 and exposes it to both a lightweight CLI (`deskai`) and an OpenAI/Ollama-compatible local HTTP bridge for on-screen overlays such as [Definer](https://github.com/lumetrium/definer).

It runs fully **offline** by default using **local LLMs through Ollama** (`phi3:mini`), with automatic online routing to **Gemini / OpenAI** when configured and connected, and is designed as a background `systemd` user service rather than a heavy standalone GUI app.

---

## Table of Contents
- [Overview](#overview)
- [Why DeskAI?](#why-deskai)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Core Concepts](#core-concepts)
- [Installation](#installation)
- [Commands & CLI Usage](#commands--cli-usage)
- [Definer Desktop Integration](#definer-desktop-integration)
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

DeskAI runs as a **user-level daemon** that:
- Tracks your active non-overlay desktop window (`window_id`, `window_title`, workspace context, and visible OCR text)
- Skips redundant OCR on static screens using lightweight `64×64` frame-change detection
- Routes intents from the `deskai` CLI over a UNIX domain socket
- Serves a local OpenAI-compatible and Ollama-discoverable streaming HTTP bridge (`http://127.0.0.1:8765`) for [Definer](https://github.com/lumetrium/definer) and other clients
- Automatically saves context-aware Markdown study notes organized by document name (`~/DeskAI_Notes/`)
- Automatically starts on login via `systemd`

---

## Why DeskAI?

Most AI assistants:
- Depend exclusively on cloud APIs
- Have no awareness of the PDF, code editor, or terminal currently on your screen
- Require switching windows to copy-paste terms into a browser

DeskAI + [Definer](https://github.com/lumetrium/definer) keeps everything on-screen:
- Highlight any term in a PDF, editor, or browser (no window switching)
- Definer displays the floating popup, follow-up chat, and built-in reader UI
- DeskAI injects the surrounding page/window OCR context behind the scenes and streams the answer from local Ollama or cloud APIs

---

## What This Project Demonstrates

- Design of long-running user-level Linux daemons (`systemd --user`)
- Dual IPC: UNIX domain sockets for CLI streaming + `ThreadingHTTPServer` SSE bridge for GUI clients
- In-memory X11 window capture (`python-xlib` + NumPy/OpenCV) with zero temporary disk writes
- Frame-change diffing (`64×64` grayscale fingerprinting) to skip redundant Tesseract OCR subprocesses
- On-device PyTorch + SentenceTransformers context classification with streak-based hysteresis
- Local-first inference with automatic online/offline routing and Markdown note persistence

---

## Architecture

DeskAI decouples long-running desktop perception state from short-lived CLI commands and on-screen popup queries:

```text
  User CLI (`deskai`)                  On-Screen Overlay (Definer / HTTP Clients)
          |                                              |
          | UNIX socket                                  | HTTP + SSE (127.0.0.1:8765)
          v                                              v
   +------------------------------------------------------------+
   |                     DeskAI Daemon (main.py)                |
   |                                                            |
   |  Perception Loop (2s)         GlobalState + InternetState  |
   |   ├─ X11 window & frame        ├─ Active window title/ID   |
   |   ├─ Definer overlay filter    ├─ Visible OCR text (3000c) |
   |   ├─ 64x64 frame-diff skip     ├─ ScreenContext + streak   |
   |   └─ Tesseract + PyTorch       └─ Online/offline status    |
   +------------------------------------------------------------+
            |                               |                |
            v                               v                v
   Local LLM (Ollama)            Cloud APIs (Optional)   ~/DeskAI_Notes/
   phi3:mini (keep_alive=30m)     Gemini / OpenAI        <document>.md
```

### Runtime Flow

1. `systemd` starts `deskai.service` on login (spawning `ollama serve` if not already running).
2. Perception thread captures the window under the cursor (ignoring Definer's search/options overlays), skips unchanged frames, runs Tesseract OCR on changes, and classifies workspace context (`pdf`, `code_editor`, `terminal`, `browser`, `unknown`).
3. Internet watcher thread probes connectivity every 2 seconds.
4. Both the UNIX socket server (`~/.local/share/deskai/deskai.sock`) and HTTP bridge (`http://127.0.0.1:8765`) serve concurrent requests.
5. Responses stream token-by-token from local Ollama or configured cloud APIs; `deskai-study` queries also append structured Markdown notes to `~/DeskAI_Notes/`.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| Language | Python 3.10+ (tested on 3.10–3.12) |
| OS / Display | Linux (X11 via `python-xlib`) |
| OCR | Tesseract (`pytesseract`) + OpenCV `64×64` frame-diff filtering |
| ML / Embeddings | PyTorch (CPU-only wheel in `install.sh`), `all-MiniLM-L6-v2` (SentenceTransformers) |
| LLM (Offline) | Ollama (`phi3:mini`, `keep_alive=30m`, `num_ctx=2048`) |
| LLM (Online, optional) | Google Gemini (`google-genai` fallback cascade) / OpenAI (`openai`) |
| IPC / Bridge | UNIX domain sockets + Python stdlib `ThreadingHTTPServer` (OpenAI SSE & Ollama `/api/tags`) |
| On-Screen Overlay Client | [Definer](https://github.com/lumetrium/definer) (X11 popup, PDF/EPUB reader, PaddleOCR overlay) |
| Service Manager | `systemd` (user service) |

---

## Core Concepts

### Daemon State & Perception
A thread-safe `GlobalState` ([state.py](state.py)) tracks:
- `context` (`ScreenContext` label + confidence, smoothed by streak hysteresis)
- `text` (up to `3000` characters of visible OCR text)
- `window_id`, `window_title`, and `last_capture_time`
- `last_text_hash` (avoids re-running PyTorch classification on identical text)

To keep context accurate when using an on-screen popup:
- **Overlay Filtering ([daemon/window_filter.py](daemon/window_filter.py)):** DeskAI ignores Definer's popup and settings windows (`Definer · Search`, `Definer · Options`, `Definer`) so context stays locked to the underlying PDF/IDE/terminal, while still capturing `Definer · Reader`.
- **Frame-Change Detection ([daemon/frame_diff.py](daemon/frame_diff.py)):** Downsamples each captured frame to `64×64` grayscale and skips `pytesseract` + ML inference when mean pixel change is `< 1.5`.

### Automatic Study Notes
When using the `deskai-study` virtual model, [notes/study_notes.py](notes/study_notes.py) dynamically extracts the document name from the active window title (supporting `.pdf`, `.epub`, and `.xopp` titles across Xournal++, Evince, Okular, Zathura, Chrome, Firefox, VS Code, and Definer Reader) and appends formatted Markdown entries to `~/DeskAI_Notes/<document_name>.md`.

### Privacy (Local-First)
By default, DeskAI runs 100% locally:
- No telemetry or background analytics
- No external HTTP calls in offline mode
- If an online LLM key (Gemini / OpenAI) is configured in `llm_providers.csv` (or environment variables), only the active prompt + captured OCR context is sent when online.

---

## Installation

### Requirements
- Linux with X11
- Python 3.10+
- `systemd` user sessions
- `tesseract-ocr`, `curl`, `git-lfs`

### Install

```bash
git clone https://github.com/ChaitanyaParate/Deskai.git
cd Deskai
chmod +x install.sh
./install.sh
```

### What `install.sh` Does

- Syncs runtime files to `~/.local/share/deskai/` (excluding `.git`, `venv`, `all-MiniLM-L6-v2`, `confi.txt`, and existing `llm_providers.csv` so reinstalls preserve API keys and stay compact)
- Shallow-clones `sentence-transformers/all-MiniLM-L6-v2` (and strips its `.git` LFS cache)
- Creates `./venv/` and installs **CPU-only PyTorch** (`--index-url https://download.pytorch.org/whl/cpu`) plus `requirements.txt` dependencies
- Prompts for optional Google Gemini / OpenAI API keys (`llm_providers.csv`)
- Installs Ollama if missing, starts `ollama serve`, and pulls `phi3:mini`
- Installs and enables `deskai.service` and `ollama.service` in `~/.config/systemd/user/`
- Installs the `deskai` CLI wrapper into `~/.local/bin/deskai`

---

## Commands & CLI Usage

### `deskai read`
Prints the current tracked value, workspace context label, and active window title.

### Run a Task
```bash
deskai stream summarize
deskai stream explain_error
```

> **Note:** `deskai stream search` opens a browser search query rather than streaming LLM tokens.

### Check Service & Logs
```bash
systemctl --user status deskai
systemctl --user restart deskai
systemctl --user stop deskai
journalctl --user -u deskai -f
```

---

## Definer Desktop Integration

DeskAI pairs directly with **[Definer](https://github.com/lumetrium/definer)** by exposing an OpenAI-compatible and Ollama-discoverable streaming HTTP bridge at `http://127.0.0.1:8765` (with CORS enabled).

### Supported HTTP Endpoints
- `GET /health` — daemon health, internet flag, virtual models, and latest context snapshot
- `GET /api/tags` — Ollama-format model list for automatic model discovery
- `GET /v1/models` — OpenAI-format model list
- `POST /v1/chat/completions` — streaming (`text/event-stream`) and non-streaming completions with automatic desktop context injection

Verify the bridge is running:
```bash
curl -s http://127.0.0.1:8765/health
```

### Setup in Definer
1. Open **Definer Options → Sources → AI → GENERAL** (or expand a specific prompt under **PROMPTS** such as **Explainer**).
2. Configure:
   - **Provider (Recommended):** `Ollama`
   - **API Host:** `http://127.0.0.1:8765`
   - **API Key:** *(not required)*
   - **Model:** choose one of the DeskAI virtual models below
   - *(Alternative: Provider `Custom`, Endpoint `http://127.0.0.1:8765/v1`, API Key `deskai`.)*

### Virtual Models

| Model ID | Behavior |
| :--- | :--- |
| `deskai-context` | Explains the highlighted term or follow-up question using the active non-Definer window title, workspace class, and visible OCR text; automatically routes online (Gemini/OpenAI) or offline (Ollama). |
| `deskai-study` | Structured study definition + intuition + contextual tie-in, and automatically appends Markdown notes to `~/DeskAI_Notes/<document_name>.md`. |
| `deskai-debug` | Debugging assistant tailored for highlighted tracebacks or code snippets using visible terminal/editor context. |
| `deskai-offline` | Forces local Ollama (`phi3:mini`) inference with active desktop context even when online. |

---

## Configuration & Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `DESKAI_HTTP_HOST` | `127.0.0.1` | Bind host for the HTTP bridge |
| `DESKAI_HTTP_PORT` | `8765` | Bind port for the HTTP bridge |
| `DESKAI_NOTES_DIR` | `~/DeskAI_Notes` | Output directory for `deskai-study` Markdown notes |
| `DESKAI_OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps `phi3:mini` loaded in memory/VRAM |
| `DESKAI_OLLAMA_NUM_CTX` | `2048` | Ollama context window size |
| `GEMINI_API_KEY` | *(from `llm_providers.csv`)* | Fallback Gemini API key if not set in CSV |
| `OPENAI_API_KEY` | *(from `llm_providers.csv`)* | Fallback OpenAI API key if not set in CSV |

---

## Services & Startup

DeskAI installs user services in `~/.config/systemd/user/`:
- `deskai.service`
- `ollama.service`

`deskai.service` is enabled automatically and starts on login.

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
- `systemd` handles automatic restart on failure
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
│   ├── frame_diff.py              # 64x64 grayscale frame-change detection
│   ├── http_bridge.py             # OpenAI/Ollama-compatible SSE HTTP bridge
│   ├── internet_check.py          # Periodic connectivity probe
│   ├── loop.py                    # Main X11 -> OCR -> Context perception loop
│   └── window_filter.py           # Filters Definer popup/options overlays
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
│   ├── local.py                   # Ollama streaming client (keep_alive + num_ctx)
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
├── tools/                         # Tests & development utilities
│   ├── data_generator.py
│   ├── dataset_test.py
│   ├── debug_capture.py
│   ├── infer_test.py
│   ├── req.py
│   └── test_http_bridge.py
│
├── deskai.sh                      # CLI wrapper
├── install.sh                     # Installer
├── deskai.service                 # systemd user service
├── ollama.service                 # systemd user service
├── future_plan.md                 # C++17/20 & ROS2 migration roadmap
└── requirements.txt
```

---

## Known Limitations

- Linux systems using X11 only (Wayland screen capture is not yet implemented)
- Requires `systemd` user sessions for background service management
- Local LLM latency depends on hardware (first cold-load of `phi3:mini` takes longer before staying warm)
- Continuous OCR still runs every 2s when the window under cursor is actively animating/scrolling (on-demand-only OCR is planned)

---

## Future Work

- Native C++17/20 migration (`libtesseract`, `Xlib`/`XCB`, ONNX/LibTorch, `epoll` UDS server) as detailed in [future_plan.md](future_plan.md)
- Optional on-demand-only OCR mode triggered strictly by incoming HTTP/CLI queries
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
