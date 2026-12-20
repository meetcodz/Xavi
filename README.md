<p align="center">
  <img src="assets/xavi-banner.png" alt="Xavi — Real-Time AI Meeting Assistant" width="100%" />
</p>

<h1 align="center">Xavi</h1>

<p align="center">
  <strong>Real-time AI meeting assistant with an invisible glass overlay, continuous local transcription, and context-aware talking points.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4?style=flat-square" alt="Windows" />
  <img src="https://img.shields.io/badge/Electron-React%20%2B%20TypeScript-47848F?style=flat-square" alt="Electron" />
  <img src="https://img.shields.io/badge/STT-Local%20Whisper%20(Unlimited)-22C55E?style=flat-square" alt="Local Whisper" />
  <img src="https://img.shields.io/badge/AI-Gemini%20Flash%20Streaming-3B82F6?style=flat-square" alt="Gemini" />
</p>

---

## Overview

**Xavi** sits quietly on top of your live video calls (Zoom, Google Meet, Microsoft Teams) as a translucent, click-through HUD that is **hidden from screen sharing**. It continuously transcribes the conversation locally on your machine and, the moment the other person finishes a question, streams back **what to say** and **how to say it**—grounded in the meeting brief, notes, or technical context you loaded beforehand.

---

## Key Features

- **Invisible-to-Screen-Share Glass Overlay**  
  Uses Windows `WDA_EXCLUDEFROMCAPTURE` and DWM non-client frame stripping so the floating HUD stays borderless and completely invisible to screen capture, recordings, and remote participants.
- **Click-Through & Focus-Safe**  
  Mouse events pass straight through to your meeting window when locked, with instant global hotkeys to hide, unlock, or trigger a response.
- **Unlimited Local Speech-to-Text (`faster-whisper`)**  
  Captures remote meeting audio via Windows WASAPI loopback (plus optional dual-channel mic capture for `You:` vs `Them:` context) with zero per-minute transcription fees.
- **Human-Tone, Context-Grounded Replies**  
  Load your meeting agenda, talking points, documents, or codebase/PR context before the call. Xavi streams concise, natural spoken phrasing—plus a 1-line delivery cue—rather than robotic walls of text.
- **Smart Small-Talk Filtering**  
  Automatically skips brief acknowledgments and filler (*"yeah"*, *"got it"*, *"makes sense"*) so replies only surface on real questions or substantive topics.
- **Multi-Monitor & Persistent Preferences**  
  Choose which display hosts the overlay, switch between conversational, direct, technical, or collaborative tones, and keep your setup saved across sessions.

- **Automated Meeting Notes & Post-Meeting Summaries**  
  Generate structured Markdown notes—**Key Takeaways**, **Decisions Made**, **Action Items**, and **Open Questions**—from the full call transcript with one-click Copy or `.md` export.

---

## Roadmap

- [x] **Automated Meeting Note-Taking** — Structured notes capturing key decisions, action items, and open questions from the call.
- [x] **Important Post-Meeting Summaries** — Instant, shareable Markdown wrap-up summaries with one-click Copy & `.md` export.
- [ ] **Calendar & Auto-Join Briefs** — Automatically load meeting context when a scheduled call begins.

---

## Quick Start

### Prerequisites
- **Windows 10 / 11**
- **Node.js** 18+
- **Python** 3.12+
- A **Google AI Studio API key** (`GEMINI_API_KEY`)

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

4. **Configure your API key**
   Copy `backend/.env.example` to `backend/.env` and add your key:
   ```env
   GEMINI_API_KEY=your_ai_studio_api_key_here
   WHISPER_MODEL=base.en
   ```

5. **Run Xavi**
   ```powershell
   npm run dev
   ```

### Build Windows Installer (`.exe`)
```powershell
npm run pack:win
```
Outputs the NSIS installer with the Xavi application icon to `release/`.

---

## Global Hotkeys

| Shortcut | Action |
| :--- | :--- |
| `Ctrl + Shift + H` | Hide / Show overlay |
| `Ctrl + Shift + L` | Unlock / Lock overlay (drag or type a follow-up) |
| `Ctrl + Shift + Space` | Generate fast reply from latest transcript |
| `Ctrl + Shift + D` | Deep context-aware reply from latest transcript |
| `Ctrl + Shift + S` | Screen-aware reply (captures shared screen + question) |
| `Ctrl + Shift + R` | Cancel active reply & reset overlay/transcript |
| `Ctrl + Shift + Arrow Keys` | Nudge overlay position without unlocking |

---

<p align="center">
  <img src="assets/xavi-logo.png" alt="Xavi" width="180" />
</p>
