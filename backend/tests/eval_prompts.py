"""Golden prompt regression suite for Xavi intent gating & natural interview coaching.

Run offline (fast CI check):
    backend\\.venv\\Scripts\\python.exe backend/tests/eval_prompts.py

Run live against configured Gemini/Ollama/OpenAI-compat provider:
    backend\\.venv\\Scripts\\python.exe backend/tests/eval_prompts.py --live
"""

import argparse
import asyncio
import os
import sys

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from ai_engine import MeetingAIEngine
from retrieval import (
    has_specific_context_overlap,
    is_generic_definition_question,
    is_small_talk,
    needs_repo_git_context,
)

SAMPLE_BRIEF = (
    "Added reconciliation block to recurring run API with observed generation "
    "so rapid toggles or missing CRs do not leave stale status behind."
)

BANNED_CLUNKY = (
    "primarily",
    "essentially",
    "cleanly",
    "centrally",
    "successfully",
    "seamlessly",
    "leverage",
    "utilize",
    "furthermore",
    "it is worth noting",
    "optimal solution",
)

# (question, expected_intent, notes)
GOLDEN_CASES = [
    ("Hey, how are you?", "small_talk", "Greeting must skip PR context"),
    ("Good morning everyone!", "small_talk", "Morning greeting"),
    ("Can you hear me?", "small_talk", "Mic check"),
    ("Thanks a lot!", "small_talk", "Acknowledgment"),
    ("can you explain what is API meet?", "general", "STT typo for API meaning; must NOT hijack with PR brief"),
    ("What is an API?", "general", "Classic general definition"),
    ("Explain caching with TTL vs invalidation", "general", "General interview concept"),
    ("What's the difference between REST and gRPC?", "general", "General comparison"),
    ("How does a hash map handle collisions?", "general", "CS interview question"),
    ("Explain idempotency in HTTP", "general", "General backend interview question"),
    ("What is observed generation?", "context", "Specific brief term"),
    ("What does the reconciliation block solve?", "context", "Specific brief term"),
    ("What changed in your PR?", "context", "Explicit PR reference"),
    ("Why did we add observed generations?", "context", "Project deictic + add"),
    ("Explain what the API does in our PR", "context", "Hybrid general word + PR cue"),
    ("How did you test these changes?", "context", "Verification question"),
]


def classify(q: str, brief: str) -> str:
    if is_small_talk(q):
        return "small_talk"
    proj = needs_repo_git_context(q)
    gen = is_generic_definition_question(q)
    ov = has_specific_context_overlap(q, brief)
    if gen and not proj and not ov:
        return "general"
    if proj or ov:
        return "context"
    return "general"


def run_offline() -> int:
    failures = 0
    for q, expected, note in GOLDEN_CASES:
        got = classify(q, SAMPLE_BRIEF)
        ok = got == expected
        marker = "PASS" if ok else "FAIL"
        print(f"[{marker}] {got:10s} (expected {expected:10s}) | {q} — {note}")
        if not ok:
            failures += 1
    print(f"\nOffline intent eval: {len(GOLDEN_CASES) - failures}/{len(GOLDEN_CASES)} passed.")
    return 1 if failures else 0


async def run_live() -> int:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BACKEND_DIR, ".env"))
    ai = MeetingAIEngine(
        api_key=os.getenv("GEMINI_API_KEY", ""),
        openai_api_key=os.getenv("OPENAI_COMPAT_API_KEY", ""),
    )
    if not ai.is_ready:
        print("No live AI provider configured (set GEMINI_API_KEY or OPENAI_COMPAT_API_KEY).")
        return 1

    flagged = 0
    sample_subset = [
        ("Hey, how are you?", "small_talk"),
        ("can you explain what is API meet?", "general"),
        ("Why use a cache with a TTL instead of invalidating on every write?", "general"),
        ("What changed in your PR?", "context"),
    ]
    for q, expected in sample_subset:
        ctx = SAMPLE_BRIEF if expected == "context" else ""
        parts: list[str] = []
        how = ""
        async for h, d in ai.stream_answer(q, ctx, [], "technical", profile="interview"):
            if h:
                how = h
            if d:
                parts.append(d)
        reply = "".join(parts).strip()
        bad_hits = [w for w in BANNED_CLUNKY if w in reply.lower()]
        leaked_pr = expected != "context" and ("reconciliation" in reply.lower() or "recurring run" in reply.lower())
        if bad_hits or leaked_pr:
            flagged += 1
        print(f"\nQ ({expected}): {q}\nHOW: {how}\nSAY: {reply}\nFLAGS: clunky={bad_hits} leaked_pr={leaked_pr}")
    return 1 if flagged else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_live()) if args.live else run_offline())
