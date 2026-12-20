"""Unified async LLM provider abstraction (Gemini Flash + local Ollama NDJSON streaming)."""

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
        temperature: float = 0.6,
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
        temperature: float = 0.6,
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
        temperature: float = 0.6,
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
