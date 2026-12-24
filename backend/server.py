"""Xavi Sidecar Server: Authenticated ephemeral loopback FastAPI + WebSocket hub."""

import argparse
import asyncio
import hmac
import json
import os
import queue
import time
from contextlib import asynccontextmanager

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from ai_engine import MeetingAIEngine, fetch_github_pr
from audio_capture import (
    MicCapture,
    WasapiLoopbackCapture,
    list_audio_devices,
)
from logger import setup_logger
from retrieval import (
    collect_git_context,
    extract_document_text,
    extract_query_terms,
    fetch_url_text,
    has_specific_context_overlap,
    index_document_text,
    index_repository,
    is_generic_definition_question,
    is_small_talk,
    needs_repo_git_context,
    parse_ics_events,
    retrieve_windowed_code,
)
from storage import XaviStorage
from stt_engine import (
    LocalWhisperSTT,
    SharedWhisperHolder,
    is_echo_duplicate,
    is_ignorable_utterance,
    is_question_or_prompt,
)

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
logger = setup_logger("xavi.server")

ALLOWED_ORIGINS = {
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "null",  # Electron file:// origin
}


class CopilotHub:
    """Owns meeting session state, audio/STT threads, storage vault, hybrid retrieval, and WS fan-out."""

    def __init__(
        self,
        storage: XaviStorage | None = None,
        ai: MeetingAIEngine | None = None,
        ws_token: str | None = None,
    ) -> None:
        self.storage = storage or XaviStorage()
        cfg = self.storage.load_config()

        self.ws_token = (
            os.getenv("XAVI_WS_TOKEN", "") if ws_token is None else ws_token
        ).strip()

        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.speaker_queue: "queue.Queue" = queue.Queue(maxsize=200)
        self.mic_queue: "queue.Queue" = queue.Queue(maxsize=200)

        self.ai = ai or MeetingAIEngine(
            api_key=os.getenv("GEMINI_API_KEY", ""),
            provider=str(cfg.get("provider", "gemini")),
            ollama_url=str(cfg.get("ollamaUrl", "http://localhost:11434")),
            ollama_model=str(cfg.get("ollamaModel", "llama3.2")),
            openai_base_url=str(cfg.get("openaiBaseUrl", "https://api.groq.com/openai/v1")),
            openai_api_key=os.getenv("OPENAI_COMPAT_API_KEY", ""),
            openai_model=str(cfg.get("openaiModel", "llama-3.3-70b-versatile")),
        )

        self.context: str = str(cfg.get("context", ""))
        self.repo_path: str = str(cfg.get("repoPath", ""))
        self.tone: str = str(cfg.get("tone", "conversational"))
        self.profile: str = str(cfg.get("profile", "general"))
        self.default_mode: str = str(cfg.get("defaultMode", "context"))
        self.auto_trigger_mode: str = str(cfg.get("autoTriggerMode", "questions"))
        self.include_mic: bool = bool(cfg.get("includeMic", False))
        self.skip_filler: bool = bool(cfg.get("skipFiller", True))
        self.use_silero_vad: bool = bool(cfg.get("useSileroVad", True))
        self.use_hybrid_embeddings: bool = bool(cfg.get("useHybridEmbeddings", False))
        self.whisper_model: str = str(cfg.get("whisperModel", os.getenv("WHISPER_MODEL", "base.en")))
        self.whisper_language: str = str(cfg.get("whisperLanguage", "en"))
        self.speaker_device_index: int | None = cfg.get("speakerDeviceIndex")
        self.mic_device_index: int | None = cfg.get("micDeviceIndex")

        self.meeting_id: str | None = None
        self.meeting_title: str = ""
        self.recent_transcripts: list[str] = []
        self.full_transcript: list[str] = []
        self.last_them_text: str = ""
        self.running_summary: str = ""
        self.live_insights: str = ""
        self.meeting_summary: str = ""
        self.follow_up_draft: str = ""
        self.is_listening: bool = False
        self.active_answer_task: asyncio.Task | None = None
        self._compress_lock = asyncio.Lock()
        self._insights_lock = asyncio.Lock()
        self._embed_task: asyncio.Task | None = None
        self._last_insights_turn_count: int = 0

        self._cached_speaker_devices: list[dict] = []
        self._cached_mic_devices: list[dict] = []
        self._cached_ollama_models: list[str] = []
        self._git_ctx_cache: tuple[str, float, str] = ("", 0.0, "")

        self.whisper_holder = SharedWhisperHolder()
        self.whisper_holder.configure(model_name=self.whisper_model)

        self.speaker_capture = WasapiLoopbackCapture(
            self.speaker_queue,
            on_status=self._on_status_threadsafe,
            device_index=self.speaker_device_index,
        )
        self.mic_capture = MicCapture(
            self.mic_queue,
            on_status=self._on_status_threadsafe,
            device_index=self.mic_device_index,
        )
        self.speaker_stt = LocalWhisperSTT(
            self.speaker_queue,
            speaker_label="Them",
            model_holder=self.whisper_holder,
            on_transcript=self._on_transcript_threadsafe,
            on_turn_complete=self._on_turn_complete_threadsafe,
            on_status=self._on_status_threadsafe,
            on_level=self._on_level_threadsafe,
        )
        self.mic_stt = LocalWhisperSTT(
            self.mic_queue,
            speaker_label="You",
            model_holder=self.whisper_holder,
            on_transcript=self._on_transcript_threadsafe,
            on_turn_complete=self._on_turn_complete_threadsafe,
            on_status=self._on_status_threadsafe,
            on_level=self._on_level_threadsafe,
        )
        self._sync_stt_settings()

    def _sync_stt_settings(self) -> None:
        hint = " ".join(self.context.split()[:30]) if self.context.strip() else ""
        self.whisper_holder.configure(model_name=self.whisper_model)
        for stt in (self.speaker_stt, self.mic_stt):
            stt.initial_prompt = hint
            stt.language = self.whisper_language
            stt.use_silero_vad = self.use_silero_vad

    def _save_config(self) -> None:
        self.storage.save_config(
            {
                "repoPath": self.repo_path,
                "tone": self.tone,
                "profile": self.profile,
                "provider": self.ai.provider,
                "ollamaUrl": self.ai.ollama.base_url,
                "ollamaModel": self.ai.ollama_model,
                "openaiBaseUrl": self.ai.openai.base_url,
                "openaiModel": self.ai.openai.model,
                "defaultMode": self.default_mode,
                "autoTriggerMode": self.auto_trigger_mode,
                "includeMic": self.include_mic,
                "skipFiller": self.skip_filler,
                "useSileroVad": self.use_silero_vad,
                "useHybridEmbeddings": self.use_hybrid_embeddings,
                "whisperModel": self.whisper_model,
                "whisperLanguage": self.whisper_language,
                "speakerDeviceIndex": self.speaker_device_index,
                "micDeviceIndex": self.mic_device_index,
                "context": self.context,
            }
        )

    async def refresh_probes(self) -> None:
        """Runs device (single locked PyAudio session) & Ollama probes off the event loop, then broadcasts."""
        (speaker_devs, mic_devs), ollama_models = await asyncio.gather(
            asyncio.to_thread(list_audio_devices),
            self.ai.list_ollama_models(),
        )
        self._cached_speaker_devices = speaker_devs
        self._cached_mic_devices = mic_devs
        self._cached_ollama_models = ollama_models
        if self.clients:
            await self.broadcast(self.state_payload())

    def state_payload(self) -> dict:
        return {
            "type": "state",
            "isListening": self.is_listening,
            "meetingId": self.meeting_id,
            "meetingTitle": self.meeting_title,
            "sttMode": f"local-whisper ({self.whisper_model})",
            "whisperModel": self.whisper_model,
            "whisperLanguage": self.whisper_language,
            "useSileroVad": self.use_silero_vad,
            "useHybridEmbeddings": self.use_hybrid_embeddings,
            "hasGeminiKey": self.ai.has_key,
            "hasOpenaiKey": self.ai.has_openai_key,
            "openaiBaseUrl": self.ai.openai.base_url,
            "openaiModel": self.ai.openai.model,
            "aiReady": self.ai.is_ready,
            "repoPath": self.repo_path,
            "tone": self.tone,
            "profile": self.profile,
            "provider": self.ai.provider,
            "ollamaModel": self.ai.ollama_model,
            "ollamaModels": self._cached_ollama_models,
            "defaultMode": self.default_mode,
            "autoTriggerMode": self.auto_trigger_mode,
            "includeMic": self.include_mic,
            "skipFiller": self.skip_filler,
            "speakerDeviceIndex": self.speaker_device_index,
            "micDeviceIndex": self.mic_device_index,
            "audioDevices": self._cached_speaker_devices,
            "micDevices": self._cached_mic_devices,
            "context": self.context,
            "liveInsights": self.live_insights,
            "summary": self.meeting_summary,
            "followUp": self.follow_up_draft,
        }

    async def broadcast(self, payload: dict) -> None:
        dead: list[WebSocket] = []
        data = json.dumps(payload)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception as exc:
                logger.debug("Dropping dead WS client: %s", exc)
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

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

    async def _ensure_meeting(self) -> str:
        if not self.meeting_id:
            title = self.meeting_title.strip() or f"{self.profile.replace('_', ' ').title()} Meeting"
            self.meeting_id = await asyncio.to_thread(
                self.storage.create_meeting, title, self.profile, self.context
            )
        return self.meeting_id

    def _schedule_embeddings_backfill(self) -> None:
        if not self.use_hybrid_embeddings:
            return
        if self._embed_task and not self._embed_task.done():
            return
        self._embed_task = asyncio.create_task(self._backfill_embeddings())

    async def _backfill_embeddings(self) -> None:
        try:
            probe_model, _ = await self.ai.embed_texts(["ping"])
            if not probe_model:
                return
            missing = await asyncio.to_thread(
                self.storage.get_chunks_missing_embeddings, probe_model, 64
            )
            if not missing:
                return
            ids = [cid for cid, _ in missing]
            texts = [txt[:1500] for _, txt in missing]
            for start in range(0, len(texts), 16):
                batch_ids = ids[start : start + 16]
                batch_txt = texts[start : start + 16]
                model, vecs = await self.ai.embed_texts(batch_txt)
                if model and len(vecs) == len(batch_ids):
                    await asyncio.to_thread(
                        self.storage.save_embeddings, model, list(zip(batch_ids, vecs))
                    )
        except Exception as exc:
            logger.debug("Embedding backfill skipped: %s", exc)

    async def _handle_turn_complete(self, speaker: str, final_text: str) -> None:
        # Filter acoustic speaker bleed into laptop mic
        if speaker == "You" and self.last_them_text and is_echo_duplicate(final_text, self.last_them_text):
            logger.debug("Dropped echoed mic turn: %s", final_text)
            return

        if speaker == "Them":
            self.last_them_text = final_text

        line = f"{speaker}: {final_text}"
        self.full_transcript.append(line)
        self.recent_transcripts.append(line)

        mid = await self._ensure_meeting()
        await asyncio.to_thread(self.storage.append_utterance, mid, speaker, final_text)

        if len(self.recent_transcripts) > 20:
            older = self.recent_transcripts[:10]
            self.recent_transcripts = self.recent_transcripts[10:]
            asyncio.create_task(self._compress_older(older))

        # Periodically extract running decisions & action items (every 4 new turns)
        if (
            self.ai.is_ready
            and len(self.full_transcript) - self._last_insights_turn_count >= 4
        ):
            self._last_insights_turn_count = len(self.full_transcript)
            asyncio.create_task(self._update_live_insights(mid))

        if speaker != "Them":
            return
        if self.auto_trigger_mode == "manual":
            return
        if self.skip_filler and is_ignorable_utterance(final_text):
            return
        if self.auto_trigger_mode == "questions" and not is_question_or_prompt(final_text):
            return

        await self.trigger_answer(final_text, mode=self.default_mode)

    async def _update_live_insights(self, meeting_id: str) -> None:
        async with self._insights_lock:
            try:
                updated = await self.ai.extract_live_insights(
                    self.full_transcript, self.live_insights
                )
                if updated and updated != self.live_insights:
                    self.live_insights = updated
                    await asyncio.to_thread(
                        self.storage.update_meeting_insights, meeting_id, updated
                    )
                    await self.broadcast(
                        {"type": "live_insights_updated", "liveInsights": updated}
                    )
            except Exception as exc:
                logger.debug("Live insights extraction skipped: %s", exc)

    async def _auto_summarize_if_needed(self) -> None:
        if (
            self.meeting_id
            and len(self.full_transcript) >= 3
            and not self.meeting_summary.strip()
            and self.ai.is_ready
        ):
            try:
                summary = await self.ai.generate_meeting_summary(
                    self.full_transcript, self.context
                )
                self.meeting_summary = summary
                await asyncio.to_thread(
                    self.storage.update_meeting_summary,
                    self.meeting_id,
                    summary,
                    self.follow_up_draft,
                )
                await self.broadcast({"type": "summary_ready", "summary": summary})
                await self.broadcast(
                    {"type": "status_log", "message": "Auto-saved meeting summary to History.", "level": "info"}
                )
            except Exception as exc:
                logger.debug("Auto-summary skipped: %s", exc)

    async def _compress_older(self, older_lines: list[str]) -> None:
        async with self._compress_lock:
            try:
                self.running_summary = await self.ai.compress_history(
                    older_lines, self.running_summary
                )
            except Exception as exc:
                logger.warning("History compression failed: %s", exc)

    def _get_cached_git_context(self) -> str:
        """Returns cached git diff context (30s TTL) to avoid spawning 6+ git processes per question."""
        if not self.repo_path or not os.path.isdir(self.repo_path):
            return ""
        cached_repo, cached_ts, cached_val = self._git_ctx_cache
        now = time.monotonic()
        if cached_repo == self.repo_path and (now - cached_ts) < 30.0:
            return cached_val
        val = collect_git_context(self.repo_path)[:1800]
        self._git_ctx_cache = (self.repo_path, now, val)
        return val

    async def _build_retrieved_context(self, question: str, mode: str) -> tuple[str, str, list[str]]:
        """Returns (brief_context, retrieved_snippets, citations) scoped to query intent."""
        if mode != "context":
            return ("", "", [])
        if is_small_talk(question):
            return ("", "", [])

        is_project_q = needs_repo_git_context(question)
        is_generic_q = is_generic_definition_question(question)
        has_overlap = has_specific_context_overlap(question, self.context)
        terms = extract_query_terms(question)

        # Pure general concept question ("what is an API?", "explain caching"): skip context injection
        if is_generic_q and not is_project_q and not has_overlap:
            return ("", "", [])

        citations: list[str] = []
        blocks: list[str] = []
        should_search_chunks = bool(terms) and (is_project_q or has_overlap or len(terms) >= 2)
        if should_search_chunks:
            query_vec: list[float] | None = None
            emb_model = ""
            if self.use_hybrid_embeddings and self.ai.is_ready:
                try:
                    emb_model, vecs = await asyncio.wait_for(
                        self.ai.embed_texts([question]), timeout=1.0
                    )
                    if vecs:
                        query_vec = vecs[0]
                except Exception as exc:
                    logger.debug("Query embedding skipped: %s", exc)

            hits = await asyncio.to_thread(
                self.storage.hybrid_search_chunks,
                question,
                query_vec,
                emb_model,
                3,
                3200,
            )
            if hits:
                for h in hits:
                    citations.append(h["label"])
                    blocks.append(f"### {h['label']}\n{h['content']}")
            elif self.repo_path and os.path.isdir(self.repo_path) and (is_project_q or len(terms) >= 2):
                fallback = await asyncio.to_thread(retrieve_windowed_code, self.repo_path, question, 3200)
                if fallback:
                    blocks.append(fallback)
                    citations.append("repo-match")

        if is_project_q and self.repo_path and os.path.isdir(self.repo_path):
            git_ctx = await asyncio.to_thread(self._get_cached_git_context)
            if git_ctx:
                blocks.append(git_ctx)
        return (self.context[:4500], "\n\n".join(blocks), citations[:3])

    async def trigger_answer(
        self,
        question: str | None = None,
        mode: str = "context",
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

        effective_mode = "fast" if mode == "fast" else ("screen" if mode == "screen" else "context")

        async def _run() -> None:
            started_at = time.perf_counter()
            ttft_ms: int | None = None
            how_acc = ""
            what_parts: list[str] = []

            if effective_mode == "screen":
                brief_ctx, retrieved, citations = (self.context, "", [])
            elif effective_mode == "fast":
                brief_ctx, retrieved, citations = ("", "", [])
            else:
                brief_ctx, retrieved, citations = await self._build_retrieved_context(target_q, effective_mode)
            reported_source = (
                "screen"
                if effective_mode == "screen"
                else ("context" if (brief_ctx.strip() or retrieved.strip()) else "general")
            )
            await self.broadcast(
                {
                    "type": "answer_start",
                    "question": target_q,
                    "source": reported_source,
                    "citations": citations,
                }
            )
            try:
                async for how, delta in self.ai.stream_answer(
                    target_q,
                    brief_ctx,
                    self.recent_transcripts,
                    self.tone,
                    image_base64=image_base64,
                    running_summary=self.running_summary,
                    profile=self.profile,
                    concise=concise,
                    retrieved_context=retrieved,
                ):
                    if ttft_ms is None and (how or delta):
                        ttft_ms = int((time.perf_counter() - started_at) * 1000)
                    if how:
                        how_acc = how
                    if delta:
                        what_parts.append(delta)
                    await self.broadcast(
                        {
                            "type": "answer_delta",
                            "howToSay": how,
                            "whatToSayDelta": delta,
                            "ttftMs": ttft_ms,
                        }
                    )
                full_what = "".join(what_parts).strip()
                if full_what and self.meeting_id:
                    await asyncio.to_thread(
                        self.storage.append_suggestion,
                        self.meeting_id,
                        target_q,
                        how_acc,
                        full_what,
                        reported_source,
                        citations,
                        ttft_ms,
                    )
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.exception("Answer generation failed: %s", exc)
                await self.broadcast(
                    {"type": "answer_delta", "whatToSayDelta": f"\n[Error: {exc}]"}
                )
            finally:
                await self.broadcast(
                    {
                        "type": "answer_done",
                        "ttftMs": ttft_ms,
                        "provider": self.ai.provider,
                    }
                )

        self.active_answer_task = asyncio.create_task(_run())

    def start_listening(self) -> None:
        if self.is_listening:
            return
        self.speaker_capture.device_index = self.speaker_device_index
        self.mic_capture.device_index = self.mic_device_index
        self._sync_stt_settings()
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
        if self.meeting_id:
            self.storage.end_meeting(self.meeting_id)


def _is_origin_allowed(origin: str) -> bool:
    if not origin:
        return True
    if origin.startswith("file://"):
        return True
    return origin in ALLOWED_ORIGINS


def create_app(hub_instance: CopilotHub | None = None) -> FastAPI:
    active_hub = hub_instance or CopilotHub()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        active_hub.loop = asyncio.get_running_loop()
        asyncio.create_task(active_hub.refresh_probes())
        yield
        active_hub.stop_listening()

    app = FastAPI(lifespan=lifespan)
    app.state.hub = active_hub

    @app.get("/health")
    async def health():
        return {"ok": True}

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        origin = (ws.headers.get("origin") or "").strip()
        if not _is_origin_allowed(origin):
            logger.warning("Rejected WS with disallowed origin: %s", origin)
            await ws.close(code=1008)
            return

        if active_hub.ws_token:
            provided = (ws.query_params.get("token") or "").strip()
            if not hmac.compare_digest(provided, active_hub.ws_token):
                logger.warning("Rejected WS with invalid token")
                await ws.close(code=1008)
                return

        await ws.accept()
        active_hub.clients.add(ws)
        await ws.send_text(json.dumps(active_hub.state_payload()))
        sources = await asyncio.to_thread(active_hub.storage.list_sources)
        profiles = await asyncio.to_thread(active_hub.storage.list_profiles)
        await ws.send_text(json.dumps({"type": "sources_list", "sources": sources}))
        await ws.send_text(json.dumps({"type": "profiles_list", "profiles": profiles}))

        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                mtype = msg.get("type")

                if mtype == "refresh_probes":
                    await active_hub.refresh_probes()
                    await active_hub.broadcast(active_hub.state_payload())

                elif mtype == "set_api_key":
                    key = str(msg.get("apiKey", "")).strip()
                    active_hub.ai.set_api_key(key)
                    await active_hub.broadcast(active_hub.state_payload())
                    await active_hub.broadcast(
                        {
                            "type": "status_log",
                            "message": "Gemini API key updated in memory." if key else "Gemini API key cleared.",
                            "level": "info",
                        }
                    )

                elif mtype == "set_openai_config":
                    key = msg.get("apiKey")
                    active_hub.ai.set_openai_config(
                        base_url=msg.get("baseUrl"),
                        api_key=str(key) if key is not None else None,
                        model=msg.get("model"),
                    )
                    active_hub._save_config()
                    await active_hub.broadcast(active_hub.state_payload())
                    await active_hub.broadcast(
                        {"type": "status_log", "message": "OpenAI-compatible settings updated.", "level": "info"}
                    )

                elif mtype == "set_context":
                    new_context = str(msg.get("context", ""))
                    context_changed = new_context != active_hub.context
                    active_hub.context = new_context
                    active_hub.tone = str(msg.get("tone", "conversational"))
                    active_hub.profile = str(msg.get("profile", "general"))
                    active_hub.meeting_title = str(msg.get("meetingTitle", active_hub.meeting_title))
                    new_repo = str(msg.get("repoPath", ""))
                    repo_changed = new_repo != active_hub.repo_path
                    active_hub.repo_path = new_repo
                    if repo_changed:
                        active_hub._git_ctx_cache = ("", 0.0, "")
                    if msg.get("defaultMode") in ("context", "fast"):
                        active_hub.default_mode = msg["defaultMode"]
                    if msg.get("autoTriggerMode") in ("questions", "always", "manual"):
                        active_hub.auto_trigger_mode = msg["autoTriggerMode"]
                    if msg.get("provider") in ("gemini", "ollama", "openai"):
                        active_hub.ai.provider = msg["provider"]
                    if msg.get("ollamaModel"):
                        active_hub.ai.ollama_model = str(msg["ollamaModel"]).strip()
                    if msg.get("openaiBaseUrl") or msg.get("openaiModel"):
                        active_hub.ai.set_openai_config(
                            base_url=msg.get("openaiBaseUrl"),
                            model=msg.get("openaiModel"),
                        )
                    if msg.get("whisperModel"):
                        active_hub.whisper_model = str(msg["whisperModel"]).strip()
                    if msg.get("whisperLanguage"):
                        active_hub.whisper_language = str(msg["whisperLanguage"]).strip()
                    if "useSileroVad" in msg:
                        active_hub.use_silero_vad = bool(msg["useSileroVad"])
                    if "useHybridEmbeddings" in msg:
                        active_hub.use_hybrid_embeddings = bool(msg["useHybridEmbeddings"])
                    if "includeMic" in msg:
                        active_hub.include_mic = bool(msg["includeMic"])
                    if "skipFiller" in msg:
                        active_hub.skip_filler = bool(msg["skipFiller"])
                    if "speakerDeviceIndex" in msg:
                        idx = msg["speakerDeviceIndex"]
                        active_hub.speaker_device_index = int(idx) if idx is not None else None
                        active_hub.speaker_capture.device_index = active_hub.speaker_device_index
                    if "micDeviceIndex" in msg:
                        midx = msg["micDeviceIndex"]
                        active_hub.mic_device_index = int(midx) if midx is not None else None
                        active_hub.mic_capture.device_index = active_hub.mic_device_index
                    active_hub._save_config()
                    active_hub._sync_stt_settings()
                    if context_changed and active_hub.context.strip():
                        await asyncio.to_thread(
                            index_document_text,
                            active_hub.storage,
                            "Meeting Brief",
                            active_hub.context,
                            "brief",
                        )
                    if repo_changed and new_repo and os.path.isdir(new_repo):
                        await asyncio.to_thread(index_repository, active_hub.storage, new_repo)
                    if context_changed or repo_changed:
                        active_hub._schedule_embeddings_backfill()
                    sources = await asyncio.to_thread(active_hub.storage.list_sources)
                    await active_hub.broadcast({"type": "sources_list", "sources": sources})
                    await active_hub.broadcast(active_hub.state_payload())
                    await active_hub.broadcast(
                        {"type": "status_log", "message": "Settings & context saved.", "level": "info"}
                    )

                elif mtype == "list_sources":
                    sources = await asyncio.to_thread(active_hub.storage.list_sources)
                    await ws.send_text(json.dumps({"type": "sources_list", "sources": sources}))

                elif mtype == "delete_source":
                    sid = str(msg.get("sourceId", ""))
                    if sid:
                        await asyncio.to_thread(active_hub.storage.delete_source, sid)
                    sources = await asyncio.to_thread(active_hub.storage.list_sources)
                    await active_hub.broadcast({"type": "sources_list", "sources": sources})
                    await active_hub.broadcast(
                        {"type": "status_log", "message": "Removed source from index.", "level": "info"}
                    )

                elif mtype == "list_profiles":
                    profiles = await asyncio.to_thread(active_hub.storage.list_profiles)
                    await ws.send_text(json.dumps({"type": "profiles_list", "profiles": profiles}))

                elif mtype == "save_profile":
                    saved = await asyncio.to_thread(
                        active_hub.storage.save_profile,
                        {
                            "id": msg.get("id", ""),
                            "name": msg.get("name", ""),
                            "context": msg.get("context", active_hub.context),
                            "repoPath": msg.get("repoPath", active_hub.repo_path),
                            "tone": msg.get("tone", active_hub.tone),
                            "profile": msg.get("profile", active_hub.profile),
                            "provider": msg.get("provider", active_hub.ai.provider),
                            "ollamaModel": msg.get("ollamaModel", active_hub.ai.ollama_model),
                            "openaiBaseUrl": msg.get("openaiBaseUrl", active_hub.ai.openai.base_url),
                            "openaiModel": msg.get("openaiModel", active_hub.ai.openai.model),
                            "defaultMode": msg.get("defaultMode", active_hub.default_mode),
                            "autoTriggerMode": msg.get("autoTriggerMode", active_hub.auto_trigger_mode),
                        },
                    )
                    profiles = await asyncio.to_thread(active_hub.storage.list_profiles)
                    await active_hub.broadcast({"type": "profiles_list", "profiles": profiles})
                    await active_hub.broadcast(
                        {"type": "status_log", "message": f"Saved prep profile: {saved['name']}", "level": "info"}
                    )

                elif mtype == "load_profile":
                    pid = str(msg.get("profileId", ""))
                    prof = await asyncio.to_thread(active_hub.storage.get_profile, pid)
                    if prof:
                        active_hub.meeting_title = prof["name"]
                        active_hub.context = prof["context"]
                        active_hub.repo_path = prof["repo_path"]
                        active_hub.tone = prof["tone"]
                        active_hub.profile = prof["profile"]
                        if prof["provider"] in ("gemini", "ollama", "openai"):
                            active_hub.ai.provider = prof["provider"]
                        active_hub.ai.ollama_model = prof["ollama_model"]
                        active_hub.ai.set_openai_config(
                            base_url=prof["openai_base_url"], model=prof["openai_model"]
                        )
                        active_hub.default_mode = prof["default_mode"]
                        active_hub.auto_trigger_mode = prof["auto_trigger_mode"]
                        active_hub._save_config()
                        active_hub._sync_stt_settings()
                        if active_hub.context.strip():
                            await asyncio.to_thread(
                                index_document_text,
                                active_hub.storage,
                                "Meeting Brief",
                                active_hub.context,
                                "brief",
                            )
                        active_hub._schedule_embeddings_backfill()
                        await active_hub.broadcast(
                            {"type": "brief_compiled", "brief": active_hub.context, "source": f"profile:{prof['name']}"}
                        )
                        await active_hub.broadcast(active_hub.state_payload())

                elif mtype == "delete_profile":
                    pid = str(msg.get("profileId", ""))
                    if pid:
                        await asyncio.to_thread(active_hub.storage.delete_profile, pid)
                    profiles = await asyncio.to_thread(active_hub.storage.list_profiles)
                    await active_hub.broadcast({"type": "profiles_list", "profiles": profiles})

                elif mtype == "import_document":
                    name = str(msg.get("name", "document.txt"))
                    content = str(msg.get("content", ""))
                    file_path = str(msg.get("filePath", "")).strip()
                    try:
                        if file_path and not content:
                            name, content = await asyncio.to_thread(extract_document_text, file_path)
                        if content.strip():
                            count = await asyncio.to_thread(
                                index_document_text, active_hub.storage, name, content, "doc"
                            )
                            active_hub.context = (
                                f"{active_hub.context.strip()}\n\n--- {name} ---\n{content[:12000]}"
                                if active_hub.context.strip()
                                else content[:12000]
                            )
                            active_hub._save_config()
                            active_hub._sync_stt_settings()
                            active_hub._schedule_embeddings_backfill()
                            sources = await asyncio.to_thread(active_hub.storage.list_sources)
                            await active_hub.broadcast({"type": "sources_list", "sources": sources})
                            await active_hub.broadcast(
                                {"type": "brief_compiled", "brief": active_hub.context, "source": f"file:{name}"}
                            )
                            await active_hub.broadcast(active_hub.state_payload())
                            await active_hub.broadcast(
                                {"type": "status_log", "message": f"Indexed {name} ({count} chunks).", "level": "info"}
                            )
                    except Exception as exc:
                        logger.warning("Document import failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Document import failed: {exc}", "level": "error"}
                        )

                elif mtype == "import_url":
                    url = str(msg.get("url", "")).strip()
                    await active_hub.broadcast(
                        {"type": "status_log", "message": f"Fetching {url}...", "level": "info"}
                    )
                    try:
                        resolved_url, text = await asyncio.to_thread(fetch_url_text, url)
                        if text.strip():
                            count = await asyncio.to_thread(
                                index_document_text,
                                active_hub.storage,
                                resolved_url,
                                text,
                                "url",
                                resolved_url,
                            )
                            active_hub.context = (
                                f"{active_hub.context.strip()}\n\n--- {resolved_url} ---\n{text[:8000]}"
                                if active_hub.context.strip()
                                else text[:8000]
                            )
                            active_hub._save_config()
                            active_hub._schedule_embeddings_backfill()
                            sources = await asyncio.to_thread(active_hub.storage.list_sources)
                            await active_hub.broadcast({"type": "sources_list", "sources": sources})
                            await active_hub.broadcast(
                                {"type": "brief_compiled", "brief": active_hub.context, "source": "url"}
                            )
                            await active_hub.broadcast(
                                {"type": "status_log", "message": f"Indexed URL ({count} chunks).", "level": "info"}
                            )
                    except Exception as exc:
                        logger.warning("URL import failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"URL import failed: {exc}", "level": "error"}
                        )

                elif mtype == "import_ics":
                    content = str(msg.get("content", ""))
                    try:
                        events = parse_ics_events(content)
                        if not events:
                            await active_hub.broadcast(
                                {"type": "status_log", "message": "No calendar events found in .ics file.", "level": "info"}
                            )
                        else:
                            for ev in events[:10]:
                                brief_parts = [f"Meeting: {ev.get('summary', '')}"]
                                if ev.get("start"):
                                    brief_parts.append(f"Time: {ev['start']}")
                                if ev.get("location"):
                                    brief_parts.append(f"Location: {ev['location']}")
                                if ev.get("description"):
                                    brief_parts.append(f"\nAgenda / Details:\n{ev['description']}")
                                await asyncio.to_thread(
                                    active_hub.storage.save_profile,
                                    {
                                        "name": ev["summary"][:80],
                                        "context": "\n".join(brief_parts),
                                        "profile": active_hub.profile,
                                        "tone": active_hub.tone,
                                    },
                                )
                            profiles = await asyncio.to_thread(active_hub.storage.list_profiles)
                            await active_hub.broadcast({"type": "profiles_list", "profiles": profiles})
                            await active_hub.broadcast(
                                {"type": "status_log", "message": f"Imported {min(len(events), 10)} calendar event(s) as Prep Profiles.", "level": "info"}
                            )
                    except Exception as exc:
                        logger.warning("ICS import failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Calendar import failed: {exc}", "level": "error"}
                        )

                elif mtype == "index_folder":
                    repo = str(msg.get("repoPath", "")).strip()
                    if repo and os.path.isdir(repo):
                        active_hub.repo_path = repo
                        active_hub._save_config()
                        folder_name = os.path.basename(repo) or repo
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Indexing folder: {folder_name}...", "level": "info"}
                        )
                        try:
                            chunk_count = await asyncio.to_thread(index_repository, active_hub.storage, repo)
                            active_hub._git_ctx_cache = ("", 0.0, "")
                            asyncio.create_task(asyncio.to_thread(active_hub._get_cached_git_context))
                            active_hub._schedule_embeddings_backfill()
                            sources = await asyncio.to_thread(active_hub.storage.list_sources)
                            await active_hub.broadcast({"type": "sources_list", "sources": sources})
                            await active_hub.broadcast(active_hub.state_payload())
                            await active_hub.broadcast(
                                {
                                    "type": "status_log",
                                    "message": f"Indexed {folder_name} ({chunk_count} chunks ready).",
                                    "level": "info",
                                }
                            )
                        except Exception as exc:
                            logger.exception("Folder indexing failed: %s", exc)
                            await active_hub.broadcast(
                                {"type": "status_log", "message": f"Folder index failed: {exc}", "level": "error"}
                            )

                elif mtype == "import_github_pr":
                    pr_ref = str(msg.get("prRef", ""))
                    repo = str(msg.get("repoPath", "")) or active_hub.repo_path
                    await active_hub.broadcast(
                        {"type": "status_log", "message": f"Fetching PR {pr_ref} via gh CLI...", "level": "info"}
                    )
                    try:
                        pr_text = await asyncio.to_thread(fetch_github_pr, pr_ref, repo)
                        await asyncio.to_thread(
                            index_document_text, active_hub.storage, f"PR {pr_ref}", pr_text, "pr"
                        )
                        active_hub.context = (
                            f"{active_hub.context.strip()}\n\n{pr_text}"
                            if active_hub.context.strip()
                            else pr_text
                        )
                        active_hub._save_config()
                        active_hub._sync_stt_settings()
                        active_hub._schedule_embeddings_backfill()
                        sources = await asyncio.to_thread(active_hub.storage.list_sources)
                        await active_hub.broadcast({"type": "sources_list", "sources": sources})
                        await active_hub.broadcast(
                            {"type": "brief_compiled", "brief": active_hub.context, "source": "github-pr"}
                        )
                        await active_hub.broadcast(active_hub.state_payload())
                    except Exception as exc:
                        logger.warning("PR import failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"PR import failed: {exc}", "level": "error"}
                        )

                elif mtype == "compile_brief":
                    repo = str(msg.get("repoPath", "")) or active_hub.repo_path
                    extra = str(msg.get("extraNotes", ""))
                    active_hub.repo_path = repo
                    await active_hub.broadcast(
                        {"type": "status_log", "message": "Compiling brief...", "level": "info"}
                    )
                    try:
                        if repo and os.path.isdir(repo):
                            await asyncio.to_thread(index_repository, active_hub.storage, repo)
                        brief, source = await active_hub.ai.compile_brief(repo, extra)
                        active_hub.context = brief
                        active_hub._save_config()
                        active_hub._sync_stt_settings()
                        active_hub._schedule_embeddings_backfill()
                        sources = await asyncio.to_thread(active_hub.storage.list_sources)
                        await active_hub.broadcast({"type": "sources_list", "sources": sources})
                        await active_hub.broadcast(
                            {"type": "brief_compiled", "brief": brief, "source": source}
                        )
                        await active_hub.broadcast(active_hub.state_payload())
                    except Exception as exc:
                        logger.exception("Brief compile failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Brief compile failed: {exc}", "level": "error"}
                        )

                elif mtype == "start_listening":
                    try:
                        await active_hub._ensure_meeting()
                        active_hub.start_listening()
                        await active_hub.broadcast(active_hub.state_payload())
                        await active_hub.broadcast(
                            {"type": "status_log", "message": "Listening to meeting audio...", "level": "info"}
                        )
                    except Exception as exc:
                        logger.exception("Audio start failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Audio start failed: {exc}", "level": "error"}
                        )

                elif mtype == "stop_listening":
                    active_hub.stop_listening()
                    await active_hub.broadcast(active_hub.state_payload())
                    await active_hub.broadcast(
                        {"type": "status_log", "message": "Stopped listening.", "level": "info"}
                    )
                    asyncio.create_task(active_hub._auto_summarize_if_needed())

                elif mtype == "trigger_answer":
                    await active_hub.trigger_answer(
                        msg.get("question"),
                        str(msg.get("mode", active_hub.default_mode)),
                        image_base64=msg.get("imageBase64"),
                        concise=bool(msg.get("concise", False)),
                    )

                elif mtype == "clear_transcript":
                    if active_hub.active_answer_task and not active_hub.active_answer_task.done():
                        active_hub.active_answer_task.cancel()
                    await active_hub._auto_summarize_if_needed()
                    if active_hub.meeting_id:
                        await asyncio.to_thread(active_hub.storage.end_meeting, active_hub.meeting_id)
                    active_hub.meeting_id = None
                    active_hub.recent_transcripts.clear()
                    active_hub.full_transcript.clear()
                    active_hub.last_them_text = ""
                    active_hub.running_summary = ""
                    active_hub.live_insights = ""
                    active_hub.meeting_summary = ""
                    active_hub.follow_up_draft = ""
                    active_hub._last_insights_turn_count = 0
                    await active_hub.broadcast({"type": "transcript_cleared"})

                elif mtype == "generate_summary":
                    await active_hub.broadcast(
                        {"type": "status_log", "message": "Generating meeting notes & summary...", "level": "info"}
                    )
                    try:
                        summary = await active_hub.ai.generate_meeting_summary(
                            active_hub.full_transcript, active_hub.context
                        )
                        active_hub.meeting_summary = summary
                        if active_hub.meeting_id:
                            await asyncio.to_thread(
                                active_hub.storage.update_meeting_summary,
                                active_hub.meeting_id,
                                summary,
                                active_hub.follow_up_draft,
                            )
                        await active_hub.broadcast({"type": "summary_ready", "summary": summary})
                        await active_hub.broadcast(
                            {"type": "status_log", "message": "Meeting summary saved.", "level": "info"}
                        )
                    except Exception as exc:
                        logger.exception("Summary generation failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Summary failed: {exc}", "level": "error"}
                        )

                elif mtype == "generate_follow_up":
                    try:
                        draft = await active_hub.ai.generate_follow_up_draft(
                            active_hub.meeting_summary, active_hub.meeting_title or "our meeting"
                        )
                        active_hub.follow_up_draft = draft
                        if active_hub.meeting_id:
                            await asyncio.to_thread(
                                active_hub.storage.update_meeting_summary,
                                active_hub.meeting_id,
                                active_hub.meeting_summary,
                                draft,
                            )
                        await active_hub.broadcast({"type": "follow_up_ready", "followUp": draft})
                    except Exception as exc:
                        logger.warning("Follow-up draft failed: %s", exc)
                        await active_hub.broadcast(
                            {"type": "status_log", "message": f"Follow-up failed: {exc}", "level": "error"}
                        )

                elif mtype == "list_meetings":
                    query = str(msg.get("query", ""))
                    rows = await asyncio.to_thread(active_hub.storage.list_meetings, query)
                    await ws.send_text(json.dumps({"type": "meetings_list", "meetings": rows}))

                elif mtype == "get_meeting":
                    mid = str(msg.get("meetingId", ""))
                    item = await asyncio.to_thread(active_hub.storage.get_meeting, mid)
                    await ws.send_text(json.dumps({"type": "meeting_detail", "meeting": item}))

                elif mtype == "delete_meeting":
                    mid = str(msg.get("meetingId", ""))
                    await asyncio.to_thread(active_hub.storage.delete_meeting, mid)
                    rows = await asyncio.to_thread(active_hub.storage.list_meetings, "")
                    await active_hub.broadcast({"type": "meetings_list", "meetings": rows})

        except WebSocketDisconnect:
            active_hub.clients.discard(ws)

    return app


app = create_app()


def main() -> None:
    import socket

    parser = argparse.ArgumentParser(description="Xavi Sidecar Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("XAVI_PORT", "0")))
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind((args.host, args.port))
    sock.listen(128)
    actual_port = sock.getsockname()[1]

    config = uvicorn.Config(app, host=args.host, port=actual_port, log_level="warning")
    server = uvicorn.Server(config)

    async def _serve() -> None:
        print(json.dumps({"event": "ready", "port": actual_port}), flush=True)
        await server.serve(sockets=[sock])

    try:
        asyncio.run(_serve())
    finally:
        sock.close()


if __name__ == "__main__":
    main()
