"""Automated test suite for Xavi backend."""

import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROJECT_ROOT = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv(os.path.join(BACKEND_DIR, ".env"))

from ai_engine import MeetingAIEngine, _retrieve_relevant_code
from audio_capture import list_loopback_devices, list_mic_devices
from server import CopilotHub, app
from stt_engine import is_ignorable_utterance


class TestXaviFiltersAndSearch(unittest.TestCase):
    def test_ignorable_utterance_filters_filler(self):
        for phrase in ("yeah", "Okay.", "Got it", "makes sense", "uh-huh", "thanks"):
            self.assertTrue(is_ignorable_utterance(phrase), f"Should ignore: {phrase}")

    def test_ignorable_utterance_keeps_questions_and_substance(self):
        for phrase in (
            "Okay?",
            "Why did we switch to WebSockets?",
            "Can you walk through the architecture?",
        ):
            self.assertFalse(is_ignorable_utterance(phrase), f"Should keep: {phrase}")

    def test_retrieve_relevant_code_skips_ignored_dirs(self):
        out = _retrieve_relevant_code(PROJECT_ROOT, "setContentProtection overlayWindow")
        self.assertIn("### File: electron\\main.ts", out)
        self.assertNotIn("### File: node_modules", out)
        self.assertNotIn("### File: .venv", out)

    def test_list_audio_devices_shape(self):
        for devices in (list_loopback_devices(), list_mic_devices()):
            self.assertIsInstance(devices, list)
            for d in devices:
                self.assertIn("index", d)
                self.assertIn("name", d)


class TestCopilotHubTurns(unittest.TestCase):
    def test_you_turn_does_not_trigger_answer(self):
        hub = CopilotHub()
        hub.trigger_answer = AsyncMock()
        asyncio.run(hub._handle_turn_complete("You", "So we use WASAPI loopback here."))
        hub.trigger_answer.assert_not_called()
        self.assertIn("You: So we use WASAPI loopback here.", hub.full_transcript)

    def test_them_filler_does_not_trigger_answer(self):
        hub = CopilotHub()
        hub.skip_filler = True
        hub.trigger_answer = AsyncMock()
        asyncio.run(hub._handle_turn_complete("Them", "Makes sense."))
        hub.trigger_answer.assert_not_called()

    def test_them_question_triggers_answer(self):
        hub = CopilotHub()
        hub.trigger_answer = AsyncMock()
        asyncio.run(hub._handle_turn_complete("Them", "How does Xavi hide from screen share?"))
        hub.trigger_answer.assert_called_once()


class TestLiveGeminiOutputs(unittest.TestCase):
    def setUp(self):
        self.engine = MeetingAIEngine()
        if not self.engine.has_key:
            self.skipTest("GEMINI_API_KEY not configured")

    def test_stream_fast_answer_format(self):
        async def run():
            how_cue = None
            what_parts = []
            async for how, delta in self.engine.stream_fast_answer(
                "How does Xavi stay hidden during screen sharing?",
                "Xavi uses Electron setContentProtection(true) and DWM non-client stripping.",
                [],
                "conversational",
            ):
                if how:
                    how_cue = how
                if delta:
                    what_parts.append(delta)
            return how_cue, "".join(what_parts)

        how_cue, what = asyncio.run(run())
        self.assertTrue(how_cue)
        self.assertTrue(len(what) > 15)
        for banned in ("cleanly", "centrally", "successfully", "fully on track"):
            self.assertNotIn(banned, what.lower())

    def test_generate_meeting_summary_sections(self):
        async def run():
            return await self.engine.generate_meeting_summary(
                [
                    "Them: Let's target Friday for the beta release.",
                    "You: Sounds good, I will finalize the installer by Thursday.",
                ],
                "Xavi v0.2 release planning",
            )

        summary = asyncio.run(run())
        self.assertIn("Key Takeaways", summary)
        self.assertIn("Action Items", summary)

    def test_concise_standup_reply_is_short(self):
        async def run():
            parts = []
            async for _, delta in self.engine.stream_fast_answer(
                "Any blockers on the release?",
                "Auth fix is merged; waiting on QA sign-off.",
                [],
                "confident",
                profile="standup",
                concise=True,
            ):
                if delta:
                    parts.append(delta)
            return "".join(parts).strip()

        reply = asyncio.run(run())
        self.assertTrue(len(reply) > 5)
        self.assertLessEqual(len(reply.split()), 50)


class TestWebSocketIntegration(unittest.TestCase):
    def test_ws_state_and_context_roundtrip(self):
        client = TestClient(app)
        with client.websocket_connect("/ws") as ws:
            init = ws.receive_json()
            self.assertEqual(init["type"], "state")
            self.assertIn("profile", init)
            self.assertIn("audioDevices", init)
            self.assertIn("provider", init)
            self.assertIn("ollamaModels", init)

            ws.send_json({
                "type": "set_context",
                "context": "Testing Xavi WebSocket flow.",
                "tone": "confident",
                "profile": "client",
                "provider": "gemini",
                "repoPath": "",
            })
            updated = ws.receive_json()
            self.assertEqual(updated["type"], "state")
            self.assertEqual(updated["profile"], "client")
            self.assertEqual(updated["tone"], "confident")
            self.assertEqual(updated["provider"], "gemini")


if __name__ == "__main__":
    unittest.main()
