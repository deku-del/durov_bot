# filename: test_llm_clients.py
"""Юнит-тесты для MistralClient."""

from __future__ import annotations

import asyncio
import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

from llm_clients import MistralClient


def test_mistral_client_complete_returns_content() -> None:
    async def scenario() -> None:
        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "choices": [{"message": {"content": '{"action": "ask_clarification"}'}}]
        }

        mock_http = AsyncMock()
        mock_http.post.return_value = mock_response
        mock_http.__aenter__.return_value = mock_http
        mock_http.__aexit__.return_value = None

        fake_httpx = types.ModuleType("httpx")
        fake_httpx.AsyncClient = MagicMock(return_value=mock_http)  # type: ignore[attr-defined]
        fake_httpx.TimeoutException = TimeoutError  # type: ignore[attr-defined]

        with patch.dict(sys.modules, {"httpx": fake_httpx}):
            client = MistralClient(api_key="test-key", model="mistral-small-latest")
            result = await client.complete([{"role": "user", "content": "Привет"}])

        assert result == '{"action": "ask_clarification"}'
        mock_http.post.assert_awaited_once()
        call_args = mock_http.post.call_args
        assert call_args.args[0] == "https://api.mistral.ai/v1/chat/completions"
        assert call_args.kwargs["json"]["model"] == "mistral-small-latest"
        assert call_args.kwargs["json"]["response_format"] == {"type": "json_object"}

    asyncio.run(scenario())
