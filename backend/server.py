"""Xavi FastAPI + WebSocket sidecar bridging WASAPI/Mic/Whisper/Gemini/Antigravity."""

import asyncio
import json
import os
import queue
from contextlib import asynccontextmanager
from typing import Set

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from ai_engine import MeetingAIEngine, fetch_github_pr
from audio_capture import MicCapture, WasapiLoopbackCapture, list_loopback_devices, list_mic_devices
from stt_engine import LocalWhisperSTT, SharedWhisperHolder, is_ignorable_utterance

BASE_DIR = os.path.dirname(__file__)
SETTINGS_PATH = os.path.join(BASE_DIR, "xavi_settings.json")
load_dotenv(os.path.join(BASE_DIR, ".env"))


class CopilotHub:
    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.speaker_queue: queue.Queue = queue.Queue()
        self.mic_queue: queue.Queue = queue.Queue()
        self.model_holder = SharedWhisperHolder()
        self.ai = MeetingAIEngine()

        self.is_listening = False
        self.context = ""
        self.repo_path = ""
        self.tone = "conversational"
        self.profile = "general"
        self.default_mode = "antigravity" if self.ai.has_antigravity else "fast"
        self.include_mic = False
        self.skip_filler = True
        self.speaker_device_index: int | None = None
        self.mic_device_index: int | None = None
        self.recent_transcripts: list[str] = []
        self.full_transcript: list[str] = []
        self.running_summary: str = ""
        self.meeting_summary: str = ""
        self.active_answer_task: asyncio.Task | None = None

        self._load_settings()

        self.speaker_capture = WasapiLoopbackCapture(
            self.speaker_queue, device_index=self.speaker_device_index
        )
        self.mic_capture = MicCapture(self.mic_queue, device_index=self.mic_device_index)

        self.speaker_stt = LocalWhisperSTT(
            audio_queue=self.speaker_queue,
            speaker_label="Them",
            model_holder=self.model_holder,
            on_transcript=self._on_transcript_threadsafe,
            on_turn_complete=self._on_turn_complete_threadsafe,
            on_status=self._on_status_threadsafe,
            on_level=self._on_level_threadsafe,
        )
        self.mic_stt = LocalWhisperSTT(
            audio_queue=self.mic_queue,
            speaker_label="You",
            model_holder=self.model_holder,
            on_transcript=self._on_transcript_threadsafe,
            on_turn_complete=self._on_turn_complete_threadsafe,
            on_status=self._on_status_threadsafe,
            on_level=self._on_level_threadsafe,
        )
        self._sync_stt_prompt()

    def _sync_stt_prompt(self) -> None:
        if self.context:
            hint = " ".join(self.context.split()[:35])
            self.speaker_stt.initial_prompt = hint
            self.mic_stt.initial_prompt = hint

    def _load_settings(self) -> None:
        if not os.path.isfile(SETTINGS_PATH):
            return
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.repo_path = data.get("repoPath", "")
            self.tone = data.get("tone", "conversational")
            self.profile = data.get("profile", "general")
            if data.get("provider") in ("gemini", "ollama"):
                self.ai.provider = data["provider"]
            if data.get("ollamaModel"):
                self.ai.ollama_model = data["ollamaModel"]
            if data.get("defaultMode") in ("fast", "antigravity"):
                self.default_mode = data["defaultMode"]
            self.include_mic = bool(data.get("includeMic", False))
            self.skip_filler = bool(data.get("skipFiller", True))
            self.speaker_device_index = data.get("speakerDeviceIndex")
            self.mic_device_index = data.get("micDeviceIndex")
            self.context = data.get("context", "")
        except Exception:
            pass

    def _save_settings(self) -> None:
        try:
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "repoPath": self.repo_path,
                        "tone": self.tone,
                        "profile": self.profile,
                        "provider": self.ai.provider,
                        "ollamaModel": self.ai.ollama_model,
                        "defaultMode": self.default_mode,
                        "includeMic": self.include_mic,
                        "skipFiller": self.skip_filler,
                        "speakerDeviceIndex": self.speaker_device_index,
                        "micDeviceIndex": self.mic_device_index,
                        "context": self.context,
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass

    async def broadcast(self, payload: dict) -> None:
        dead: list[WebSocket] = []
        data = json.dumps(payload)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def state_payload(self) -> dict:
        return {
            "type": "state",
            "isListening": self.is_listening,
            "sttMode": f"local-whisper ({os.getenv('WHISPER_MODEL', 'base.en')})",
            "hasGeminiKey": self.ai.has_key,
            "hasAntigravity": self.ai.has_antigravity,
            "repoPath": self.repo_path,
            "tone": self.tone,
            "profile": self.profile,
            "provider": self.ai.provider,
            "ollamaModel": self.ai.ollama_model,
            "ollamaModels": self.ai.list_ollama_models(),
            "defaultMode": self.default_mode,
            "includeMic": self.include_mic,
            "skipFiller": self.skip_filler,
            "speakerDeviceIndex": self.speaker_device_index,
            "micDeviceIndex": self.mic_device_index,
            "audioDevices": list_loopback_devices(),
            "micDevices": list_mic_devices(),
            "context": self.context,
        }

    def _on_status_threadsafe(self, message: str, level: str) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.broadcast({"type": "status_log", "message": message, "level": level}),
                self.loop,
            )

    def _on_level_threadsafe(self, speaker: str, level: float) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.broadcast({"type": "audio_level", "speaker": speaker, "level": round(level, 2)}),
                self.loop,
            )

    def _on_transcript_threadsafe(
        self, uid: str, speaker: str, text: str, is_final: bool, ts: str
    ) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.broadcast(
                    {
                        "type": "transcript",
                        "id": uid,
                        "speaker": speaker,
                        "text": text,
                        "isFinal": is_final,
                        "timestamp": ts,
                    }
                ),
                self.loop,
            )

    def _on_turn_complete_threadsafe(self, speaker: str, final_text: str) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self._handle_turn_complete(speaker, final_text),
                self.loop,
            )

    async def _handle_turn_complete(self, speaker: str, final_text: str) -> None:
        line = f"{speaker}: {final_text}"
        self.full_transcript.append(line)
        self.recent_transcripts.append(line)
        if len(self.recent_transcripts) > 20:
            older = self.recent_transcripts[:10]
            self.recent_transcripts = self.recent_transcripts[10:]
            asyncio.create_task(self._compress_older(older))

        # Never trigger an answer to your own mic speech; only keep it as context
        if speaker != "Them":
            return

        if self.skip_filler and is_ignorable_utterance(final_text):
            return

        await self.trigger_answer(final_text, mode=self.default_mode)

    async def _compress_older(self, older_lines: list[str]) -> None:
        try:
            self.running_summary = await self.ai.compress_history(older_lines, self.running_summary)
        except Exception:
            pass

    async def trigger_answer(
        self,
        question: str | None = None,
        mode: str = "fast",
        image_base64: str | None = None,
        concise: bool = False,
    ) -> None:
        target_q = (question or "").strip()
        if not target_q:
            them_lines = [t for t in self.recent_transcripts if t.startswith("Them: ")]
            if them_lines:
                target_q = them_lines[-1].replace("Them: ", "", 1)
            elif image_base64:
                target_q = "What is shown on the screen and how should I respond?"
            else:
                await self.broadcast(
                    {"type": "status_log", "message": "No transcript yet to answer.", "level": "info"}
                )
                return

        if self.active_answer_task and not self.active_answer_task.done():
            self.active_answer_task.cancel()

        async def _run() -> None:
            source = (
                "antigravity"
                if mode == "antigravity"
                else "screen"
                if mode == "screen"
                else "fast"
            )
            await self.broadcast(
                {"type": "answer_start", "question": target_q, "source": source}
            )
            try:
                if mode == "antigravity":
                    gen = self.ai.stream_antigravity_answer(
                        target_q,
                        self.context,
                        self.repo_path,
                        self.tone,
                        self.recent_transcripts,
                        profile=self.profile,
                        concise=concise,
                    )
                else:
                    gen = self.ai.stream_fast_answer(
                        target_q,
                        self.context,
                        self.recent_transcripts,
                        self.tone,
                        image_base64=image_base64,
                        running_summary=self.running_summary,
                        profile=self.profile,
                        concise=concise,
                    )
                async for how, delta in gen:
                    await self.broadcast(
                        {
                            "type": "answer_delta",
                            "howToSay": how,
                            "whatToSayDelta": delta,
                        }
                    )
            except asyncio.CancelledError:
                return
            except Exception as exc:
                await self.broadcast(
                    {"type": "answer_delta", "whatToSayDelta": f"\n[Error: {exc}]"}
                )
            finally:
                await self.broadcast({"type": "answer_done"})

        self.active_answer_task = asyncio.create_task(_run())

    def start_listening(self) -> None:
        if self.is_listening:
            return
        self.speaker_capture.start()
        self.speaker_stt.start()
        if self.include_mic:
            self.mic_capture.start()
            self.mic_stt.start()
        self.is_listening = True

    def stop_listening(self) -> None:
        if not self.is_listening:
            return
        self.speaker_capture.stop()
        self.speaker_stt.stop()
        self.mic_capture.stop()
        self.mic_stt.stop()
        self.is_listening = False


hub = CopilotHub()


@asynccontextmanager
async def lifespan(app: FastAPI):
    hub.loop = asyncio.get_running_loop()
    yield
    hub.stop_listening()
    await hub.ai.close()


app = FastAPI(lifespan=lifespan)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    hub.clients.add(ws)
    await ws.send_text(json.dumps(hub.state_payload()))
    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            mtype = msg.get("type")

            if mtype == "set_context":
                hub.context = msg.get("context", "")
                hub.tone = msg.get("tone", "conversational")
                hub.profile = msg.get("profile", "general")
                hub.repo_path = msg.get("repoPath", "")
                if msg.get("defaultMode") in ("fast", "antigravity"):
                    hub.default_mode = msg["defaultMode"]
                if msg.get("provider") in ("gemini", "ollama"):
                    hub.ai.provider = msg["provider"]
                if msg.get("ollamaModel"):
                    hub.ai.ollama_model = str(msg["ollamaModel"]).strip()
                if "includeMic" in msg:
                    hub.include_mic = bool(msg["includeMic"])
                if "skipFiller" in msg:
                    hub.skip_filler = bool(msg["skipFiller"])
                if "speakerDeviceIndex" in msg:
                    idx = msg["speakerDeviceIndex"]
                    hub.speaker_device_index = int(idx) if idx is not None else None
                    hub.speaker_capture.device_index = hub.speaker_device_index
                if "micDeviceIndex" in msg:
                    midx = msg["micDeviceIndex"]
                    hub.mic_device_index = int(midx) if midx is not None else None
                    hub.mic_capture.device_index = hub.mic_device_index
                hub._save_settings()
                hub._sync_stt_prompt()
                await hub.broadcast(hub.state_payload())
                await hub.broadcast(
                    {"type": "status_log", "message": "Settings & context saved.", "level": "info"}
                )

            elif mtype == "import_github_pr":
                pr_ref = msg.get("prRef", "")
                repo = msg.get("repoPath", "") or hub.repo_path
                await hub.broadcast(
                    {"type": "status_log", "message": "Fetching PR from GitHub...", "level": "info"}
                )
                try:
                    pr_text = await asyncio.to_thread(fetch_github_pr, pr_ref, repo)
                    hub.context = pr_text if not hub.context.strip() else f"{pr_text}\n\n{hub.context}"
                    hub._save_settings()
                    await hub.broadcast({"type": "brief_compiled", "brief": hub.context, "source": "github-pr"})
                    await hub.broadcast(hub.state_payload())
                except Exception as exc:
                    await hub.broadcast(
                        {"type": "status_log", "message": f"PR import failed: {exc}", "level": "error"}
                    )

            elif mtype == "compile_pr_brief":
                repo = msg.get("repoPath", "") or hub.repo_path
                extra = msg.get("extraNotes", "")
                hub.repo_path = repo
                await hub.broadcast(
                    {"type": "status_log", "message": "Compiling PR brief...", "level": "info"}
                )
                try:
                    brief, source = await hub.ai.compile_pr_brief(repo, extra)
                    hub.context = brief
                    hub._save_settings()
                    hub._sync_stt_prompt()
                    await hub.broadcast({"type": "brief_compiled", "brief": brief, "source": source})
                    await hub.broadcast(hub.state_payload())
                except Exception as exc:
                    await hub.broadcast(
                        {"type": "status_log", "message": f"Brief compile failed: {exc}", "level": "error"}
                    )

            elif mtype == "start_listening":
                try:
                    hub.start_listening()
                    await hub.broadcast(hub.state_payload())
                    await hub.broadcast(
                        {"type": "status_log", "message": "Listening to meeting audio...", "level": "info"}
                    )
                except Exception as exc:
                    await hub.broadcast(
                        {"type": "status_log", "message": f"Audio start failed: {exc}", "level": "error"}
                    )

            elif mtype == "stop_listening":
                hub.stop_listening()
                await hub.broadcast(hub.state_payload())
                await hub.broadcast(
                    {"type": "status_log", "message": "Stopped listening.", "level": "info"}
                )

            elif mtype == "trigger_answer":
                await hub.trigger_answer(
                    msg.get("question"),
                    msg.get("mode", hub.default_mode),
                    image_base64=msg.get("imageBase64"),
                    concise=bool(msg.get("concise", False)),
                )

            elif mtype == "clear_transcript":
                if hub.active_answer_task and not hub.active_answer_task.done():
                    hub.active_answer_task.cancel()
                hub.recent_transcripts.clear()
                hub.full_transcript.clear()
                hub.running_summary = ""
                hub.meeting_summary = ""
                await hub.broadcast({"type": "transcript_cleared"})

            elif mtype == "generate_summary":
                await hub.broadcast(
                    {"type": "status_log", "message": "Generating meeting notes & summary...", "level": "info"}
                )
                try:
                    summary = await hub.ai.generate_meeting_summary(
                        hub.full_transcript, hub.context
                    )
                    hub.meeting_summary = summary
                    await hub.broadcast({"type": "summary_ready", "summary": summary})
                    await hub.broadcast(
                        {"type": "status_log", "message": "Meeting summary ready.", "level": "info"}
                    )
                except Exception as exc:
                    await hub.broadcast(
                        {"type": "status_log", "message": f"Summary failed: {exc}", "level": "error"}
                    )

    except WebSocketDisconnect:
        hub.clients.discard(ws)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
