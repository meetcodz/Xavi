"""Isolated automated test suite for Xavi backend (never mutates real user data)."""

import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock

import numpy as np

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ai_engine import MeetingAIEngine
from audio_capture import (
    drain_queue,
    list_loopback_devices,
    list_mic_devices,
    resample_to_16k_mono,
)
from retrieval import (
    chunk_text_lines,
    fetch_github_pr,
    has_specific_context_overlap,
    index_document_text,
    is_generic_definition_question,
    is_small_talk,
    needs_repo_git_context,
    retrieve_windowed_code,
)
from server import CopilotHub, create_app
from storage import XaviStorage
from stt_engine import (
    is_echo_duplicate,
    is_ignorable_utterance,
    is_question_or_prompt,
)


class _FakeProvider:
    name = "fake"

    def __init__(self, chunks: list[str], summary_text: str = "## Key Takeaways\n- Done"):
        self._chunks = chunks
        self._summary_text = summary_text

    @property
    def is_available(self) -> bool:
        return True

    async def stream_chat(self, *args, **kwargs):
        for c in self._chunks:
            yield c

    async def generate_text(self, *args, **kwargs) -> str:
        return self._summary_text


class TestFiltersAudioAndRetrieval(unittest.TestCase):
    def test_ignorable_utterance_filters_filler(self):
        for phrase in ("yeah", "Okay.", "Got it", "makes sense", "uh-huh", "thanks"):
            self.assertTrue(is_ignorable_utterance(phrase), phrase)

    def test_ignorable_utterance_keeps_questions(self):
        for phrase in ("Okay?", "Why did we switch to WebSockets?", "Tell me more about auth"):
            self.assertFalse(is_ignorable_utterance(phrase), phrase)

    def test_question_or_prompt_detection(self):
        self.assertTrue(is_question_or_prompt("Can you walk me through that?"))
        self.assertTrue(is_question_or_prompt("Any blockers on the release"))
        self.assertFalse(is_question_or_prompt("I grabbed coffee earlier today."))

    def test_echo_dedup_catches_speaker_bleed(self):
        self.assertTrue(
            is_echo_duplicate(
                "So what is the timeline for shipping this",
                "So what is the timeline for shipping this?",
            )
        )
        self.assertFalse(
            is_echo_duplicate(
                "We should be good to deploy tomorrow morning",
                "What is the timeline for shipping this?",
            )
        )

    def test_resample_48k_stereo_to_16k_mono(self):
        t = np.linspace(0, 0.5, 24000, endpoint=False, dtype=np.float32)
        mono = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([mono, mono]).reshape(-1)
        out = resample_to_16k_mono(stereo, 48000, 2)
        self.assertEqual(out.dtype, np.float32)
        self.assertAlmostEqual(len(out), 8000, delta=10)

    def test_drain_queue(self):
        import queue

        q: queue.Queue = queue.Queue()
        q.put(np.zeros(4))
        q.put(np.zeros(4))
        drain_queue(q)
        self.assertTrue(q.empty())

    def test_fetch_github_pr_blocks_flag_injection(self):
        with self.assertRaises(ValueError):
            fetch_github_pr("--web")
        with self.assertRaises(ValueError):
            fetch_github_pr("--template={{.title}}")

    def test_retrieve_windowed_code_returns_matching_function_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = [f"// header comment {i}" for i in range(120)]
            lines.append("export function calculateQuantumTax(amount: number) {")
            lines.append("  return amount * 0.18;")
            lines.append("}")
            fpath = os.path.join(tmp, "billing.ts")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            out = retrieve_windowed_code(tmp, "calculateQuantumTax", min_score=1)
            self.assertIn("calculateQuantumTax", out)
            self.assertNotIn("header comment 0", out)

    def test_list_audio_devices_shape(self):
        for devices in (list_loopback_devices(), list_mic_devices()):
            self.assertIsInstance(devices, list)
            for d in devices:
                self.assertIn("index", d)
                self.assertIn("name", d)


class TestStorageAndChunking(unittest.TestCase):
    def test_sqlite_meetings_and_fts_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = XaviStorage(
                db_path=os.path.join(tmp, "xavi.db"),
                config_path=os.path.join(tmp, "config.json"),
            )
            mid = store.create_meeting("Auth Architecture Sync", "pr_review", "JWT notes")
            store.append_utterance(mid, "Them", "Why did we replace session cookies with JWT?")
            store.append_utterance(mid, "You", "For stateless horizontal scaling.")
            store.update_meeting_summary(mid, "## Key Takeaways\n- Moving to JWT tokens")

            found = store.list_meetings("cookies")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["id"], mid)

            detail = store.get_meeting(mid)
            self.assertIsNotNone(detail)
            self.assertEqual(len(detail["utterances"]), 2)

            store.delete_meeting(mid)
            self.assertEqual(store.list_meetings(""), [])

    def test_chunk_indexing_and_fts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = XaviStorage(
                db_path=os.path.join(tmp, "xavi.db"),
                config_path=os.path.join(tmp, "config.json"),
            )
            chunks = chunk_text_lines("guide.md", "\n".join(f"line {i} alpha" for i in range(60)))
            self.assertGreaterEqual(len(chunks), 2)
            index_document_text(store, "runbook.md", "Restart redis cluster if memory exceeds 80 percent.")
            hits = store.search_chunks("redis cluster memory")
            self.assertEqual(len(hits), 1)
            self.assertIn("redis", hits[0]["content"].lower())
            # Pure filler/small-talk query must not match unrelated chunks via stopwords
            self.assertEqual(store.search_chunks("Hey how are you doing today?"), [])

    def test_intent_gating_separates_general_and_context_questions(self):
        self.assertTrue(is_small_talk("Hey, how are you?"))
        self.assertTrue(is_small_talk("Good morning everyone!"))
        self.assertFalse(is_small_talk("Hey, how are you? What changed in the PR?"))

        self.assertFalse(needs_repo_git_context("can you explain what is API meet?"))
        self.assertTrue(needs_repo_git_context("What changed in your PR?"))
        self.assertTrue(needs_repo_git_context("Why did we add observed generations?"))

        self.assertTrue(is_generic_definition_question("can you explain what is API meet?"))
        brief = "Added reconciliation block to recurring run API with observed generation."
        self.assertFalse(has_specific_context_overlap("can you explain what is API meet?", brief))
        self.assertTrue(has_specific_context_overlap("what is observed generation?", brief))

        with tempfile.TemporaryDirectory() as tmp:
            store = XaviStorage(
                db_path=os.path.join(tmp, "xavi.db"),
                config_path=os.path.join(tmp, "config.json"),
            )
            index_document_text(
                store,
                "recurring_run_api.md",
                "The recurring run API tracks reconciliation state via observed generation.",
            )
            hub = CopilotHub(storage=store, ws_token="secret-token")
            hub.context = brief

            ctx, snippets, _ = asyncio.run(hub._build_retrieved_context("Hey, how are you?", "context"))
            self.assertEqual(ctx, "")
            self.assertEqual(snippets, "")

            ctx, snippets, _ = asyncio.run(
                hub._build_retrieved_context("can you explain what is API meet?", "context")
            )
            self.assertEqual(ctx, "")
            self.assertEqual(snippets, "")

            ctx, snippets, _ = asyncio.run(
                hub._build_retrieved_context("What is observed generation?", "context")
            )
            self.assertEqual(ctx, brief)
            self.assertIn("observed generation", snippets.lower())

            ctx, snippets, _ = asyncio.run(
                hub._build_retrieved_context("Explain what the API does in our PR", "context")
            )
            self.assertEqual(ctx, brief)
            self.assertIn("reconciliation", snippets.lower())

    def test_stream_answer_omits_notes_section_when_empty(self):
        captured: list[str] = []

        class _CapturingProvider(_FakeProvider):
            async def stream_chat(self, system_prompt, user_prompt, **kwargs):
                captured.append(system_prompt)
                yield "HOW_TO_SAY: Simple.\nWHAT_TO_SAY: An API lets two apps talk."

        engine = MeetingAIEngine(api_key="")
        engine.gemini = _CapturingProvider([])

        async def run():
            async for _ in engine.stream_answer("What is an API?", "", [], "conversational"):
                pass

        asyncio.run(run())
        self.assertEqual(len(captured), 1)
        self.assertNotIn("OPTIONAL REFERENCE NOTES", captured[0])


class TestEngineParsingAndHub(unittest.TestCase):
    def test_stream_answer_handles_markdown_markers(self):
        engine = MeetingAIEngine(api_key="")
        engine.gemini = _FakeProvider([
            "**HOW_TO_SAY:** Stay calm ",
            "and direct.\n**WHAT_TO_SAY:** We're set to ",
            "ship tomorrow.",
        ])

        async def run():
            how_out = None
            parts = []
            async for how, delta in engine.stream_answer("Ready?", "Ctx", [], "confident"):
                if how:
                    how_out = how
                if delta:
                    parts.append(delta)
            return how_out, "".join(parts)

        how_out, what = asyncio.run(run())
        self.assertEqual(how_out, "Stay calm and direct.")
        self.assertEqual(what, "We're set to ship tomorrow.")

    def test_stream_answer_fallback_without_markers(self):
        engine = MeetingAIEngine(api_key="")
        engine.gemini = _FakeProvider(["Just tell them tests are green."])

        async def run():
            parts = []
            async for _, delta in engine.stream_answer("Status?", "", [], "conversational"):
                if delta:
                    parts.append(delta)
            return "".join(parts)

        self.assertEqual(asyncio.run(run()), "Just tell them tests are green.")

    def test_hub_questions_only_and_echo_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = XaviStorage(
                db_path=os.path.join(tmp, "xavi.db"),
                config_path=os.path.join(tmp, "config.json"),
            )
            hub = CopilotHub(storage=store, ws_token="secret-token")
            hub.auto_trigger_mode = "questions"
            hub.trigger_answer = AsyncMock()

            asyncio.run(hub._handle_turn_complete("Them", "So yesterday I worked on the CSS layout."))
            hub.trigger_answer.assert_not_called()

            asyncio.run(hub._handle_turn_complete("Them", "What changed in the login flow?"))
            hub.trigger_answer.assert_called_once()

            # Echoed speaker audio picked up by mic must be dropped
            before_count = len(hub.full_transcript)
            asyncio.run(hub._handle_turn_complete("You", "What changed in the login flow"))
            self.assertEqual(len(hub.full_transcript), before_count)


class TestSecureWebSocket(unittest.TestCase):
    def _make_app(self, tmp: str):
        store = XaviStorage(
            db_path=os.path.join(tmp, "xavi.db"),
            config_path=os.path.join(tmp, "config.json"),
        )
        ai = MeetingAIEngine(api_key="")
        ai.gemini = _FakeProvider(["HOW_TO_SAY: Direct\nWHAT_TO_SAY: We ship Friday."])
        hub = CopilotHub(storage=store, ai=ai, ws_token="test-secret-123")
        return create_app(hub), store

    def test_rejects_missing_token_and_bad_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._make_app(tmp)
            client = TestClient(app)

            self.assertEqual(client.get("/health").json(), {"ok": True})

            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect("/ws"):
                    pass

            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect(
                    "/ws?token=test-secret-123",
                    headers={"origin": "https://evil.example.com"},
                ):
                    pass

    def test_authenticated_roundtrip_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, store = self._make_app(tmp)
            client = TestClient(app)
            with client.websocket_connect(
                "/ws?token=test-secret-123",
                headers={"origin": "http://localhost:5173"},
            ) as ws:
                init = ws.receive_json()
                self.assertEqual(init["type"], "state")
                self.assertIn("autoTriggerMode", init)
                self.assertNotIn("hasAntigravity", init)
                # Consume initial sources_list & profiles_list pushes
                self.assertEqual(ws.receive_json()["type"], "sources_list")
                self.assertEqual(ws.receive_json()["type"], "profiles_list")

                ws.send_json({
                    "type": "set_context",
                    "meetingTitle": "Q4 Review",
                    "context": "Revenue grew 20 percent.",
                    "tone": "confident",
                    "profile": "client",
                    "defaultMode": "context",
                    "autoTriggerMode": "questions",
                    "provider": "gemini",
                    "repoPath": "",
                })
                updated = ws.receive_json()
                while updated["type"] != "state":
                    updated = ws.receive_json()
                self.assertEqual(updated["profile"], "client")
                self.assertEqual(updated["meetingTitle"], "Q4 Review")

                cfg = store.load_config()
                self.assertEqual(cfg["context"], "Revenue grew 20 percent.")


class TestNewCapabilities(unittest.TestCase):
    def test_prep_profiles_sources_suggestions_and_hybrid_rrf(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = XaviStorage(
                db_path=os.path.join(tmp, "xavi.db"),
                config_path=os.path.join(tmp, "config.json"),
            )
            # Prep profiles CRUD
            prof = store.save_profile({
                "name": "System Design Interview",
                "context": "Talk through caching and backpressure cleanly.",
                "profile": "interview",
                "tone": "technical",
                "provider": "openai",
                "openaiBaseUrl": "https://api.groq.com/openai/v1",
                "openaiModel": "llama-3.3-70b-versatile",
            })
            self.assertEqual(len(store.list_profiles()), 1)
            self.assertEqual(store.get_profile(prof["id"])["provider"], "openai")
            store.delete_profile(prof["id"])
            self.assertEqual(store.list_profiles(), [])

            # Indexed sources + delete cascade
            from retrieval import index_document_text
            index_document_text(store, "design.md", "Observed generation prevents stale status rows.")
            sources = store.list_sources()
            self.assertEqual(len(sources), 1)
            self.assertGreaterEqual(sources[0]["chunk_count"], 1)

            # Hybrid RRF finds semantically close chunk even when keywords differ completely
            hits = store.search_chunks("observed generation")
            cid = hits[0]["id"]
            store.save_embeddings("test-emb", [(cid, [1.0, 0.0, 0.0])])
            sem_hits = store.hybrid_search_chunks(
                "outdated UI indicator",
                query_vec=[0.99, 0.1, 0.0],
                model="test-emb",
            )
            self.assertEqual(len(sem_hits), 1)
            self.assertEqual(sem_hits[0]["id"], cid)

            store.delete_source(sources[0]["id"])
            self.assertEqual(store.list_sources(), [])
            self.assertEqual(store.search_chunks("observed generation"), [])

            # Suggestions saved & returned with meeting detail
            mid = store.create_meeting("Interview", "interview", "")
            store.append_suggestion(
                mid, "What is an API?", "Keep it simple.", "It lets two apps talk.",
                source="general", citations=[], ttft_ms=320,
            )
            store.update_meeting_insights(mid, "- Follow up on latency benchmark")
            detail = store.get_meeting(mid)
            self.assertEqual(len(detail["suggestions"]), 1)
            self.assertEqual(detail["suggestions"][0]["ttft_ms"], 320)
            self.assertIn("latency benchmark", detail["live_insights"])

    def test_docx_ics_and_url_ssrf_guard(self):
        import io
        import zipfile
        from retrieval import (
            _validate_public_http_url,
            extract_text_from_docx_bytes,
            parse_ics_events,
        )

        # Synthetic minimal DOCX
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Hello from DOCX brief</w:t></w:r></w:p></w:body></w:document>',
            )
        self.assertIn("Hello from DOCX brief", extract_text_from_docx_bytes(buf.getvalue()))

        # Calendar ICS parser
        ics = (
            "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n"
            "SUMMARY:Backend Interview\r\n"
            "DTSTART:20261225T100000Z\r\n"
            "DESCRIPTION:Discuss API design\\, caching\\n and tradeoffs\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n"
        )
        events = parse_ics_events(ics)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["summary"], "Backend Interview")
        self.assertIn("caching", events[0]["description"])

        # SSRF blocks local/private/non-http URLs
        for bad_url in (
            "http://127.0.0.1:8000/secret",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data",
            "file:///C:/Windows/win.ini",
        ):
            with self.assertRaises(ValueError, msg=bad_url):
                _validate_public_http_url(bad_url)

    def test_openai_compatible_sse_and_interview_prompt(self):
        from llm_providers import OpenAICompatibleProvider

        prov = OpenAICompatibleProvider(
            base_url="http://localhost:1234/v1", api_key="", model="local-model"
        )
        self.assertTrue(prov.is_available)  # localhost allowed without key
        cloud = OpenAICompatibleProvider(
            base_url="https://api.groq.com/openai/v1", api_key="", model="llama-3.3-70b-versatile"
        )
        self.assertFalse(cloud.is_available)

        ai = MeetingAIEngine(api_key="")
        prompt = ai.build_system_prompt("technical", "interview", False, "")
        self.assertNotIn("OPTIONAL REFERENCE NOTES", prompt)
        self.assertIn("NOT reading a cheat sheet", prompt)
        self.assertIn("Avoid stiff, clunky, overly techy phrasing", prompt)

    def test_silero_vad_gate_handles_silence_and_configure(self):
        from stt_engine import SharedWhisperHolder, SileroVADGate

        gate = SileroVADGate()
        silence = np.zeros(1600, dtype=np.float32)
        self.assertFalse(gate.is_speech(silence, 0.0))

        holder = SharedWhisperHolder()
        holder.configure(model_name="small.en")
        self.assertEqual(holder.model_name, "small.en")

    def test_hub_refresh_probes_broadcasts_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = XaviStorage(
                db_path=os.path.join(tmp, "xavi.db"),
                config_path=os.path.join(tmp, "config.json"),
            )
            hub = CopilotHub(storage=store, ws_token="t")
            fake_ws = AsyncMock()
            hub.clients.add(fake_ws)
            asyncio.run(hub.refresh_probes())
            fake_ws.send_text.assert_called()


if __name__ == "__main__":
    unittest.main()
