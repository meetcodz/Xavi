"""Windowed context & code retrieval with heading/line-aware chunking + safe gh CLI."""

import hashlib
import json
import os
import re
import subprocess

from logger import setup_logger
from storage import XaviStorage

logger = setup_logger("xavi.retrieval")

IGNORE_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    "dist", "dist-electron", "build", ".next", ".cache", "tests", "release",
}

CODE_EXTS = {
    ".ts", ".tsx", ".js", ".jsx", ".py", ".go", ".rs", ".java", ".kt",
    ".cs", ".cpp", ".c", ".h", ".rb", ".php", ".sql", ".md", ".txt", ".json", ".yaml", ".yml", ".diff",
}

_QUERY_STOPWORDS = {
    "about", "after", "could", "does", "from", "have", "heavy", "here",
    "into", "just", "like", "load", "make", "more", "most", "much",
    "need", "only", "over", "really", "should", "some", "such", "take",
    "taking", "than", "that", "them", "then", "there", "these", "they",
    "this", "time", "under", "usage", "used", "using", "very", "want",
    "were", "what", "when", "where", "which", "while", "will", "with",
    "work", "worried", "would", "your",
}

_PR_NUMBER_RE = re.compile(r"^\d+$")
_PR_URL_RE = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+/pull/\d+(?:/.*)?$")


def extract_query_terms(query: str) -> list[str]:
    return [
        t
        for t in re.split(r"[^a-zA-Z0-9_]+", query.lower())
        if len(t) >= 3 and t not in _QUERY_STOPWORDS
    ]


def chunk_text_lines(
    label_prefix: str, text: str, window_lines: int = 45, overlap: int = 10
) -> list[tuple[str, int, str]]:
    """Splits text/code into overlapping line windows preserving exact line numbers."""
    lines = text.splitlines()
    if not lines:
        return []
    chunks: list[tuple[str, int, str]] = []
    step = max(1, window_lines - overlap)
    for idx in range(0, len(lines), step):
        slice_lines = lines[idx : idx + window_lines]
        content = "\n".join(slice_lines).strip()
        if not content:
            continue
        start_line = idx + 1
        end_line = idx + len(slice_lines)
        chunks.append((f"{label_prefix}:{start_line}-{end_line}", start_line, content[:2400]))
        if idx + window_lines >= len(lines):
            break
    return chunks


def index_repository(storage: XaviStorage, repo_path: str, max_files: int = 350) -> int:
    """Indexes repository source files into SQLite FTS5 in a single fast transaction."""
    if not repo_path or not os.path.isdir(repo_path):
        return 0
    abs_repo = os.path.abspath(repo_path)
    batch: list[tuple[str, str, str, list[tuple[str, int, str]]]] = []
    seen_files = 0

    for root, dirs, files in os.walk(abs_repo):
        if seen_files >= max_files:
            break
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
        for fname in files:
            if seen_files >= max_files:
                break
            _, ext = os.path.splitext(fname)
            if ext.lower() not in CODE_EXTS:
                continue
            fpath = os.path.join(root, fname)
            try:
                if os.path.getsize(fpath) > 250_000:
                    continue
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception as exc:
                logger.debug("Skipped %s: %s", fpath, exc)
                continue

            rel = os.path.relpath(fpath, abs_repo).replace("\\", "/")
            chunks = chunk_text_lines(rel, content)
            if chunks:
                src_id = "repo_" + hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]
                batch.append((src_id, rel, fpath, chunks))
                seen_files += 1

    return storage.replace_kind_batch("repo", batch)


def index_document_text(
    storage: XaviStorage, name: str, content: str, kind: str = "doc", origin: str = ""
) -> int:
    src_id = f"{kind}_" + hashlib.sha1(f"{name}:{origin}".encode("utf-8")).hexdigest()[:12]
    chunks = chunk_text_lines(name, content)
    if chunks:
        storage.replace_source_chunks(src_id, name, kind, origin or name, chunks)
    return len(chunks)


def retrieve_windowed_code(
    repo_path: str, query: str, max_chars: int = 5000, min_score: int = 8
) -> str:
    """Fast local fallback search returning line windows centered on the actual keyword hits."""
    if not repo_path or not os.path.isdir(repo_path):
        return ""
    tokens = extract_query_terms(query)
    if not tokens:
        return ""

    scored: list[tuple[int, str, str]] = []
    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
        for fname in files:
            _, ext = os.path.splitext(fname)
            if ext.lower() not in CODE_EXTS:
                continue
            fpath = os.path.join(root, fname)
            rel = os.path.relpath(fpath, repo_path).replace("\\", "/")
            try:
                if os.path.getsize(fpath) > 250_000:
                    continue
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception as exc:
                logger.debug("Unreadable file %s: %s", fpath, exc)
                continue

            rel_lower = rel.lower()
            content_lower = content.lower()
            score = 0
            for tok in tokens:
                if tok in rel_lower:
                    score += 8
                score += min(len(re.findall(rf"\b{re.escape(tok)}\b", content_lower)), 6)
            if score >= min_score:
                scored.append((score, rel, content))

    scored.sort(key=lambda x: x[0], reverse=True)
    out_parts: list[str] = []
    total = 0
    for _, rel, content in scored[:3]:
        lines = content.splitlines()
        best_line = 0
        best_hits = -1
        for i, ln in enumerate(lines):
            low = ln.lower()
            hits = sum(1 for tok in tokens if tok in low)
            if hits > best_hits:
                best_hits = hits
                best_line = i
        start = max(0, best_line - 20)
        end = min(len(lines), best_line + 45)
        snippet = "\n".join(lines[start:end])[:2200]
        block = f"### File: {rel}:{start + 1}-{end}\n{snippet}"
        if total + len(block) > max_chars:
            break
        out_parts.append(block)
        total += len(block)
    return "\n\n".join(out_parts)


def detect_base_branch(repo_path: str) -> str | None:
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
        except Exception as exc:
            logger.debug("git rev-parse %s failed: %s", candidate, exc)
    return None


def collect_git_context(repo_path: str) -> str:
    if not repo_path or not os.path.isdir(repo_path):
        return ""
    sections: list[str] = []
    cmds: list[tuple[str, list[str]]] = [
        ("Branch", ["git", "rev-parse", "--abbrev-ref", "HEAD"]),
        ("Recent Commits", ["git", "log", "-n", "8", "--oneline"]),
        ("Status", ["git", "status", "--short"]),
        ("Uncommitted Diff", ["git", "diff", "HEAD"]),
    ]
    base = detect_base_branch(repo_path)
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
        except Exception as exc:
            logger.debug("git %s failed: %s", label, exc)
    return "\n\n".join(sections)


def fetch_github_pr(pr_ref: str, repo_path: str = "") -> str:
    """Safely fetches PR title, body, and review comments via `gh pr view -- <ref>`."""
    ref = pr_ref.strip()
    if not ref:
        raise ValueError("Enter a GitHub PR URL or PR number.")
    if not (_PR_NUMBER_RE.match(ref) or _PR_URL_RE.match(ref)):
        raise ValueError("Invalid PR reference. Use a PR number (e.g. 42) or GitHub PR URL.")

    cwd = repo_path if (repo_path and os.path.isdir(repo_path)) else None
    cmd = [
        "gh", "pr", "view", "--json",
        "number,title,body,baseRefName,headRefName,comments,reviews",
        "--", ref,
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
        raise RuntimeError(res.stderr.strip() or "Failed to fetch PR with gh CLI.")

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
            for c in comments[-8:]
            if c.get("body")
        ]
        if c_lines:
            parts.append("Comments:\n" + "\n".join(c_lines))
    reviews = data.get("reviews") or []
    if reviews:
        r_lines = [
            f"- {r.get('author', {}).get('login', 'reviewer')} ({r.get('state', '')}): {r.get('body', '').strip()[:300]}"
            for r in reviews[-6:]
            if r.get("body")
        ]
        if r_lines:
            parts.append("Reviews:\n" + "\n".join(r_lines))
    return "\n\n".join(parts)
