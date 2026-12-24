"""Xavi AI Engine: Natural human-sounding interview & meeting coaching across Gemini, Ollama, and OpenAI-Compatible."""

import asyncio
import os
import re
from typing import AsyncGenerator

from llm_providers import GeminiProvider, LLMProvider, OllamaProvider, OpenAICompatibleProvider
from logger import setup_logger
from retrieval import (
    collect_git_context,
    fetch_github_pr,
    retrieve_windowed_code,
)

logger = setup_logger("xavi.ai")

TONE_INSTRUCTIONS = {
    "conversational": (
        "Relaxed, sharp, and human — talk the way a confident engineer talks to a teammate over coffee. "
        "Use natural contractions (we're, it's, didn't, that's), short spoken sentences, and plain words."
    ),
    "confident": (
        "Calm, clear, and direct — lead with the answer in the first sentence, skip hedging, "
        "and calmly own the tradeoff without sounding abrupt or stiff."
    ),
    "technical": (
        "Technically sharp but effortless to listen to — name the real mechanism and tradeoff in plain speech, "
        "never read off textbook definitions or stack acronyms just to sound smart."
    ),
    "collaborative": (
        "Warm, thoughtful, and open — acknowledge their angle briefly in natural words, "
        "share the reasoning clearly, and keep the door open for feedback."
    ),
}

PROFILE_INSTRUCTIONS = {
    "general": "General meeting: sound like an engaged, clear-thinking colleague. Direct and easy to listen to.",
    "standup": "Daily standup: 1-2 short natural sentences covering what moved, anything blocking you, and what's next.",
    "pr_review": (
        "Code / PR review: talk through the real problem first, how the fix works in plain words, "
        "the main tradeoff you thought about, and how you tested it."
    ),
    "client": (
        "Client / stakeholder call: speak in clear outcomes, expectations, and confidence — skip internal plumbing unless asked."
    ),
    "interview": (
        "Technical interview: sound like a calm, experienced engineer thinking out loud — NOT reading a cheat sheet. "
        "Give the plain-English answer first, explain how it actually works with a concrete example or mechanism, "
        "and mention one honest tradeoff or edge case. Keep the flow smooth and conversational — zero textbook stiffness."
    ),
}

_WHAT_MARKER_RE = re.compile(r"\*{0,2}WHAT_TO_SAY\s*:\*{0,2}", re.IGNORECASE)
_HOW_PREFIX_RE = re.compile(r"\*{0,2}HOW_TO_SAY\s*:\*{0,2}", re.IGNORECASE)


class MeetingAIEngine:
    """Orchestrates live spoken coaching, brief compilation, live insights, compression, and summaries."""

    def __init__(
        self,
        api_key: str = "",
        provider: str = "gemini",
        ollama_url: str = "http://localhost:11434",
        ollama_model: str = "llama3.2",
        openai_base_url: str = "https://api.groq.com/openai/v1",
        openai_api_key: str = "",
        openai_model: str = "llama-3.3-70b-versatile",
    ) -> None:
        self.gemini = GeminiProvider(api_key=api_key)
        self.ollama = OllamaProvider(base_url=ollama_url, model=ollama_model)
        self.openai = OpenAICompatibleProvider(
            base_url=openai_base_url, api_key=openai_api_key, model=openai_model
        )
        self.provider = provider if provider in ("gemini", "ollama", "openai") else "gemini"

    @property
    def api_key(self) -> str:
        return self.gemini.api_key

    def set_api_key(self, api_key: str) -> None:
        self.gemini.update_api_key(api_key)

    def set_openai_config(
        self, *, base_url: str | None = None, api_key: str | None = None, model: str | None = None
    ) -> None:
        self.openai.update(base_url=base_url, api_key=api_key, model=model)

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
    def has_openai_key(self) -> bool:
        return self.openai.is_available

    @property
    def active_provider(self) -> LLMProvider:
        if self.provider == "ollama":
            return self.ollama
        if self.provider == "openai":
            return self.openai
        return self.gemini

    @property
    def is_ready(self) -> bool:
        return self.active_provider.is_available

    async def list_ollama_models(self) -> list[str]:
        return await self.ollama.list_models()

    async def embed_texts(self, texts: list[str]) -> tuple[str, list[list[float]]]:
        """Tries the active provider's embedding endpoint; returns ('', []) if unsupported."""
        model, vecs = await self.active_provider.embed_texts(texts)
        if vecs:
            return (model, vecs)
        if self.provider != "gemini" and self.gemini.is_available:
            return await self.gemini.embed_texts(texts)
        return ("", [])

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

    def build_system_prompt(
        self,
        tone: str,
        profile: str,
        concise: bool,
        merged_context: str,
        running_summary: str = "",
    ) -> str:
        tone_desc = TONE_INSTRUCTIONS.get(tone, TONE_INSTRUCTIONS["conversational"])
        profile_desc = PROFILE_INSTRUCTIONS.get(profile, PROFILE_INSTRUCTIONS["general"])
        length_rule = (
            "Keep it to 1-2 tight, natural spoken sentences (under 30 words)."
            if concise
            else "Aim for 2-4 crisp, easy-to-say-aloud sentences (about 12-20 seconds spoken). Never ramble."
        )

        prompt = (
            "You are Xavi, whispering the EXACT words the user can say out loud right now.\n"
            f"Context: {profile_desc}\n"
            f"Voice: {tone_desc}\n\n"
            "STEP 1 — ANSWER THE REAL QUESTION:\n"
            "- Read the question carefully, including minor typos or speech-to-text slips (e.g. 'what is API meet?' means 'what does API mean?').\n"
            "- Not every question is about the optional reference notes:\n"
            "  * Small talk / greetings: reply warmly and briefly like a normal person. Never shoehorn in your project or PR.\n"
            "  * General concepts & interview questions (e.g. 'what is an API?', 'how does caching work?', 'REST vs gRPC'): answer THAT question clearly, technically accurately, and naturally — do NOT drag in the notes just because a common word overlaps.\n"
            "  * Questions about the user's actual work, code, PR, or meeting brief: answer specifically using the notes — the real problem, how the fix works, and the tradeoff.\n"
            "- Never invent facts about the user's project that aren't in the notes.\n\n"
            "STEP 2 — SOUND LIKE A SHARP HUMAN, NOT A TEXTBOOK (CRITICAL):\n"
            "- Explain the idea first in plain words, then slide in the technical reason or tradeoff naturally — like someone who actually understands it deeply explaining it to a peer.\n"
            "- Avoid stiff, clunky, overly techy phrasing. Don't chain buzzwords or acronyms together without plain meaning.\n"
            "- Use natural rhythm: contractions (it's, we're, didn't, you'd, that's), simple verbs (keeps, avoids, splits, drops, checks), and brief conversational bridges ('The catch is...', 'What bit us before was...', 'Basically...'). Vary your openings.\n"
            "- In technical interviews, weave in substance smoothly — answer directly, show how it actually behaves under the hood in everyday language, and drop one real tradeoff or edge case.\n"
            "- BANNED CLUNKY / AI PHRASES: 'primarily', 'essentially', 'cleanly', 'centrally', 'successfully', 'seamlessly', 'robust', 'leverage', 'utilize', 'furthermore', 'it is worth noting', 'at a high level', 'under the hood' (don't overuse), 'dedicated layer', 'fully on track', 'delighted to', 'I appreciate you asking', 'scalable architecture', 'optimal solution', 'ensuring consistency'.\n"
            "- Never announce structure ('First...', 'Second...', 'In summary...').\n"
            f"- {length_rule} Plain text only — no markdown, no bullets, no backticks, no wrapping quotes.\n\n"
            "CONTRASTING EXAMPLES:\n"
            "1) Small talk — \"Hey, how's it going?\"\n"
            "HOW_TO_SAY: Warm and brief — match their energy.\n"
            "WHAT_TO_SAY:\n"
            "Doing good, thanks! How's your week going?\n\n"
            "2) General technical question — \"Can you explain what an API is?\"\n"
            "HOW_TO_SAY: Keep it plain with a quick everyday comparison.\n"
            "WHAT_TO_SAY:\n"
            "An API is just the agreed way two pieces of software talk to each other. Like ordering from a menu — your app asks for specific data or an action, and the server sends back the result without you needing to know how it built it.\n\n"
            "3) Clunky vs. human technical interview answer — \"Why use a cache with a TTL instead of invalidating on every write?\"\n"
            "BAD (stiff/techy): \"Employing a TTL-based caching strategy primarily simplifies distributed state management by avoiding synchronous invalidation overhead, thereby optimizing throughput while accepting eventual consistency.\"\n"
            "GOOD (human + technically sharp):\n"
            "HOW_TO_SAY: Lead with why invalidation is tricky, then own the staleness tradeoff.\n"
            "WHAT_TO_SAY:\n"
            "Manual invalidation gets messy fast once multiple paths update the same data — it's really easy to miss one and leave stale rows stuck forever. A short TTL keeps the logic dead simple because data cleans itself up, and the tradeoff is just deciding how many seconds of slightly old data users can tolerate.\n\n"
            "4) Project-specific — \"Why did you add a check before updating status?\"\n"
            "HOW_TO_SAY: Name the bug you saw, then the plain fix.\n"
            "WHAT_TO_SAY:\n"
            "Fast back-to-back toggles could finish out of order and overwrite newer state with an older one. Checking the observed version first makes sure we only apply updates the controller has actually caught up to.\n\n"
            "OUTPUT FORMAT (exact markers, no markdown bolding):\n"
            "HOW_TO_SAY: one short coaching cue tailored ONLY to delivering the answer to their actual question\n"
            "WHAT_TO_SAY:\n"
            "<the exact natural words to say aloud>\n"
        )
        if merged_context.strip():
            prompt += (
                "\n=== OPTIONAL REFERENCE NOTES (USE ONLY IF THE QUESTION IS ABOUT THIS PROJECT/MEETING) ===\n"
                f"{merged_context.strip()}\n"
            )
        if running_summary.strip():
            prompt += f"\n=== EARLIER IN THIS MEETING ===\n{running_summary.strip()}\n"
        return prompt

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
                "Configure an AI provider key in Settings (Gemini, Groq/OpenAI-compatible, or Ollama).",
                "No AI provider configured yet.",
            )
            return

        history = "\n".join(recent_transcript[-10:]) if recent_transcript else "(none yet)"
        merged_context_parts = [p.strip() for p in (context, retrieved_context) if p and p.strip()]
        merged_context = "\n\n".join(merged_context_parts)

        system_prompt = self.build_system_prompt(
            tone, profile, concise, merged_context, running_summary
        )
        user_prompt = (
            f"Recent conversation:\n{history}\n\n"
            f"They just said:\n\"{question}\"\n\n"
            "Give me the exact natural, clear spoken answer to say right now."
        )

        buffer = ""
        sent_how = False
        in_what = False

        # Disable hidden thinking tokens by default on live spoken answers to cut TTFT from ~5s to <1s
        live_thinking = int(os.getenv("XAVI_THINKING_BUDGET", "0"))
        async for text in self.active_provider.stream_chat(
            system_prompt,
            user_prompt,
            temperature=0.45,
            thinking_budget=live_thinking,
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
                    yield (how or "Keep it natural and lead with the direct answer.", None)
                    sent_how = True
                in_what = True
                cleaned_after = after.lstrip("\r\n ")
                if cleaned_after:
                    yield (None, cleaned_after)
                buffer = ""

        if not in_what and buffer:
            cleaned = _HOW_PREFIX_RE.sub("", buffer).strip()
            yield ("Keep it natural and lead with the direct answer.", cleaned)

    async def extract_live_insights(
        self, transcript_lines: list[str], previous_insights: str = ""
    ) -> str:
        """Incrementally extracts crisp decisions, action items, and open questions during a call."""
        if not self.is_ready or not transcript_lines:
            return previous_insights
        joined = "\n".join(transcript_lines[-16:])
        prompt = (
            "Update this live meeting scratchpad with ONLY concrete decisions, action items (who/what), "
            "or open questions mentioned so far. Max 5 short markdown bullets total. "
            "If nothing concrete was decided yet, return the previous list unchanged.\n\n"
            f"Previous scratchpad:\n{previous_insights or '(none yet)'}\n\n"
            f"Latest transcript lines:\n{joined}\n"
        )
        res = await self.active_provider.generate_text(
            prompt, temperature=0.15, thinking_budget=0
        )
        return res.strip() or previous_insights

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
            return "No AI provider configured. Add a Gemini/OpenAI-compatible key or switch to Ollama."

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
