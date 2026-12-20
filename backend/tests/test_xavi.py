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
                self.assertEqual(updated["profile"], "client")
                self.assertEqual(updated["meetingTitle"], "Q4 Review")

                cfg = store.load_config()
                self.assertEqual(cfg["context"], "Revenue grew 20 percent.")


if __name__ == "__main__":
    unittest.main()
