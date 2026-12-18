# Xavi — Real-Time AI Meeting Assistant

**Xavi** is a lightweight, invisible-to-screen-share AI meeting assistant for Windows. It listens to your live calls, transcribes the conversation in real time, and surfaces natural, human-tone talking points grounded in your pre-meeting context—so you always know *what to say* and *how to say it*.

## Key Features

- **Invisible Glass Overlay**: Translucent, always-on-top HUD hidden from screen sharing (`WDA_EXCLUDEFROMCAPTURE`) and click-through locked so it never interrupts your call.
- **Continuous Live Transcription**: Captures meeting audio via Windows WASAPI loopback + optional microphone (`You` vs `Them`) using local `faster-whisper` with zero API limits.
- **Human-Tone, Context-Aware Replies**: Load your meeting brief, talking points, docs, or codebase/PR context beforehand—Xavi delivers concise, natural spoken responses the moment the other person finishes speaking.
- **Smart Small-Talk Filtering**: Ignores filler and acknowledgments (*"yeah"*, *"got it"*, *"makes sense"*) so suggestions only appear when a real question or topic comes up.
- **Multi-Monitor & Custom Tone**: Pick your display, switch between conversational, direct, technical, or collaborative tones, and save your preferences locally.

## Roadmap

- **Automated Meeting Note-Taking**: Real-time structured notes capturing decisions, action items, and owners as the call progresses.
- **Important Post-Meeting Summaries**: Instant, shareable wrap-up summaries highlighting key takeaways, open questions, and next steps.

## Setup

1. Install Node.js and Python 3.12+.
2. Install frontend & Electron dependencies:
   ```powershell
   npm install
   ```
3. Set up the Python sidecar:
   ```powershell
   python -m venv backend\.venv
   backend\.venv\Scripts\pip install -r backend\requirements.txt
   ```
4. Copy `backend/.env.example` to `backend/.env` and add your Google AI Studio API key:
   ```env
   GEMINI_API_KEY=your_ai_studio_key_here
   ```
5. Run Xavi:
   ```powershell
   npm run dev
   ```
   Or build a Windows installer (`.exe`):
   ```powershell
   npm run pack:win
   ```

## Global Hotkeys

- `Ctrl+Shift+H` — Hide / Show overlay
- `Ctrl+Shift+L` — Unlock / Lock overlay (type follow-ups or drag)
- `Ctrl+Shift+Space` — Generate fast reply from latest transcript
- `Ctrl+Shift+D` — Deep context-aware reply from latest transcript
