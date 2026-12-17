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
        mock_response.json = AsyncMock(
            return_value={"choices": [{"message": {"content": '{"action": "ask_clarification"}'}}]}
        )

        mock_post_ctx = AsyncMock()
        mock_post_ctx.__aenter__.return_value = mock_response
        mock_post_ctx.__aexit__.return_value = None

        mock_session = MagicMock()
        mock_session.post.return_value = mock_post_ctx

        mock_session_ctx = AsyncMock()
        mock_session_ctx.__aenter__.return_value = mock_session
        mock_session_ctx.__aexit__.return_value = None

        fake_aiohttp = types.ModuleType("aiohttp")
        fake_aiohttp.ClientSession = MagicMock(return_value=mock_session_ctx)  # type: ignore[attr-defined]
        fake_aiohttp.ClientTimeout = MagicMock()  # type: ignore[attr-defined]

        with patch.dict(sys.modules, {"aiohttp": fake_aiohttp}):
            client = MistralClient(api_key="test-key", model="mistral-small-latest")
            result = await client.complete([{"role": "user", "content": "Привет"}])

        assert result == '{"action": "ask_clarification"}'
        mock_session.post.assert_called_once()
        call_args = mock_session.post.call_args
        assert call_args.args[0] == "https://api.mistral.ai/v1/chat/completions"
        assert call_args.kwargs["json"]["model"] == "mistral-small-latest"
        assert call_args.kwargs["json"]["response_format"] == {"type": "json_object"}

    asyncio.run(scenario())
