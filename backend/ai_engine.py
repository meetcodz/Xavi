"""Xavi AI Engine: Unified Gemini/Ollama streaming, context grounding, and meeting intelligence."""

import asyncio
import re
from typing import AsyncGenerator

from llm_providers import GeminiProvider, LLMProvider, OllamaProvider
from logger import setup_logger
from retrieval import (
    collect_git_context,
    fetch_github_pr,
    retrieve_windowed_code,
)

logger = setup_logger("xavi.ai")

TONE_INSTRUCTIONS = {
    "conversational": "Natural, relaxed spoken English — use contractions (we're, it's, didn't), short clauses, and everyday words like talking to a teammate.",
    "confident": "Crisp, grounded, and decisive — answer in the first 8 words, skip hedging, and own the tradeoff.",
    "technical": "Sharp engineering peer — name exact mechanisms and tradeoffs plainly without sounding like a textbook.",
    "collaborative": "Warm, open, and constructive — validate their point briefly, share yours, and invite alignment.",
}

PROFILE_INSTRUCTIONS = {
    "general": "General meeting: sound like an engaged human teammate. Keep it clear and conversational.",
    "standup": "Daily standup: 1-2 short punchy sentences covering progress, blockers, and next step.",
    "pr_review": "Code / PR review: explain the 'why' behind your approach, the key tradeoff, and how it's verified.",
    "client": "Client / stakeholder call: focus on outcome, clarity, and timeline confidence without internal jargon.",
    "interview": "Interview / deep dive: lead with the direct answer, then give one concrete reason or example.",
}

_WHAT_MARKER_RE = re.compile(r"\*{0,2}WHAT_TO_SAY\s*:\*{0,2}", re.IGNORECASE)
_HOW_PREFIX_RE = re.compile(r"\*{0,2}HOW_TO_SAY\s*:\*{0,2}", re.IGNORECASE)


class MeetingAIEngine:
    """Orchestrates live spoken coaching, brief compilation, history compression, and summaries."""

    def __init__(
        self,
        api_key: str = "",
        provider: str = "gemini",
        ollama_url: str = "http://localhost:11434",
        ollama_model: str = "llama3.2",
    ) -> None:
        self.gemini = GeminiProvider(api_key=api_key)
        self.ollama = OllamaProvider(base_url=ollama_url, model=ollama_model)
        self.provider = provider if provider in ("gemini", "ollama") else "gemini"

    @property
    def api_key(self) -> str:
        return self.gemini.api_key

    def set_api_key(self, api_key: str) -> None:
        self.gemini.update_api_key(api_key)

    @property
    def ollama_model(self) -> str:
        return self.ollama.model

    @ollama_model.setter
    def ollama_model(self, model: str) -> None:
        self.ollama.model = model.strip() or "llama3.2"

    @property
    def has_key(self) -> bool:
        return self.gemini.is_available

    @property
    def active_provider(self) -> LLMProvider:
        return self.ollama if self.provider == "ollama" else self.gemini

    @property
    def is_ready(self) -> bool:
        return self.active_provider.is_available

    async def list_ollama_models(self) -> list[str]:
        return await self.ollama.list_models()

    async def compile_brief(
        self, repo_path: str, extra_notes: str = ""
    ) -> tuple[str, str]:
        git_ctx = await asyncio.to_thread(collect_git_context, repo_path)
        code_ctx = await asyncio.to_thread(
            retrieve_windowed_code,
            repo_path,
            extra_notes or "main server app",
            8000,
            0,
        )

        prompt = (
            "Prepare a concise live meeting brief based on the material below:\n"
            "1. Main topic / changes & why (2-3 bullets)\n"
            "2. Key decisions & tradeoffs\n"
            "3. Risks, open items, or verification done\n"
            "4. Likely questions & short natural talking points\n\n"
        )
        if extra_notes.strip():
            prompt += f"Notes:\n{extra_notes.strip()}\n\n"
        if git_ctx:
            prompt += f"Git context:\n{git_ctx}\n\n"
        if code_ctx:
            prompt += f"Relevant files:\n{code_ctx}\n"
        elif not extra_notes.strip() and not git_ctx:
            return ("Select a folder or paste meeting notes first.", "none")

        if not self.is_ready:
            return (
                git_ctx or code_ctx or extra_notes,
                "local-only (configure API key or switch to Ollama)",
            )

        text = await self.active_provider.generate_text(
            prompt, temperature=0.25, thinking_budget=0
        )
        return (text, f"{self.active_provider.name}-brief")

    async def stream_answer(
        self,
        question: str,
        context: str,
        recent_transcript: list[str],
        tone: str,
        *,
        image_base64: str | None = None,
        running_summary: str = "",
        profile: str = "general",
        concise: bool = False,
        retrieved_context: str = "",
    ) -> AsyncGenerator[tuple[str | None, str | None], None]:
        """Streams (how_to_say, what_to_say_delta) from active LLMProvider."""
        if not self.is_ready:
            yield (
                "Add a Gemini API key in Settings or switch provider to Ollama.",
                "No AI provider configured yet.",
            )
            return

        tone_desc = TONE_INSTRUCTIONS.get(tone, TONE_INSTRUCTIONS["conversational"])
        profile_desc = PROFILE_INSTRUCTIONS.get(profile, PROFILE_INSTRUCTIONS["general"])
        length_rule = (
            "Write in 1-2 ultra-short, punchy spoken sentences (under 30 words)."
            if concise
            else "Write in natural, spoken English (2-4 short sentences, easy to read aloud)."
        )
        history = "\n".join(recent_transcript[-10:]) if recent_transcript else "(none yet)"

        merged_context_parts = [p.strip() for p in (context, retrieved_context) if p and p.strip()]
        merged_context = "\n\n".join(merged_context_parts)

        system_prompt = (
            "You are Xavi, whispering the EXACT words the user can say out loud right now in a live meeting.\n"
            f"Meeting type: {profile_desc}\n"
            f"Tone & style: {tone_desc}\n\n"
            "STEP 1 — UNDERSTAND THE REAL QUESTION (CRITICAL):\n"
            "- Read the question carefully, including minor typos or speech-to-text slips (for example, 'what is API meet?' clearly means 'what does API mean?').\n"
            "- NOT every question is about the reference notes below:\n"
            "  * Small talk / greetings (e.g., 'hey, how are you?'): reply warmly and briefly as a person. Do NOT pitch your project or PR unless they asked about your work/status.\n"
            "  * General knowledge / conceptual questions (e.g., 'what is an API?', 'explain caching', 'REST vs GraphQL'): explain the concept clearly, accurately, and in plain spoken English (a quick everyday analogy helps). Do NOT drag in the reference notes just because a generic word like 'API', 'state', or 'server' overlaps.\n"
            "  * Questions about the user's work, project, code, PR, or meeting topic: answer specifically and concretely using the reference notes — explain what problem it solves, how it works, and the key detail or tradeoff.\n"
            "- Never invent project facts that aren't in the reference notes. For general questions, answer directly from general knowledge.\n\n"
            "HOW REAL HUMANS SPEAK IN MEETINGS:\n"
            "- Directly answer what they actually asked in the very first sentence — never dodge, summarize blindly, or give a vague pitch.\n"
            "- Sound natural talking live: use contractions (we're, it's, that's, didn't, don't), short clauses, and everyday words.\n"
            "- BANNED ROBOTIC WORDS/PHRASES: 'primarily', 'cleanly', 'centrally', 'successfully', 'fully on track', 'dedicated layer', 'leverage', 'utilize', 'furthermore', 'delighted to', 'I appreciate you asking'.\n"
            f"- {length_rule} Plain text only — no markdown, no bullet lists, no code backticks, no quotation marks around the whole reply.\n\n"
            "CONTRASTING EXAMPLES:\n"
            "1) Small talk — \"Hey, how's it going?\"\n"
            "HOW_TO_SAY: Warm and brief — match their energy.\n"
            "WHAT_TO_SAY:\n"
            "Doing good, thanks! How's your week going?\n\n"
            "2) General concept — \"Can you explain what an API is?\"\n"
            "HOW_TO_SAY: Keep it simple with a quick everyday analogy.\n"
            "WHAT_TO_SAY:\n"
            "An API is basically a contract that lets two apps talk to each other. Think of it like a waiter at a restaurant — you order from the menu, the waiter tells the kitchen, and brings back the result without you needing to see how the kitchen works.\n\n"
            "3) Project-specific — \"Why did we move auth into middleware?\"\n"
            "HOW_TO_SAY: Lead with the problem it solved, then the key tradeoff.\n"
            "WHAT_TO_SAY:\n"
            "Each route was duplicating token checks, so bugs kept sneaking in. Pulling it into one middleware keeps the rules in one place, and the main tradeoff is just making sure public routes explicitly opt out.\n\n"
            "OUTPUT FORMAT (exact markers, no markdown bolding):\n"
            "HOW_TO_SAY: one short coaching cue tailored ONLY to the actual question asked\n"
            "WHAT_TO_SAY:\n"
            "<the exact natural words to say aloud>\n"
        )
        if merged_context_parts:
            system_prompt += (
                "\n=== OPTIONAL REFERENCE NOTES (USE ONLY IF THE QUESTION IS ABOUT THIS PROJECT/MEETING) ===\n"
                f"{merged_context}\n"
            )
        if running_summary.strip():
            system_prompt += f"\n=== EARLIER IN THIS MEETING ===\n{running_summary.strip()}\n"

        user_prompt = (
            f"Recent conversation:\n{history}\n\n"
            f"They just said:\n\"{question}\"\n\n"
            "Answer THAT exact question naturally right now."
        )

        buffer = ""
        sent_how = False
        in_what = False

        async for text in self.active_provider.stream_chat(
            system_prompt,
            user_prompt,
            temperature=0.45,
            thinking_budget=256,
            image_base64=image_base64,
        ):
            if not text:
                continue
            if in_what:
                yield (None, text)
                continue

            buffer += text
            match = _WHAT_MARKER_RE.search(buffer)
            if match:
                before = buffer[: match.start()]
                after = buffer[match.end() :]
                if not sent_how:
                    how = _HOW_PREFIX_RE.sub("", before).strip(" \r\n*-")
                    yield (how or "Keep it conversational and lead with the main point.", None)
                    sent_how = True
                in_what = True
                cleaned_after = after.lstrip("\r\n ")
                if cleaned_after:
                    yield (None, cleaned_after)
                buffer = ""

        if not in_what and buffer:
            cleaned = _HOW_PREFIX_RE.sub("", buffer).strip()
            yield ("Keep it conversational and lead with the main point.", cleaned)

    async def compress_history(
        self, lines: list[str], previous_summary: str = ""
    ) -> str:
        if not self.is_ready or not lines:
            return previous_summary
        prompt = (
            "Summarize these meeting turns into 3 ultra-short bullet points (facts/decisions only).\n"
            f"Previous summary:\n{previous_summary or '(none)'}\n\n"
            "New turns:\n" + "\n".join(lines)
        )
        res = await self.active_provider.generate_text(
            prompt, temperature=0.2, thinking_budget=0
        )
        return res or previous_summary

    async def generate_meeting_summary(
        self, transcript_lines: list[str], context: str = ""
    ) -> str:
        if not transcript_lines:
            return "No meeting transcript recorded yet. Start listening during a call to generate notes."
        if not self.is_ready:
            return "No AI provider configured. Add a Gemini API key or switch to Ollama."

        joined = "\n".join(transcript_lines)
        if len(joined) > 24000:
            joined = joined[-24000:]

        prompt = (
            "You are Xavi, an executive AI meeting assistant. Create clean, structured meeting notes "
            "from the transcript below.\n\n"
            "Format in crisp Markdown with these exact sections:\n"
            "## Key Takeaways\n"
            "- (3-5 concise bullets)\n\n"
            "## Decisions Made\n"
            "- (bulleted decisions, or 'None recorded' if none)\n\n"
            "## Action Items\n"
            "- [ ] Owner / Topic — Next step\n\n"
            "## Open Questions\n"
            "- (unresolved items or follow-ups)\n\n"
        )
        if context.strip():
            prompt += f"Pre-meeting context:\n{context.strip()[:4000]}\n\n"
        prompt += f"Meeting transcript:\n{joined}\n"
        return await self.active_provider.generate_text(
            prompt, temperature=0.2, thinking_budget=0
        )

    async def generate_follow_up_draft(
        self, summary_md: str, title: str = "our meeting"
    ) -> str:
        if not summary_md.strip():
            return "Generate a meeting summary first."
        if not self.is_ready:
            return "No AI provider configured."
        prompt = (
            f"Write a short, friendly, ready-to-send follow-up email/Slack message recapping {title}.\n"
            "Include: brief thanks, 2-3 key decisions, and bulleted next steps. Plain, natural tone.\n\n"
            f"Summary:\n{summary_md[:6000]}"
        )
        return await self.active_provider.generate_text(
            prompt, temperature=0.4, thinking_budget=0
        )


__all__ = ["MeetingAIEngine", "fetch_github_pr", "TONE_INSTRUCTIONS", "PROFILE_INSTRUCTIONS"]
