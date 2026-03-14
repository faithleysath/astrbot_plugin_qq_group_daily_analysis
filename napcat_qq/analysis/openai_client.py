"""Official OpenAI client wrapper for the standalone runtime."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI, DefaultAioHttpClient

from ..core.config import ConfigManager
from ..core.log import logger
from .analytics import TokenUsage


@dataclass(slots=True)
class OpenAITextResponse:
    text: str
    usage: TokenUsage
    raw_response: Any


class OpenAIAnalysisClient:
    """Thin wrapper around AsyncOpenAI Responses API."""

    def __init__(self, config_manager: ConfigManager):
        self.config_manager = config_manager
        http_client: Any = None
        try:
            http_client = DefaultAioHttpClient()
        except RuntimeError:
            logger.info("openai[aiohttp] extra not available; falling back to default async HTTP client")

        client_kwargs: dict[str, Any] = {
            "api_key": config_manager.get_llm_api_key(),
            "timeout": config_manager.get_llm_timeout_seconds(),
            "max_retries": 0,
        }
        if http_client is not None:
            client_kwargs["http_client"] = http_client
        base_url = config_manager.get_llm_base_url().strip()
        if base_url:
            client_kwargs["base_url"] = base_url
        self.client = AsyncOpenAI(**client_kwargs)
        self.debug_dir = (
            Path("data") / "debug" / "openai"
            if config_manager.get_debug_mode()
            else None
        )

    async def close(self) -> None:
        await self.client.close()

    async def create_text_response(
        self,
        *,
        task_name: str,
        model: str,
        prompt: str,
        max_output_tokens: int,
        metadata: dict[str, str] | None = None,
    ) -> OpenAITextResponse:
        """Send one Responses API request and normalize text plus usage."""
        response = await self.client.responses.create(
            model=model,
            input=prompt,
            max_output_tokens=max_output_tokens,
            metadata=metadata or {},
        )
        text = getattr(response, "output_text", "") or ""
        usage_obj = getattr(response, "usage", None)
        usage = TokenUsage(
            prompt_tokens=getattr(usage_obj, "input_tokens", 0) or 0,
            completion_tokens=getattr(usage_obj, "output_tokens", 0) or 0,
            total_tokens=getattr(usage_obj, "total_tokens", 0) or 0,
        )

        if self.debug_dir is not None:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            response_id = getattr(response, "id", "unknown")
            debug_path = self.debug_dir / f"{task_name}_{response_id}.json"
            debug_path.write_text(
                json.dumps(
                    {
                        "task_name": task_name,
                        "model": model,
                        "prompt": prompt,
                        "output_text": text,
                        "usage": usage.__dict__,
                        "raw_response": response.model_dump(mode="json"),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        logger.info(
            "OpenAI task=%s model=%s tokens=%s",
            task_name,
            model,
            usage.total_tokens,
        )
        return OpenAITextResponse(text=text, usage=usage, raw_response=response)
