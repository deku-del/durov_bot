# filename: llm_clients.py
"""Клиенты для работы с LLM: нативный Google Gemini SDK и заглушка для MockAgent."""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class LLMClientProtocol(Protocol):
    """Единый протокол для LLM-клиентов (Gemini или MockAgent)."""

    async def complete(self, messages: list[dict[str, str]]) -> str:
        """Принимает историю сообщений и возвращает сырой JSON-ответ модели."""
        ...


class GeminiClient:
    """Нативный клиент Google Gemini (через google-genai, без OpenAI)."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        temperature: float = 0.2,
        timeout_seconds: float = 15.0,
        max_output_tokens: int = 600,
    ) -> None:
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        self._max_output_tokens = max_output_tokens

    async def complete(self, messages: list[dict[str, str]]) -> str:
        """Отправляет сообщения в Gemini в неблокирующем режиме и возвращает JSON-строку."""
        from google.genai import types

        system_prompt = ""
        dialogue_lines: list[str] = []

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_prompt = content
            elif role == "assistant":
                dialogue_lines.append(f"ASSISTANT: {content}")
            else:
                dialogue_lines.append(f"USER: {content}")

        contents = "\n\n".join(dialogue_lines)

        config = types.GenerateContentConfig(
            temperature=self._temperature,
            max_output_tokens=self._max_output_tokens,
            response_mime_type="application/json",
            system_instruction=system_prompt or None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

        try:
            # Используем нативный async-клиент google-genai без лишних потоков.
            response = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
            return response.text or ""
        except TimeoutError:
            logger.error("Таймаут Gemini API (%s сек)", self._timeout_seconds)
            return ""
        except Exception as exc:
            logger.error("Ошибка Gemini API: %s", exc)
            return ""


class MistralClient:
    """Асинхронный клиент Mistral AI API (через httpx)."""

    def __init__(
        self,
        api_key: str,
        model: str = "mistral-small-latest",
        temperature: float = 0.2,
        timeout_seconds: float = 15.0,
        max_output_tokens: int = 600,
        base_url: str = "https://api.mistral.ai/v1",
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self._base_url = base_url.rstrip("/")

    async def complete(self, messages: list[dict[str, str]]) -> str:
        """Отправляет сообщения в Mistral AI API и возвращает JSON-строку."""
        import aiohttp

        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": self._max_output_tokens,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        try:
            timeout = aiohttp.ClientTimeout(total=self._timeout_seconds)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{self._base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as response:
                    response.raise_for_status()
                    data = await response.json()
            choices = data.get("choices") or []
            if not choices:
                return ""
            return choices[0].get("message", {}).get("content") or ""
        except TimeoutError:
            logger.error("Таймаут Mistral AI API (%s сек)", self._timeout_seconds)
            return ""
        except Exception as exc:
            logger.error("Ошибка Mistral AI API: %s", exc)
            return ""


class MockLLMClient:
    """Заглушка для режима USE_MOCK_AGENT=true (когда решения формирует MockAgent)."""

    async def complete(self, messages: list[dict[str, str]]) -> str:
        return ""
