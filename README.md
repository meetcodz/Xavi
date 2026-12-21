<p align="center">
  <img src="assets/xavi-banner.png" alt="Xavi — Real-Time AI Meeting Assistant" width="100%" />
</p>

<h1 align="center">Xavi</h1>

<p align="center">
  <strong>Real-time AI meeting assistant with a private glass overlay, local live transcription, context-aware talking points, and persistent meeting notes.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-18181b?style=flat-square" alt="Platform: Windows 10/11" />
  <img src="https://img.shields.io/badge/UI-Electron%20%2B%20React%20%2B%20TypeScript-27272a?style=flat-square" alt="Electron + React + TypeScript" />
  <img src="https://img.shields.io/badge/STT-Local%20faster--whisper-27272a?style=flat-square" alt="Local faster-whisper" />
  <img src="https://img.shields.io/badge/AI-Gemini%20%7C%20Ollama-18181b?style=flat-square" alt="Gemini or Ollama" />
  <img src="https://img.shields.io/badge/Storage-SQLite%20FTS5-3f3f46?style=flat-square" alt="SQLite FTS5" />
</p>

---

## Overview

**Xavi** is a local-first Windows desktop assistant designed for live calls (Zoom, Google Meet, Microsoft Teams). A minimalist, click-through graphite overlay sits quietly above your call—**excluded from screen sharing**—while a local Python sidecar transcribes meeting audio in real time.

When someone asks a question, Xavi streams back **what to say** and a 1-line cue on **how to say it**, tuned for natural spoken delivery. It handles small talk, general conceptual questions, and deep context-grounded questions intelligently, and archives calls into a searchable SQLite vault with structured Markdown summaries and follow-up drafts.

---

## Key Features

### Live Meeting HUD
- **Hidden from Screen Share** — Uses Windows `WDA_EXCLUDEFROMCAPTURE` plus in-process Win32/DWM frame stripping (`koffi`) for a borderless floating overlay excluded from capture and recordings.
- **Click-Through & Focus-Safe** — Mouse input passes straight through to your call when locked, with global hotkeys to unlock, nudge position, hide, trigger replies, or capture your screen.
- **Smooth Streaming & Delivery Cues** — Word-by-word paced output with a concise coaching cue, `Shorter` one-click tightening, Copy, source citations, and adjustable overlay opacity and font size.
- **Multi-Monitor & System Tray** — Choose which display hosts the overlay and manage visibility/lock state directly from the Windows tray.

### Local Audio & Transcription
- **Unlimited Local STT (`faster-whisper`)** — Captures remote audio via Windows WASAPI loopback with optional microphone capture for `You:` vs `Them:` diarization and zero per-minute fees.
- **Clean Signal Pipeline** — Anti-aliased `soxr` resampling to 16 kHz mono, bounded audio queues, locked PortAudio device enumeration, acoustic speaker-bleed echo filtering, live signal meter, and filler suppression.

### Intent-Aware AI Replies
- **Context When Needed, General When Not** — Separates greetings/small talk, general conceptual questions, and project/meeting-specific questions so your pre-meeting brief never hijacks unrelated questions.
- **Flexible Meeting Profiles & Tones** — Switch between *General*, *Standup*, *Tech / PR Review*, *Client / Pitch*, and *Interview* profiles, paired with *Natural*, *Direct*, *Technical*, or *Collaborative* tones.
- **Auto-Reply Control** — Run in *Questions Only*, *Every Turn*, or *Manual Hotkey Only* mode, plus optional screen-aware multimodal replies (`Ctrl + Shift + S`).
- **Cloud or Offline AI** — Stream with **Gemini 2.5 Flash** or run 100% locally with **Ollama** (auto-discovers installed models).

### Pre-Meeting Context & Meeting Vault
- **Drag-and-Drop Context** — Paste agendas or talking points, import `.md` / `.txt` / `.diff` / `.json` / `.yaml` files, or drag files and folders straight from File Explorer. Optional local Git repository and GitHub PR context (via `gh` CLI) are supported as additional sources.
- **Fast Local Indexing** — Batch-indexed into SQLite WAL + FTS5 with line-windowed retrieval and inline source citations.
- **Notes, Summaries & Follow-Ups** — Generates structured Markdown notes (*Key Takeaways*, *Decisions Made*, *Action Items*, *Open Questions*), drafts ready-to-send follow-up messages, searches past calls with FTS5, and exports `.md` files in one click.

### Security & Privacy
- Ephemeral `127.0.0.1:0` sidecar socket with per-launch random WebSocket token (`hmac.compare_digest`) and `Origin` validation.
- OS-encrypted Gemini API key storage via Electron `safeStorage` (`userData/gemini-key.enc`).
- Strict Content Security Policy, navigation/popup lockdown, single-instance lock, and rotating local logs in `%APPDATA%\Xavi\logs\xavi-sidecar.log`.
- Packaging resource allowlist prevents `.env` files, virtualenvs, or local databases from leaking into builds.

---

## Architecture

```mermaid
flowchart LR
    Audio["WASAPI Loopback + Optional Mic"] --> Capture["audio_capture.py · PortAudio + soxr 16kHz"]
    Capture --> STT["stt_engine.py · faster-whisper"]
    STT --> Hub["server.py · FastAPI + Auth WebSocket"]
    Hub <--> DB["storage.py · SQLite WAL + FTS5 Vault"]
    Hub --> Gate["retrieval.py · Intent Gating + Search"]
    Gate --> AI["ai_engine.py · Gemini Flash or Ollama"]
    AI --> Hub
    Hub <--> Electron["Electron Main · koffi WDA/DWM + safeStorage + Tray"]
    Electron <--> Prep["Prep & History Window · React + TS"]
    Electron <--> Overlay["Transparent Glass HUD · Click-Through"]
```

---

## Quick Start

### Prerequisites
- **Windows 10 / 11**
- **Node.js** 18+
- **Python** 3.12+
- A **Google AI Studio API key** *(optional if using local Ollama)*

### Installation

1. **Clone the repository**
   ```powershell
   git clone https://github.com/meetcodz/Xavi.git
   cd Xavi
   ```

2. **Install frontend & Electron dependencies**
   ```powershell
   npm install
   ```

3. **Set up the Python audio & AI sidecar**
   ```powershell
   python -m venv backend\.venv
   backend\.venv\Scripts\pip install -r backend\requirements.txt
   ```

4. **Configure your AI provider**
   - **Recommended:** Launch Xavi, open **Settings**, and paste your Gemini API key (encrypted with Windows `safeStorage`), or switch **Provider** to **Ollama**.
   - **Alternative (`.env`):** Copy `backend/.env.example` to `backend/.env`:
     ```env
     GEMINI_API_KEY=your_ai_studio_api_key_here
     WHISPER_MODEL=base.en
     ```

5. **Run Xavi**
   ```powershell
   npm run dev
   ```

---

## Global Hotkeys

| Shortcut | Action |
| :--- | :--- |
| `Ctrl + Shift + H` | Hide / Show overlay |
| `Ctrl + Shift + L` | Unlock / Lock overlay (drag or type a follow-up) |
| `Ctrl + Shift + Space` | Fast reply from latest transcript |
| `Ctrl + Shift + D` | Context-grounded reply from latest transcript |
| `Ctrl + Shift + S` | Screen-aware reply (captures active display + question) |
| `Ctrl + Shift + R` | Cancel active reply & reset transcript |
| `Ctrl + Shift + Arrow Keys` | Nudge overlay position without unlocking |

---

## Development, Testing & Packaging

```powershell
# Type-check, build renderer, and compile Electron main process
npm run build

# Run offline backend unit & WebSocket security tests (18 tests, isolated temp DB)
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v

# Package Windows NSIS installer & portable executable into release/
npm run pack:win
```

---

## Project Structure

```text
Xavi/
├── assets/                 # App icon (.png / .ico), wordmark, banner & social preview
├── backend/
│   ├── server.py           # Authenticated FastAPI/WebSocket hub & lifecycle watchdog target
│   ├── audio_capture.py    # Locked WASAPI loopback/mic capture & soxr resampling
│   ├── stt_engine.py       # Shared faster-whisper engine, endpointing & echo dedup
│   ├── ai_engine.py        # Live coaching prompts, brief compilation, summaries & follow-ups
│   ├── llm_providers.py    # Streaming Gemini & Ollama provider abstraction
│   ├── retrieval.py        # Intent gating, line-windowed code search & safe gh CLI wrapper
│   ├── storage.py          # Persistent SQLite WAL + FTS5 Meeting Vault & chunk index
│   └── tests/              # Isolated offline backend & WebSocket test suite
├── electron/
│   ├── main.ts             # Window management, Win32/DWM stripping, safeStorage, tray & hotkeys
│   └── preload.ts          # Context-isolated IPC bridge
└── src/
    ├── views/PrepView.tsx  # Control window (Live Meeting, Context & Docs, History, Settings)
    ├── views/OverlayView.tsx # Transparent click-through graphite HUD
    ├── useSmoothText.ts    # Word-by-word streaming pacer
    ├── wsClient.ts         # Authenticated WebSocket client
    └── styles.css          # Monochrome graphite design system
```

---

## Roadmap

- [x] **Automated Meeting Notes & Post-Call Summaries** — Structured Markdown wrap-ups with Copy & `.md` export
- [x] **Follow-Up Message Drafts & Searchable History** — SQLite FTS5 Meeting Vault across calls
- [x] **Offline AI Support** — Native streaming integration for local Ollama models
- [x] **Intent-Aware Responses** — Clean routing across small talk, general concepts, and grounded context
- [ ] **Calendar & Auto-Join Briefs** — Automatically load meeting context when a scheduled call begins
- [ ] **Pre-Whisper Voice Activity Gating** — Lightweight `silero-vad` ONNX filtering for lower idle CPU usage
- [ ] **Self-Contained Sidecar Bundle** — One-click Windows installer without requiring a separate Python environment

---

<p align="center">
  <img src="assets/xavi-logo.png" alt="Xavi" width="160" />
</p>
