"""Windowed context & code retrieval with heading/line-aware chunking, PDF/DOCX/URL/ICS ingestion + safe gh CLI."""

import hashlib
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser

import httpx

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
    "about", "after", "also", "and", "any", "are", "ask", "asking", "back",
    "been", "before", "being", "between", "both", "but", "can", "come", "could",
    "define", "did", "does", "doing", "done", "evening", "explain", "for",
    "from", "get", "getting", "give", "good", "got", "had", "has", "have",
    "heavy", "hello", "help", "here", "hey", "him", "his", "how", "into", "its",
    "just", "know", "let", "like", "load", "look", "looking", "made", "make",
    "many", "may", "mean", "meaning", "means", "meet", "meeting", "might",
    "more", "morning", "most", "much", "need", "nice", "not", "now", "off",
    "okay", "one", "only", "other", "our", "out", "over", "please", "really",
    "right", "said", "say", "saying", "see", "she", "should", "show", "some",
    "something", "still", "such", "sure", "take", "taking", "talk", "talking",
    "tell", "than", "thank", "thanks", "that", "the", "their", "them", "then",
    "there", "these", "they", "thing", "things", "think", "this", "those",
    "time", "today", "told", "too", "try", "under", "understand", "usage",
    "use", "used", "using", "very", "want", "was", "way", "well", "were",
    "what", "whats", "when", "where", "which", "while", "who", "why", "will",
    "with", "without", "work", "working", "worried", "would", "yeah", "yes",
    "yet", "you", "your", "youre", "afternoon",
}

_GENERIC_TECH_TERMS = {
    "api", "apis", "app", "apps", "backend", "block", "bug", "cache", "client",
    "clients", "cloud", "code", "config", "container", "data", "database",
    "docker", "endpoint", "endpoints", "error", "errors", "field", "file",
    "files", "frontend", "function", "http", "https", "json", "kubernetes",
    "list", "method", "model", "name", "network", "object", "queue", "request",
    "response", "rest", "route", "run", "runs", "server", "service", "sql",
    "state", "status", "string", "sync", "system", "table", "task", "test",
    "tests", "thread", "token", "type", "user", "users", "value", "version",
    "webhook", "worker",
}

_SMALL_TALK_RE = re.compile(
    r"^(?:"
    r"(?:hey|hi|hello|yo|hiya|sup)(?:\s+(?:there|everyone|team|folks|all))?"
    r"|good\s+(?:morning|afternoon|evening|day)(?:\s+(?:everyone|team|all))?"
    r"|how(?:'s|\s+is|\s+are)\s+(?:you|it|things|everything|your\s+(?:day|week|morning))(?:(?:\s+all)?\s+going|\s+doing|\s+today)*"
    r"|what(?:'s|\s+is)\s+up"
    r"|nice\s+to\s+meet\s+you"
    r"|good\s+to\s+see\s+you"
    r"|(?:can|do)\s+you\s+hear\s+me"
    r"|am\s+i\s+audible"
    r"|is\s+my\s+(?:mic|audio)\s+working"
    r"|thanks?(?:\s+a\s+lot|\s+so\s+much)?"
    r"|sounds\s+good|got\s+it|all\s+good"
    r")(?:[\s,.!?]+(?:"
    r"how(?:'s|\s+is|\s+are)\s+(?:you|it|things|everything|your\s+(?:day|week))(?:(?:\s+all)?\s+going|\s+doing|\s+today)*"
    r"|what(?:'s|\s+is)\s+up|thanks?|good\s+to\s+see\s+you|nice\s+to\s+meet\s+you"
    r"))*$",
    re.IGNORECASE,
)

_PROJECT_CUE_RE = re.compile(
    r"\b(?:"
    r"pr|prs|cr|crs|pull\s+request|repo|repository|branch|commit|commits|diff|"
    r"patch|merge|merged|codebase|change|changes|changed|added|updated|removed|"
    r"fixed|built|implemented|shipped|refactor|refactored|status|progress|"
    r"blocker|blockers|timeline|deadline|estimate|test|tests|tested|coverage|"
    r"review|feedback|comment|comments|issue|feature|roadmap|agenda|spec|brief|"
    r"notes?|slide|screen|this\s+(?:pr|repo|branch|change|fix|feature|bug|code)|"
    r"the\s+(?:pr|repo|branch|change|diff|patch|fix)|"
    r"our\s+\w+|your\s+\w+|my\s+\w+|we\s+(?:add|added|build|built|fix|fixed|change|changed|move|moved|do|did|use|used|handle|track|ship|shipped|remove|removed|update|updated|implement|implemented|refactor|refactored)"
    r")\b",
    re.IGNORECASE,
)

_GENERIC_DEF_RE = re.compile(
    r"^(?:"
    r"(?:can|could|would)\s+you\s+(?:explain|define|describe|tell\s+me)\s+(?:what|how|why)\b"
    r"|(?:can|could|would)\s+you\s+(?:explain|define)\b"
    r"|(?:what|whats|what's)\s+(?:is|are|does|do)\b"
    r"|(?:explain|define)\b"
    r"|how\s+(?:does|do)\b"
    r"|(?:what's\s+)?(?:the\s+)?difference\s+between\b"
    r"|compare\b"
    r")",
    re.IGNORECASE,
)

_PR_NUMBER_RE = re.compile(r"^\d+$")
_PR_URL_RE = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+/pull/\d+(?:/.*)?$")


def is_small_talk(query: str) -> bool:
    cleaned = re.sub(r"[\"'`]+", "", query.strip())
    cleaned = re.sub(r"[.!?]+$", "", cleaned).strip()
    if not cleaned or len(cleaned) > 80:
        return False
    return bool(_SMALL_TALK_RE.match(cleaned))


def needs_repo_git_context(query: str) -> bool:
    return bool(_PROJECT_CUE_RE.search(query))


def is_generic_definition_question(query: str) -> bool:
    return bool(_GENERIC_DEF_RE.match(query.strip()))


def has_specific_context_overlap(query: str, context_text: str) -> bool:
    """True if the query mentions a specific non-generic term present in context_text."""
    if not context_text.strip():
        return False
    terms = [t for t in extract_query_terms(query) if t not in _GENERIC_TECH_TERMS]
    if not terms:
        return False
    ctx_lower = context_text.lower()
    return any(re.search(rf"\b{re.escape(t)}\b", ctx_lower) for t in terms)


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


class _VisibleHTMLText(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "svg", "head"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif t in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self.parts.append(text + " ")


def extract_text_from_pdf_bytes(data: bytes, max_chars: int = 200_000) -> str:
    """Extracts readable text from a PDF byte buffer using pure-Python pypdf."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("pypdf is not installed. Run: pip install pypdf") from exc

    reader = PdfReader(io.BytesIO(data))
    pages: list[str] = []
    total = 0
    for idx, page in enumerate(reader.pages):
        txt = (page.extract_text() or "").strip()
        if not txt:
            continue
        block = f"[Page {idx + 1}]\n{txt}"
        pages.append(block)
        total += len(block)
        if total >= max_chars:
            break
    return "\n\n".join(pages)[:max_chars]


def extract_text_from_docx_bytes(data: bytes, max_chars: int = 200_000) -> str:
    """Extracts paragraphs cleanly from a DOCX archive using stdlib zipfile + XML."""
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid DOCX file: missing word/document.xml")
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    for para in root.iter(f"{w_ns}p"):
        runs = [t.text for t in para.iter(f"{w_ns}t") if t.text]
        line = "".join(runs).strip()
        if line:
            paragraphs.append(line)
    return "\n".join(paragraphs)[:max_chars]


def extract_document_text(file_path: str, max_chars: int = 200_000) -> tuple[str, str]:
    """Reads .pdf, .docx, or plain-text file safely and returns (basename, text)."""
    if not file_path or not os.path.isfile(file_path):
        raise ValueError("File does not exist.")
    if os.path.getsize(file_path) > 25 * 1024 * 1024:
        raise ValueError("File exceeds 25 MB limit.")
    name = os.path.basename(file_path)
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        with open(file_path, "rb") as f:
            return (name, extract_text_from_pdf_bytes(f.read(), max_chars=max_chars))
    if ext == ".docx":
        with open(file_path, "rb") as f:
            return (name, extract_text_from_docx_bytes(f.read(), max_chars=max_chars))
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        return (name, f.read(max_chars))


def _validate_public_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only public http:// or https:// URLs are allowed.")
    host = parsed.hostname
    if host.lower() in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Private/local URLs are blocked for security.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname: {host}") from exc
    for info in infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("URL resolves to a private or reserved IP address.")
    return parsed.geturl()


def fetch_url_text(url: str, max_chars: int = 80_000) -> tuple[str, str]:
    """Fetches a public web page safely (SSRF-guarded) and extracts visible text."""
    current = _validate_public_http_url(url)
    with httpx.Client(timeout=8.0, follow_redirects=False, headers={"User-Agent": "Xavi-Meeting-Assistant/0.2"}) as client:
        for _ in range(3):
            resp = client.get(current)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                next_url = urllib.parse.urljoin(current, resp.headers["location"])
                current = _validate_public_http_url(next_url)
                continue
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            raw = resp.content[:1_000_000]
            if "application/pdf" in ctype:
                return (current, extract_text_from_pdf_bytes(raw, max_chars=max_chars))
            text = raw.decode(resp.encoding or "utf-8", errors="replace")
            if "html" in ctype or "<html" in text[:400].lower():
                parser = _VisibleHTMLText()
                parser.feed(text)
                cleaned = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
                return (current, cleaned[:max_chars])
            return (current, text[:max_chars])
    raise ValueError("Too many redirects while fetching URL.")


def parse_ics_events(ics_text: str, limit: int = 20) -> list[dict[str, str]]:
    """Parses basic VEVENT entries from an .ics calendar file using pure stdlib."""
    # Unfold RFC 5545 folded lines
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    events: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in unfolded.splitlines():
        if line.strip() == "BEGIN:VEVENT":
            current = {}
            continue
        if line.strip() == "END:VEVENT" and current is not None:
            if current.get("summary"):
                events.append(current)
                if len(events) >= limit:
                    break
            current = None
            continue
        if current is None or ":" not in line:
            continue
        key_part, val = line.split(":", 1)
        key = key_part.split(";", 1)[0].strip().upper()
        val_clean = val.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").strip()
        if key == "SUMMARY":
            current["summary"] = val_clean
        elif key == "DESCRIPTION":
            current["description"] = val_clean[:4000]
        elif key == "DTSTART":
            current["start"] = val_clean
        elif key == "LOCATION":
            current["location"] = val_clean
    return events
