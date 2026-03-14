"""Analysis provider implementations for the standalone runtime."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from ..core.config import ConfigManager
from ..core.log import logger
from .analytics import GoldenQuote, SummaryTopic, TokenUsage, UserTitle
from .openai_client import OpenAIAnalysisClient


class NoopAnalysisProvider:
    """Fallback provider that keeps the runtime usable without an LLM."""

    async def analyze_topics(
        self,
        messages: list[dict],
        umo: str | None = None,
        session_id: str | None = None,
    ) -> tuple[list[SummaryTopic], TokenUsage]:
        return [], TokenUsage()

    async def analyze_user_titles(
        self,
        messages: list[dict],
        user_activity: dict,
        umo: str | None = None,
        top_users: list[dict] | None = None,
        session_id: str | None = None,
    ) -> tuple[list[UserTitle], TokenUsage]:
        return [], TokenUsage()

    async def analyze_golden_quotes(
        self,
        messages: list[dict],
        umo: str | None = None,
        session_id: str | None = None,
    ) -> tuple[list[GoldenQuote], TokenUsage]:
        return [], TokenUsage()

    async def analyze_all_concurrent(
        self,
        messages: list[dict],
        user_activity: dict,
        umo: str | None = None,
        top_users: list[dict] | None = None,
        topic_enabled: bool = True,
        user_title_enabled: bool = True,
        golden_quote_enabled: bool = True,
    ) -> tuple[list[SummaryTopic], list[UserTitle], list[GoldenQuote], TokenUsage]:
        return [], [], [], TokenUsage()

    async def analyze_incremental_concurrent(
        self,
        messages: list[dict],
        umo: str | None = None,
        topics_per_batch: int = 3,
        quotes_per_batch: int = 3,
        topic_enabled: bool = True,
        golden_quote_enabled: bool = True,
    ) -> tuple[list[SummaryTopic], list[GoldenQuote], TokenUsage]:
        return [], [], TokenUsage()


class OpenAIAnalysisProvider:
    """OpenAI-backed provider using Responses API."""

    def __init__(
        self,
        config_manager: ConfigManager,
        client: OpenAIAnalysisClient,
    ):
        self.config_manager = config_manager
        self.client = client
        self.semaphore = asyncio.Semaphore(config_manager.get_llm_max_concurrent())

    async def close(self) -> None:
        await self.client.close()

    async def analyze_topics(
        self,
        messages: list[dict],
        umo: str | None = None,
        session_id: str | None = None,
    ) -> tuple[list[SummaryTopic], TokenUsage]:
        prompt = self._build_topic_prompt(messages)
        if not prompt:
            return [], TokenUsage()
        response = await self._request(
            task_name="topics",
            model=self.config_manager.get_topic_model() or self.config_manager.get_llm_model(),
            prompt=prompt,
            max_output_tokens=self.config_manager.get_topic_max_tokens(),
            metadata={"umo": umo or "", "session_id": session_id or ""},
        )
        items = self._parse_json_list(response.text)
        topics = [
            SummaryTopic(
                topic=str(item.get("topic") or item.get("name") or "").strip(),
                contributors=[
                    str(contributor).strip()
                    for contributor in item.get("contributors", [])
                    if str(contributor).strip()
                ],
                detail=str(item.get("detail") or "").strip(),
                contributor_ids=[
                    str(contributor_id).strip()
                    for contributor_id in item.get("contributor_ids", [])
                    if str(contributor_id).strip()
                ],
            )
            for item in items
            if str(item.get("topic") or item.get("name") or "").strip()
        ]
        return topics[: self.config_manager.get_max_topics()], response.usage

    async def analyze_user_titles(
        self,
        messages: list[dict],
        user_activity: dict,
        umo: str | None = None,
        top_users: list[dict] | None = None,
        session_id: str | None = None,
    ) -> tuple[list[UserTitle], TokenUsage]:
        prompt = self._build_user_title_prompt(messages, top_users or [])
        if not prompt:
            return [], TokenUsage()
        response = await self._request(
            task_name="user_titles",
            model=self.config_manager.get_user_title_model()
            or self.config_manager.get_llm_model(),
            prompt=prompt,
            max_output_tokens=self.config_manager.get_user_title_max_tokens(),
            metadata={"umo": umo or "", "session_id": session_id or ""},
        )
        items = self._parse_json_list(response.text)
        user_titles = [
            UserTitle(
                name=str(item.get("name") or item.get("nickname") or "").strip(),
                user_id=str(item.get("user_id") or item.get("qq") or "").strip(),
                title=str(item.get("title") or "").strip(),
                mbti=str(item.get("mbti") or "").strip().upper(),
                reason=str(item.get("reason") or "").strip(),
            )
            for item in items
            if str(item.get("title") or "").strip()
        ]
        return user_titles[: self.config_manager.get_max_user_titles()], response.usage

    async def analyze_golden_quotes(
        self,
        messages: list[dict],
        umo: str | None = None,
        session_id: str | None = None,
    ) -> tuple[list[GoldenQuote], TokenUsage]:
        prompt = self._build_golden_quote_prompt(messages)
        if not prompt:
            return [], TokenUsage()
        response = await self._request(
            task_name="golden_quotes",
            model=self.config_manager.get_golden_quote_model()
            or self.config_manager.get_llm_model(),
            prompt=prompt,
            max_output_tokens=self.config_manager.get_golden_quote_max_tokens(),
            metadata={"umo": umo or "", "session_id": session_id or ""},
        )
        items = self._parse_json_list(response.text)
        golden_quotes = [
            GoldenQuote(
                content=str(item.get("content") or "").strip(),
                sender=str(item.get("sender") or item.get("name") or "").strip(),
                reason=str(item.get("reason") or "").strip(),
                user_id=str(item.get("user_id") or item.get("qq") or "").strip(),
            )
            for item in items
            if str(item.get("content") or "").strip()
        ]
        return (
            golden_quotes[: self.config_manager.get_max_golden_quotes()],
            response.usage,
        )

    async def analyze_all_concurrent(
        self,
        messages: list[dict],
        user_activity: dict,
        umo: str | None = None,
        top_users: list[dict] | None = None,
        topic_enabled: bool = True,
        user_title_enabled: bool = True,
        golden_quote_enabled: bool = True,
    ) -> tuple[list[SummaryTopic], list[UserTitle], list[GoldenQuote], TokenUsage]:
        tasks = []
        task_names: list[str] = []
        if topic_enabled:
            tasks.append(self.analyze_topics(messages, umo=umo))
            task_names.append("topics")
        if user_title_enabled:
            tasks.append(
                self.analyze_user_titles(
                    messages,
                    user_activity,
                    umo=umo,
                    top_users=top_users,
                )
            )
            task_names.append("user_titles")
        if golden_quote_enabled:
            tasks.append(self.analyze_golden_quotes(messages, umo=umo))
            task_names.append("golden_quotes")

        if not tasks:
            return [], [], [], TokenUsage()

        results = await asyncio.gather(*tasks, return_exceptions=True)
        topics: list[SummaryTopic] = []
        user_titles: list[UserTitle] = []
        golden_quotes: list[GoldenQuote] = []
        total_usage = TokenUsage()

        for name, result in zip(task_names, results, strict=True):
            if isinstance(result, Exception):
                logger.exception("OpenAI analysis task %s failed", name, exc_info=result)
                continue

            payload, usage = result
            total_usage.prompt_tokens += usage.prompt_tokens
            total_usage.completion_tokens += usage.completion_tokens
            total_usage.total_tokens += usage.total_tokens

            if name == "topics":
                topics = payload
            elif name == "user_titles":
                user_titles = payload
            elif name == "golden_quotes":
                golden_quotes = payload

        return topics, user_titles, golden_quotes, total_usage

    async def analyze_incremental_concurrent(
        self,
        messages: list[dict],
        umo: str | None = None,
        topics_per_batch: int = 3,
        quotes_per_batch: int = 3,
        topic_enabled: bool = True,
        golden_quote_enabled: bool = True,
    ) -> tuple[list[SummaryTopic], list[GoldenQuote], TokenUsage]:
        original_topic_limit = self.config_manager.get_max_topics()
        original_quote_limit = self.config_manager.get_max_golden_quotes()
        topics, _, quotes, usage = await self.analyze_all_concurrent(
            messages=messages,
            user_activity={},
            umo=umo,
            top_users=None,
            topic_enabled=topic_enabled,
            user_title_enabled=False,
            golden_quote_enabled=golden_quote_enabled,
        )
        return topics[:topics_per_batch or original_topic_limit], quotes[
            :quotes_per_batch or original_quote_limit
        ], usage

    async def _request(
        self,
        *,
        task_name: str,
        model: str,
        prompt: str,
        max_output_tokens: int,
        metadata: dict[str, str] | None = None,
    ):
        async with self.semaphore:
            return await self.client.create_text_response(
                task_name=task_name,
                model=model,
                prompt=prompt,
                max_output_tokens=max_output_tokens,
                metadata=metadata,
            )

    def _build_topic_prompt(self, messages: list[dict]) -> str:
        messages_text = self._messages_text(messages)
        if not messages_text:
            return ""
        template = self.config_manager.get_topic_analysis_prompt()
        return self._safe_format(
            template,
            max_topics=self.config_manager.get_max_topics(),
            messages_text=messages_text,
        )

    def _build_user_title_prompt(
        self,
        messages: list[dict],
        top_users: list[dict],
    ) -> str:
        messages_text = self._messages_text(messages)
        top_users_text = "\n".join(
            (
                f"- {user.get('nickname') or user.get('user_id')} "
                f"(user_id={user.get('user_id')}, messages={user.get('message_count')}, "
                f"chars={user.get('char_count')}, emoji={user.get('emoji_count')})"
            )
            for user in top_users[: self.config_manager.get_max_user_titles()]
        )
        template = self.config_manager.get_user_title_analysis_prompt()
        return self._safe_format(
            template,
            max_user_titles=self.config_manager.get_max_user_titles(),
            messages_text=messages_text or "本轮为增量最终报告，未提供原始消息片段。",
            top_users_text=top_users_text or "暂无活跃用户数据",
        )

    def _build_golden_quote_prompt(self, messages: list[dict]) -> str:
        messages_text = self._messages_text(messages)
        if not messages_text:
            return ""
        template = self.config_manager.get_golden_quote_analysis_prompt()
        return self._safe_format(
            template,
            max_golden_quotes=self.config_manager.get_max_golden_quotes(),
            messages_text=messages_text,
        )

    def _messages_text(self, messages: list[dict]) -> str:
        lines: list[str] = []
        for message in messages:
            timestamp = message.get("time")
            time_text = ""
            if timestamp:
                try:
                    from datetime import datetime

                    time_text = datetime.fromtimestamp(timestamp).strftime("%H:%M")
                except Exception:
                    time_text = "??:??"

            sender = message.get("sender", {})
            sender_id = str(sender.get("user_id", ""))
            nickname = str(sender.get("card") or sender.get("nickname") or sender_id)
            text_parts: list[str] = []
            for segment in message.get("message", []):
                if segment.get("type") == "text":
                    text_parts.append(str(segment.get("data", {}).get("text", "")))
            text = "".join(text_parts).strip()
            if text:
                lines.append(f"[{time_text}] [{sender_id}] {nickname}: {text}")
        return "\n".join(lines)

    def _safe_format(self, template: str, **kwargs: Any) -> str:
        try:
            return template.format(**kwargs)
        except Exception:
            logger.exception("Prompt template formatting failed")
            return template

    def _parse_json_list(self, text: str) -> list[dict[str, Any]]:
        cleaned = text.strip()
        if not cleaned:
            return []
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)

        for candidate in (cleaned, self._extract_json_block(cleaned)):
            if not candidate:
                continue
            try:
                data = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            if isinstance(data, dict):
                for key in ("items", "data", "results", "topics", "quotes", "titles"):
                    value = data.get(key)
                    if isinstance(value, list):
                        return [item for item in value if isinstance(item, dict)]
        logger.warning("Failed to parse JSON list from OpenAI output: %s", cleaned[:200])
        return []

    def _extract_json_block(self, text: str) -> str:
        start_positions = [
            position for position in (text.find("["), text.find("{")) if position != -1
        ]
        if not start_positions:
            return ""
        start = min(start_positions)
        stack: list[str] = []
        opening = {"[": "]", "{": "}"}
        closing = {"]", "}"}
        for index in range(start, len(text)):
            char = text[index]
            if char in opening:
                stack.append(opening[char])
            elif char in closing:
                if not stack or char != stack[-1]:
                    return ""
                stack.pop()
                if not stack:
                    return text[start : index + 1]
        return ""
