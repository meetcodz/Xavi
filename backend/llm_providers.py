"""Unified async LLM provider abstraction (Gemini Flash, Ollama NDJSON, OpenAI-Compatible SSE)."""

import asyncio
import base64
import json
from abc import ABC, abstractmethod
from typing import AsyncGenerator

import httpx

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

from logger import setup_logger

logger = setup_logger("xavi.llm")


class LLMProvider(ABC):
    name: str

    @property
    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.45,
        thinking_budget: int = 256,
        image_base64: str | None = None,
    ) -> AsyncGenerator[str, None]: ...

    @abstractmethod
    async def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        thinking_budget: int = 0,
    ) -> str: ...

    async def embed_texts(self, texts: list[str]) -> tuple[str, list[list[float]]]:
        """Optional embedding hook; returns (model_name, vectors) or ('', [])."""
        return ("", [])


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key.strip()
        self.model = model
        self._client = (
            genai.Client(api_key=self.api_key) if (genai and self.api_key) else None
        )

    def update_api_key(self, api_key: str) -> None:
        cleaned = api_key.strip()
        if cleaned == self.api_key and self._client is not None:
            return
        self.api_key = cleaned
        self._client = (
            genai.Client(api_key=self.api_key) if (genai and self.api_key) else None
        )

    @property
    def is_available(self) -> bool:
        return self._client is not None

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.45,
        thinking_budget: int = 256,
        image_base64: str | None = None,
    ) -> AsyncGenerator[str, None]:
        if not self._client or types is None:
            raise RuntimeError("Missing GEMINI_API_KEY.")

        contents: object = user_prompt
        if image_base64:
            img_bytes = base64.b64decode(image_base64)
            contents = [
                types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                user_prompt
                + "\n(Use what is visible on the shared screen above to answer accurately.)",
            ]

        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature,
            thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
        )
        stream = await self._client.aio.models.generate_content_stream(
            model=self.model, contents=contents, config=config
        )
        async for chunk in stream:
            if chunk.text:
                yield chunk.text

    async def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        thinking_budget: int = 0,
    ) -> str:
        if not self._client or types is None:
            raise RuntimeError("Missing GEMINI_API_KEY.")
        cfg_kwargs: dict = {
            "temperature": temperature,
            "thinking_config": types.ThinkingConfig(thinking_budget=thinking_budget),
        }
        if system_prompt:
            cfg_kwargs["system_instruction"] = system_prompt
        res = await asyncio.wait_for(
            self._client.aio.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kwargs),
            ),
            timeout=30.0,
        )
        return (res.text or "").strip()

    async def embed_texts(self, texts: list[str]) -> tuple[str, list[list[float]]]:
        if not self._client or not texts:
            return ("", [])
        emb_model = "text-embedding-004"
        try:
            res = await asyncio.wait_for(
                self._client.aio.models.embed_content(
                    model=emb_model, contents=texts
                ),
                timeout=15.0,
            )
            vectors = [list(e.values) for e in (res.embeddings or []) if getattr(e, "values", None)]
            if len(vectors) == len(texts):
                return (emb_model, vectors)
        except Exception as exc:
            logger.debug("Gemini embedding skipped: %s", exc)
        return ("", [])


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "llama3.2",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model.strip() or "llama3.2"

    @property
    def is_available(self) -> bool:
        return True

    async def list_models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=1.2) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        except Exception as exc:
            logger.debug("Ollama model probe skipped: %s", exc)
            return []

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.45,
        thinking_budget: int = 0,
        image_base64: str | None = None,
    ) -> AsyncGenerator[str, None]:
        user_msg: dict = {"role": "user", "content": user_prompt}
        if image_base64:
            user_msg["images"] = [image_base64]

        payload = {
            "model": self.model,
            "stream": True,
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": system_prompt},
                user_msg,
            ],
        }
        timeout = httpx.Timeout(connect=3.0, read=45.0, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/chat", json=payload
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    content = (data.get("message") or {}).get("content", "")
                    if content:
                        yield content
                    if data.get("done"):
                        break

    async def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        thinking_budget: int = 0,
    ) -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": temperature},
            "messages": messages,
        }
        timeout = httpx.Timeout(connect=3.0, read=60.0, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return ((data.get("message") or {}).get("content") or "").strip()

    async def embed_texts(self, texts: list[str]) -> tuple[str, list[list[float]]]:
        if not texts:
            return ("", [])
        emb_model = "nomic-embed-text"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": emb_model, "input": texts},
                )
                resp.raise_for_status()
                data = resp.json()
                vecs = data.get("embeddings") or []
                if len(vecs) == len(texts):
                    return (f"ollama:{emb_model}", vecs)
        except Exception as exc:
            logger.debug("Ollama embedding skipped: %s", exc)
        return ("", [])


class OpenAICompatibleProvider(LLMProvider):
    """Generic OpenAI-compatible SSE provider (Groq, OpenRouter, LM Studio, DeepSeek, OpenAI)."""

    name = "openai"

    def __init__(
        self,
        base_url: str = "https://api.groq.com/openai/v1",
        api_key: str = "",
        model: str = "llama-3.3-70b-versatile",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip() or "llama-3.3-70b-versatile"

    def update(self, *, base_url: str | None = None, api_key: str | None = None, model: str | None = None) -> None:
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
        if api_key is not None:
            self.api_key = api_key.strip()
        if model is not None and model.strip():
            self.model = model.strip()

    @property
    def is_available(self) -> bool:
        # Local endpoints like LM Studio (localhost) don't require an API key
        is_local = any(h in self.base_url for h in ("localhost", "127.0.0.1"))
        return bool(self.base_url and self.model and (self.api_key or is_local))

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def stream_chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.45,
        thinking_budget: int = 0,
        image_base64: str | None = None,
    ) -> AsyncGenerator[str, None]:
        user_content: object = user_prompt
        if image_base64:
            user_content = [
                {"type": "text", "text": user_prompt + "\n(Use the shared screen image above.)"},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"},
                },
            ]

        payload = {
            "model": self.model,
            "stream": True,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        timeout = httpx.Timeout(connect=4.0, read=45.0, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    stripped = line.strip()
                    if not stripped or not stripped.startswith("data:"):
                        continue
                    data_str = stripped[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    delta = (choices[0].get("delta") or {}).get("content")
                    if delta:
                        yield delta

    async def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        thinking_budget: int = 0,
    ) -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": self.model,
            "stream": False,
            "temperature": temperature,
            "messages": messages,
        }
        timeout = httpx.Timeout(connect=4.0, read=60.0, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                return ""
            return ((choices[0].get("message") or {}).get("content") or "").strip()

    async def embed_texts(self, texts: list[str]) -> tuple[str, list[list[float]]]:
        if not self.is_available or not texts:
            return ("", [])
        emb_model = "text-embedding-3-small"
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    f"{self.base_url}/embeddings",
                    headers=self._headers(),
                    json={"model": emb_model, "input": texts},
                )
                resp.raise_for_status()
                data = resp.json()
                items = sorted(data.get("data") or [], key=lambda x: x.get("index", 0))
                vecs = [it.get("embedding", []) for it in items]
                if len(vecs) == len(texts) and all(vecs):
                    return (f"openai:{emb_model}", vecs)
        except Exception as exc:
            logger.debug("OpenAI-compatible embedding skipped: %s", exc)
        return ("", [])
