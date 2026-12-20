"""AI Engine: Fast Code-Aware Gemini Flash Streaming + Antigravity SDK Bridge."""

import asyncio
import base64
import json
import os
import re
import subprocess
import urllib.request
from typing import AsyncGenerator

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

try:
    from google.antigravity import Agent, LocalAgentConfig
except ImportError:
    Agent = None
    LocalAgentConfig = None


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

IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "dist-electron",
    "build",
    ".next",
    ".cache",
    "tests",
}

CODE_EXTS = {
    ".ts", ".tsx", ".js", ".jsx", ".py", ".go", ".rs", ".java", ".kt",
    ".cs", ".cpp", ".c", ".h", ".rb", ".php", ".sql", ".md", ".json", ".yaml", ".yml",
}


def _detect_base_branch(repo_path: str) -> str | None:
    """Finds the base branch (origin/main, main, origin/master, master) for PR diffs."""
    for candidate in ("origin/main", "main", "origin/master", "master"):
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--verify", candidate],
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0:
                return candidate
        except Exception:
            continue
    return None


def _collect_git_context(repo_path: str) -> str:
    """Collects branch, recent commits, PR diff (committed + uncommitted) from a local git repo."""
    if not repo_path or not os.path.isdir(repo_path):
        return ""

    sections: list[str] = []
    cmds: list[tuple[str, list[str]]] = [
        ("Branch", ["git", "rev-parse", "--abbrev-ref", "HEAD"]),
        ("Recent Commits", ["git", "log", "-n", "8", "--oneline"]),
        ("Status", ["git", "status", "--short"]),
        ("Uncommitted Diff", ["git", "diff", "HEAD"]),
    ]

    base = _detect_base_branch(repo_path)
    if base:
        cmds.append((f"PR Diff vs {base} (Stat)", ["git", "diff", "--stat", f"{base}...HEAD"]))
        cmds.append((f"PR Diff vs {base}", ["git", "diff", f"{base}...HEAD"]))

    for label, cmd in cmds:
        try:
            res = subprocess.run(
                cmd,
                cwd=repo_path,
                capture_output=True,
                text=True,
                timeout=5,
                encoding="utf-8",
                errors="replace",
            )
            out = res.stdout.strip()
            if out:
                if "Diff" in label and len(out) > 10000:
                    out = out[:10000] + "\n... [diff truncated]"
                sections.append(f"### {label}\n{out}")
        except Exception:
            continue

    return "\n\n".join(sections)


_QUERY_STOPWORDS = {
    "about", "after", "could", "does", "from", "have", "heavy", "here",
    "into", "just", "like", "load", "make", "more", "most", "much",
    "need", "only", "over", "really", "should", "some", "such", "take",
    "taking", "than", "that", "them", "then", "there", "these", "they",
    "this", "time", "under", "usage", "used", "using", "very", "want",
    "were", "what", "when", "where", "which", "while", "will", "with",
    "work", "worried", "would", "your",
}


def _retrieve_relevant_code(
    repo_path: str, query: str, max_chars: int = 5000, min_score: int = 8
) -> str:
    """Fast (<50ms) local code search skipping ignored dirs; only returns genuine matches."""
    if not repo_path or not os.path.isdir(repo_path):
        return ""

    tokens = [
        t for t in re.split(r"[^a-zA-Z0-9_]+", query.lower())
        if len(t) >= 3 and t not in _QUERY_STOPWORDS
    ]
    if not tokens:
        return ""

    scored_files: list[tuple[int, str, str]] = []

    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
        for fname in files:
            _, ext = os.path.splitext(fname)
            if ext.lower() not in CODE_EXTS:
                continue
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, repo_path)
            try:
                if os.path.getsize(fpath) > 120_000:
                    continue
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception:
                continue

            rel_lower = rel.lower()
            content_lower = content.lower()
            score = 0
            for tok in tokens:
                if tok in rel_lower:
                    score += 8
                score += min(content_lower.count(tok), 6)

            if score >= min_score:
                scored_files.append((score, rel, content))

    scored_files.sort(key=lambda x: x[0], reverse=True)
    out_parts: list[str] = []
    total = 0
    for score, rel, content in scored_files[:3]:
        snippet = content[:2200]
        block = f"### File: {rel}\n{snippet}"
        if total + len(block) > max_chars:
            break
        out_parts.append(block)
        total += len(block)

    return "\n\n".join(out_parts)


def fetch_github_pr(pr_ref: str, repo_path: str = "") -> str:
    """Fetches PR title, body, and review comments via GitHub CLI (`gh pr view`)."""
    ref = pr_ref.strip()
    if not ref:
        raise ValueError("Enter a GitHub PR URL or PR number.")
    cwd = repo_path if (repo_path and os.path.isdir(repo_path)) else None
    cmd = [
        "gh", "pr", "view", ref,
        "--json", "number,title,body,baseRefName,headRefName,comments,reviews",
    ]
    try:
        res = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=12,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise RuntimeError("GitHub CLI (`gh`) is not installed or not in PATH.") from exc

    if res.returncode != 0:
        err = res.stderr.strip() or "Failed to fetch PR with gh CLI."
        raise RuntimeError(err)

    import json
    data = json.loads(res.stdout)
    parts = [
        f"PR #{data.get('number')}: {data.get('title', '')}",
        f"Branch: {data.get('headRefName', '')} -> {data.get('baseRefName', '')}",
    ]
    if data.get("body"):
        parts.append(f"Description:\n{data['body'][:4000]}")
    comments = data.get("comments") or []
    if comments:
        c_lines = [
            f"- {c.get('author', {}).get('login', 'reviewer')}: {c.get('body', '').strip()[:300]}"
            for c in comments[-8:] if c.get("body")
        ]
        if c_lines:
            parts.append("Comments:\n" + "\n".join(c_lines))
    reviews = data.get("reviews") or []
    if reviews:
        r_lines = [
            f"- {r.get('author', {}).get('login', 'reviewer')} ({r.get('state', '')}): {r.get('body', '').strip()[:300]}"
            for r in reviews[-6:] if r.get("body")
        ]
        if r_lines:
            parts.append("Reviews:\n" + "\n".join(r_lines))
    return "\n\n".join(parts)


class MeetingAIEngine:
    def __init__(self) -> None:
        self.api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.provider = os.getenv("AI_PROVIDER", "gemini").strip().lower()
        self.ollama_url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
        self.ollama_model = os.getenv("OLLAMA_MODEL", "llama3.2").strip()
        self._client = genai.Client(api_key=self.api_key) if (genai and self.api_key) else None
        self._ag_agent: "Agent | None" = None
        self._ag_workspace: str = ""

    def list_ollama_models(self) -> list[str]:
        """Returns locally installed Ollama model names if Ollama is running."""
        try:
            with urllib.request.urlopen(f"{self.ollama_url}/api/tags", timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        except Exception:
            return []

    async def _stream_ollama(
        self, system_prompt: str, user_prompt: str
    ) -> AsyncGenerator[str, None]:
        """Streams response chunks from a local Ollama server."""
        payload = json.dumps({
            "model": self.ollama_model,
            "stream": False,
            "options": {"temperature": 0.6},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }).encode("utf-8")

        def _call() -> str:
            req = urllib.request.Request(
                f"{self.ollama_url}/api/chat",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return (data.get("message") or {}).get("content", "")

        text = await asyncio.to_thread(_call)
        if text:
            yield text

    @property
    def has_key(self) -> bool:
        return bool(self.api_key)

    @property
    def has_antigravity(self) -> bool:
        return Agent is not None and LocalAgentConfig is not None and bool(self.api_key)

    async def close(self) -> None:
        if self._ag_agent is not None:
            try:
                await self._ag_agent.__aexit__(None, None, None)
            except Exception:
                pass
            self._ag_agent = None
            self._ag_workspace = ""

    async def _get_warm_agent(self, repo_path: str) -> "Agent":
        if Agent is None or LocalAgentConfig is None:
            raise RuntimeError("google-antigravity SDK is not installed.")
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is missing in backend/.env.")

        target_ws = (
            os.path.abspath(repo_path.strip())
            if (repo_path and os.path.isdir(repo_path.strip()))
            else ""
        )
        if self._ag_agent is not None and self._ag_workspace == target_ws:
            return self._ag_agent

        await self.close()

        config = LocalAgentConfig(
            system_instructions=(
                "You are a concise meeting copilot. Reply in 2-4 crisp spoken sentences."
            ),
            model="gemini-2.5-flash",
            api_key=self.api_key,
        )
        agent = Agent(config)
        await agent.__aenter__()
        self._ag_agent = agent
        self._ag_workspace = target_ws
        return agent

    async def compile_pr_brief(self, repo_path: str, extra_notes: str = "") -> tuple[str, str]:
        """Builds a structured meeting brief from the repo/PR in ~2-3s without blocking."""
        git_ctx = await asyncio.to_thread(_collect_git_context, repo_path)
        code_ctx = await asyncio.to_thread(
            _retrieve_relevant_code, repo_path, extra_notes or "main server app", 8000, 0
        )

        prompt = (
            "Prepare a concise live meeting brief for a developer discussing their active PR/codebase:\n"
            "1. What changed & why (2-3 bullets)\n"
            "2. Key design decisions & tradeoffs\n"
            "3. Risks, edge cases, or testing done\n"
            "4. Likely reviewer questions & short talking points\n\n"
        )
        if extra_notes.strip():
            prompt += f"Developer's own notes:\n{extra_notes.strip()}\n\n"
        if git_ctx:
            prompt += f"Git context:\n{git_ctx}\n\n"
        if code_ctx:
            prompt += f"Key files:\n{code_ctx}\n"
        elif not extra_notes.strip() and not git_ctx:
            return ("Select a local repo folder or paste your PR notes first.", "none")

        if not self._client:
            return (git_ctx or code_ctx or extra_notes, "git-only (missing GEMINI_API_KEY)")

        res = await self._client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return ((res.text or "").strip(), "antigravity-pr-index")

    async def stream_fast_answer(
        self,
        question: str,
        context: str,
        recent_transcript: list[str],
        tone: str,
        image_base64: str | None = None,
        running_summary: str = "",
        profile: str = "general",
        concise: bool = False,
    ) -> AsyncGenerator[tuple[str | None, str | None], None]:
        """Streams (how_to_say, what_to_say_delta) using Gemini Flash or local Ollama."""
        use_ollama = self.provider == "ollama" and not image_base64
        if not use_ollama and not self._client:
            yield ("Set GEMINI_API_KEY in backend/.env or switch to Ollama.", "Missing GEMINI_API_KEY.")
            return

        tone_desc = TONE_INSTRUCTIONS.get(tone, TONE_INSTRUCTIONS["conversational"])
        profile_desc = PROFILE_INSTRUCTIONS.get(profile, PROFILE_INSTRUCTIONS["general"])
        length_rule = (
            "Write in 1-2 ultra-short, punchy spoken sentences (under 30 words)."
            if concise
            else "Write in natural, spoken English (2-4 short sentences, easy to read aloud)."
        )
        history = "\n".join(recent_transcript[-10:]) if recent_transcript else "(none yet)"

        system_prompt = (
            "You are Xavi, whispering the EXACT words the user can say out loud right now in a live meeting.\n"
            f"Meeting type: {profile_desc}\n"
            f"Tone & style: {tone_desc}\n\n"
            "HOW REAL HUMANS SPEAK IN MEETINGS (CRITICAL):\n"
            "- Sound like a sharp, natural person talking live — NEVER like written prose or corporate AI.\n"
            "- Use contractions (we're, it's, that's, didn't, don't) and varied, natural spoken flow — never start every answer the same way (mix direct openings, 'So basically...', 'Good call —', 'Right, the main thing is...', etc., and avoid repeating 'Yeah').\n"
            "- Answer the REAL intent/subtext behind what they asked, not just a literal echo of the prompt.\n"
            "- BANNED ROBOTIC WORDS/PHRASES: 'primarily', 'cleanly', 'centrally', 'successfully', 'fully on track', 'dedicated layer', 'leverage', 'utilize', 'furthermore', 'delighted to', 'I appreciate you asking'.\n"
            "- NEVER say 'I don't have enough context' or refuse. Use the Meeting/PR Context for specifics; for general engineering/product reasoning, answer directly and confidently like an experienced peer.\n"
            f"- {length_rule} Plain text only — no markdown, no bullet lists, no code backticks, no quotation marks around the whole reply.\n\n"
            "EXAMPLE OF WEAK (NEVER DO THIS):\n"
            "\"We moved JWT validation cleanly into the middleware to secure all routes centrally. All unit tests are passing successfully, and we are fully on track to deploy tomorrow.\"\n"
            "EXAMPLE OF NATURAL (DO THIS):\n"
            "\"Yeah, it took a bit longer because I pulled JWT validation out of each route and put it into one shared middleware. That's all wrapped up now — the tests pass and we're good to ship tomorrow.\"\n\n"
            "OUTPUT FORMAT (exact markers, no markdown bolding):\n"
            "HOW_TO_SAY: one practical coaching cue on pacing, framing, or what to emphasize\n"
            "WHAT_TO_SAY:\n"
            "<the exact natural words to say aloud>\n\n"
            f"=== MEETING / PR / CODE CONTEXT ===\n{context or '(No pre-meeting context provided)'}\n"
        )
        if running_summary.strip():
            system_prompt += f"\n=== EARLIER IN THIS MEETING ===\n{running_summary.strip()}\n"

        user_prompt = (
            f"Recent conversation:\n{history}\n\n"
            f"They just said:\n\"{question}\"\n\n"
            "Give me the exact natural response to say right now."
        )

        contents: object = user_prompt
        if image_base64:
            try:
                img_bytes = base64.b64decode(image_base64)
                contents = [
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    user_prompt + "\n(Use what is visible on the shared screen above to answer accurately.)",
                ]
            except Exception:
                contents = user_prompt

        async def _iter_chunks() -> AsyncGenerator[str, None]:
            if use_ollama:
                async for piece in self._stream_ollama(system_prompt, user_prompt):
                    yield piece
                return
            stream = await self._client.aio.models.generate_content_stream(
                model="gemini-2.5-flash",
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.6,
                    thinking_config=types.ThinkingConfig(thinking_budget=256),
                ),
            )
            async for chunk in stream:
                if chunk.text:
                    yield chunk.text

        buffer = ""
        sent_how = False
        in_what = False

        async for text in _iter_chunks():
            if not text:
                continue

            if in_what:
                yield (None, text)
                continue

            buffer += text
            norm = buffer.replace("**WHAT_TO_SAY:**", "WHAT_TO_SAY:").replace("**WHAT_TO_SAY**:", "WHAT_TO_SAY:")
            if "WHAT_TO_SAY:" in norm:
                before, after = norm.split("WHAT_TO_SAY:", 1)
                if not sent_how:
                    how = (
                        before.replace("**HOW_TO_SAY:**", "")
                        .replace("**HOW_TO_SAY**:", "")
                        .replace("HOW_TO_SAY:", "")
                        .strip(" \r\n*-")
                    )
                    yield (how, None)
                    sent_how = True
                in_what = True
                cleaned_after = after.lstrip("\r\n ")
                if cleaned_after:
                    yield (None, cleaned_after)
                buffer = ""

        if not in_what and buffer:
            yield ("Keep it conversational and lead with the main point.", buffer.strip())

    async def stream_antigravity_answer(
        self,
        question: str,
        context: str,
        repo_path: str,
        tone: str,
        recent_transcript: list[str] | None = None,
        profile: str = "pr_review",
        concise: bool = False,
    ) -> AsyncGenerator[tuple[str | None, str | None], None]:
        """Fast (<2s) code-aware reply grounded in local repo files + git diff + Antigravity brief."""
        code_ctx = await asyncio.to_thread(_retrieve_relevant_code, repo_path, question)
        git_ctx = ""
        if code_ctx or not context.strip():
            git_ctx = (await asyncio.to_thread(_collect_git_context, repo_path))[:3500]
        merged_ctx = "\n\n".join(p for p in [context, git_ctx, code_ctx] if p)

        async for how, delta in self.stream_fast_answer(
            question,
            merged_ctx,
            recent_transcript or [],
            tone,
            profile=profile,
            concise=concise,
        ):
            yield (how, delta)

    async def compress_history(self, lines: list[str], previous_summary: str = "") -> str:
        """Compresses older conversation turns into 3 concise bullets for long meetings."""
        if not self._client or not lines:
            return previous_summary
        prompt = (
            "Summarize these meeting turns into 3 ultra-short bullet points (facts/decisions only).\n"
            f"Previous summary:\n{previous_summary or '(none)'}\n\n"
            "New turns:\n" + "\n".join(lines)
        )
        res = await self._client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return (res.text or previous_summary).strip()

    async def generate_meeting_summary(
        self,
        transcript_lines: list[str],
        context: str = "",
    ) -> str:
        """Generates structured meeting notes & post-meeting summary in Markdown."""
        if not transcript_lines:
            return "No meeting transcript recorded yet. Start listening during a call to generate notes."
        if not self._client:
            return "Missing GEMINI_API_KEY in backend/.env."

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

        res = await self._client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return (res.text or "").strip()
