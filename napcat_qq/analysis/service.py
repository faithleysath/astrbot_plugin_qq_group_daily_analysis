"""Daily analysis service for the standalone runtime."""

from __future__ import annotations

import asyncio
import datetime as dt
import time as time_mod
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from ..core.config import ConfigManager
from ..core.log import logger
from ..integration.adapter import NapCatQQAdapter
from ..storage.sqlite import SqliteStore
from .analytics import (
    AnalysisDomainService,
    MessageCleanerService,
    StatisticsService,
)
from .formatter import build_text_report
from .incremental import IncrementalBatch, IncrementalMergeService
from .providers import NoopAnalysisProvider


@dataclass(slots=True)
class DailyAnalysisOutcome:
    success: bool
    report_text: str
    group_id: str
    group_name: str
    reason: str = ""
    analysis_result: dict[str, Any] | None = None


@dataclass(slots=True)
class IncrementalAnalysisOutcome:
    success: bool
    group_id: str
    reason: str = ""
    batch_summary: dict[str, Any] | None = None
    messages_count: int = 0


class DailyAnalysisService:
    """Standalone daily analysis workflow for manual QQ commands."""

    def __init__(
        self,
        config_manager: ConfigManager,
        adapter: NapCatQQAdapter,
        history_store: SqliteStore,
        analysis_provider: NoopAnalysisProvider,
    ):
        self.config_manager = config_manager
        self.adapter = adapter
        self.history_store = history_store
        self.analysis_provider = analysis_provider
        self.statistics_service = StatisticsService()
        self.analysis_domain_service = AnalysisDomainService()
        self.message_cleaner = MessageCleanerService()
        self.incremental_merge_service = IncrementalMergeService()
        self._group_locks: dict[str, asyncio.Lock] = {}

    def _get_group_lock(self, group_id: str) -> asyncio.Lock:
        if group_id not in self._group_locks:
            self._group_locks[group_id] = asyncio.Lock()
        return self._group_locks[group_id]

    async def run_analysis(
        self,
        group_id: str,
        days: int | None = None,
        manual: bool = True,
    ) -> DailyAnalysisOutcome:
        """Run one analysis for a group."""
        async with self._get_group_lock(group_id):
            return await self._run_analysis_locked(
                group_id=group_id,
                days=days,
                manual=manual,
            )

    async def run_manual_analysis(
        self,
        group_id: str,
        days: int | None = None,
    ) -> DailyAnalysisOutcome:
        """Run a manual text analysis for a group."""
        return await self.run_analysis(group_id=group_id, days=days, manual=True)

    async def _run_analysis_locked(
        self,
        group_id: str,
        days: int | None,
        manual: bool,
    ) -> DailyAnalysisOutcome:
        analysis_days = days or self.config_manager.get_analysis_days()
        max_messages = self.config_manager.get_max_messages()

        raw_messages = await self.adapter.fetch_messages(
            group_id=group_id,
            days=analysis_days,
            max_count=max_messages,
        )
        if not raw_messages:
            return DailyAnalysisOutcome(
                success=False,
                report_text="最近没有可用于分析的群消息。",
                group_id=group_id,
                group_name=group_id,
                reason="no_messages",
            )

        cleaned_messages = self.message_cleaner.clean_messages(
            raw_messages,
            bot_self_ids=self.config_manager.get_bot_self_ids(),
            filter_commands=True,
        )
        if not cleaned_messages:
            return DailyAnalysisOutcome(
                success=False,
                report_text="抓到了消息，但清洗后没有可分析内容。",
                group_id=group_id,
                group_name=group_id,
                reason="no_clean_messages",
            )

        threshold = self.config_manager.get_min_messages_threshold()
        if not manual and len(cleaned_messages) < threshold:
            return DailyAnalysisOutcome(
                success=False,
                report_text=(
                    f"有效消息数 {len(cleaned_messages)} 未达到自动分析阈值 {threshold}，已跳过。"
                ),
                group_id=group_id,
                group_name=group_id,
                reason="below_threshold",
            )

        statistics = await asyncio.to_thread(
            self.statistics_service.calculate_group_statistics,
            cleaned_messages,
        )
        user_activity = await asyncio.to_thread(
            self.analysis_domain_service.analyze_user_activity,
            cleaned_messages,
            self.config_manager.get_bot_self_ids(),
        )
        top_users = self.analysis_domain_service.get_top_users(
            user_activity,
            limit=self.config_manager.get_max_user_titles(),
        )

        topic_enabled = self.config_manager.get_topic_analysis_enabled()
        user_title_enabled = self.config_manager.get_user_title_analysis_enabled()
        golden_quote_enabled = self.config_manager.get_golden_quote_analysis_enabled()
        llm_enabled = any((topic_enabled, user_title_enabled, golden_quote_enabled))

        topics = []
        user_titles = []
        golden_quotes = []
        total_token_usage = statistics.token_usage

        if llm_enabled:
            legacy_messages = self.statistics_service._convert_to_legacy_dict(
                cleaned_messages
            )
            (
                topics,
                user_titles,
                golden_quotes,
                total_token_usage,
            ) = await self.analysis_provider.analyze_all_concurrent(
                legacy_messages,
                user_activity,
                umo=f"onebot:GroupMessage:{group_id}",
                top_users=top_users,
                topic_enabled=topic_enabled,
                user_title_enabled=user_title_enabled,
                golden_quote_enabled=golden_quote_enabled,
            )

        statistics.token_usage = total_token_usage
        statistics.golden_quotes = golden_quotes
        group_name = await self.adapter.get_group_name(group_id)

        analysis_result = {
            "statistics": statistics,
            "topics": topics,
            "user_titles": user_titles,
            "golden_quotes": golden_quotes,
            "user_activity": user_activity,
            "top_users": top_users,
        }
        await self.history_store.save_analysis(group_id, analysis_result)

        report_text = build_text_report(
            group_name=group_name,
            days=analysis_days,
            statistics=statistics,
            top_users=top_users,
            topics=topics,
            user_titles=user_titles,
            golden_quotes=golden_quotes,
            llm_enabled=llm_enabled,
        )
        logger.info(
            "Analysis completed for group %s with %s cleaned messages (manual=%s)",
            group_id,
            len(cleaned_messages),
            manual,
        )
        return DailyAnalysisOutcome(
            success=True,
            report_text=report_text,
            group_id=group_id,
            group_name=group_name,
            analysis_result=analysis_result,
        )

    async def run_incremental_analysis(
        self,
        group_id: str,
    ) -> IncrementalAnalysisOutcome:
        """Collect one incremental batch."""
        async with self._get_group_lock(group_id):
            analysis_days = self.config_manager.get_analysis_days()
            max_messages = self.config_manager.get_incremental_max_messages()
            raw_messages = await self.adapter.fetch_messages(
                group_id=group_id,
                days=analysis_days,
                max_count=max_messages,
            )
            if not raw_messages:
                return IncrementalAnalysisOutcome(
                    success=False,
                    group_id=group_id,
                    reason="no_messages",
                )

            cleaned_messages = self.message_cleaner.clean_messages(
                raw_messages,
                bot_self_ids=self.config_manager.get_bot_self_ids(),
                filter_commands=True,
            )
            last_analyzed_ts = await self.history_store.get_last_analyzed_timestamp(group_id)
            if last_analyzed_ts > 0:
                cleaned_messages = [
                    message
                    for message in cleaned_messages
                    if message.timestamp > last_analyzed_ts
                ]

            min_messages = self.config_manager.get_incremental_min_messages()
            if len(cleaned_messages) < min_messages:
                return IncrementalAnalysisOutcome(
                    success=False,
                    group_id=group_id,
                    reason="below_threshold",
                    messages_count=len(cleaned_messages),
                )

            statistics = await asyncio.to_thread(
                self.statistics_service.calculate_group_statistics,
                cleaned_messages,
            )
            user_activity = await asyncio.to_thread(
                self.analysis_domain_service.analyze_user_activity,
                cleaned_messages,
                self.config_manager.get_bot_self_ids(),
            )
            hourly_msg_counts, hourly_char_counts = self._compute_hourly_counts(
                cleaned_messages
            )

            topics = []
            golden_quotes = []
            token_usage = statistics.token_usage
            if any(
                (
                    self.config_manager.get_topic_analysis_enabled(),
                    self.config_manager.get_golden_quote_analysis_enabled(),
                )
            ):
                legacy_messages = self.statistics_service._convert_to_legacy_dict(
                    cleaned_messages
                )
                (
                    topics,
                    golden_quotes,
                    token_usage,
                ) = await self.analysis_provider.analyze_incremental_concurrent(
                    legacy_messages,
                    umo=f"onebot:GroupMessage:{group_id}",
                    topics_per_batch=self.config_manager.get_incremental_topics_per_batch(),
                    quotes_per_batch=self.config_manager.get_incremental_quotes_per_batch(),
                    topic_enabled=self.config_manager.get_topic_analysis_enabled(),
                    golden_quote_enabled=self.config_manager.get_golden_quote_analysis_enabled(),
                )

            last_message_timestamp = max(
                (message.timestamp for message in cleaned_messages),
                default=0,
            )
            batch = IncrementalBatch(
                group_id=group_id,
                timestamp=time_mod.time(),
                messages_count=len(cleaned_messages),
                characters_count=sum(
                    message.get_text_length() for message in cleaned_messages
                ),
                hourly_msg_counts={str(key): value for key, value in hourly_msg_counts.items()},
                hourly_char_counts={str(key): value for key, value in hourly_char_counts.items()},
                user_stats=self._convert_user_activity_for_merge(
                    user_activity,
                    cleaned_messages,
                ),
                emoji_stats={
                    "face_count": statistics.emoji_statistics.face_count,
                    "mface_count": statistics.emoji_statistics.mface_count,
                    "bface_count": statistics.emoji_statistics.bface_count,
                    "sface_count": statistics.emoji_statistics.sface_count,
                    "other_emoji_count": statistics.emoji_statistics.other_emoji_count,
                    "face_details": statistics.emoji_statistics.face_details,
                },
                topics=[
                    {
                        "topic": topic.topic,
                        "contributors": topic.contributors,
                        "detail": topic.detail,
                        "contributor_ids": topic.contributor_ids,
                    }
                    for topic in topics
                ],
                golden_quotes=[
                    {
                        "content": quote.content,
                        "sender": quote.sender,
                        "reason": quote.reason,
                        "user_id": quote.user_id,
                    }
                    for quote in golden_quotes
                ],
                token_usage={
                    "prompt_tokens": token_usage.prompt_tokens,
                    "completion_tokens": token_usage.completion_tokens,
                    "total_tokens": token_usage.total_tokens,
                },
                last_message_timestamp=last_message_timestamp,
                participant_ids=list({message.sender_id for message in cleaned_messages}),
            )

            await self.history_store.save_batch(batch)
            await self.history_store.update_last_analyzed_timestamp(
                group_id,
                last_message_timestamp,
            )

            logger.info(
                "Incremental analysis saved batch for group %s with %s messages",
                group_id,
                len(cleaned_messages),
            )
            return IncrementalAnalysisOutcome(
                success=True,
                group_id=group_id,
                batch_summary=batch.get_summary(),
                messages_count=len(cleaned_messages),
            )

    async def run_incremental_final_report(
        self,
        group_id: str,
    ) -> DailyAnalysisOutcome:
        """Build a final report from incremental batches inside the current window."""
        async with self._get_group_lock(group_id):
            analysis_days = self.config_manager.get_analysis_days()
            window_end = time_mod.time()
            window_start = window_end - (analysis_days * 24 * 3600)
            batches = await self.history_store.query_batches(
                group_id,
                window_start,
                window_end,
            )
            if not batches:
                return DailyAnalysisOutcome(
                    success=False,
                    report_text="当前滑动窗口内没有增量分析数据。",
                    group_id=group_id,
                    group_name=group_id,
                    reason="no_incremental_data",
                )

            state = self.incremental_merge_service.merge_batches(
                batches,
                window_start,
                window_end,
            )
            user_titles = []
            if (
                self.config_manager.get_user_title_analysis_enabled()
                and state.user_activities
            ):
                top_users = state.get_user_activity_ranking(
                    self.config_manager.get_max_user_titles()
                )
                user_titles, title_usage = await self.analysis_provider.analyze_user_titles(
                    messages=[],
                    user_activity=state.user_activities,
                    umo=f"onebot:GroupMessage:{group_id}",
                    top_users=top_users,
                )
                state.total_token_usage["prompt_tokens"] += title_usage.prompt_tokens
                state.total_token_usage["completion_tokens"] += (
                    title_usage.completion_tokens
                )
                state.total_token_usage["total_tokens"] += title_usage.total_tokens

            analysis_result = self.incremental_merge_service.build_analysis_result(
                state,
                user_titles=user_titles,
            )
            await self.history_store.save_analysis(group_id, analysis_result)
            group_name = await self.adapter.get_group_name(group_id)
            report_text = build_text_report(
                group_name=group_name,
                days=analysis_days,
                statistics=analysis_result["statistics"],
                top_users=analysis_result.get("top_users", []),
                topics=analysis_result.get("topics", []),
                user_titles=analysis_result.get("user_titles", []),
                golden_quotes=analysis_result.get("golden_quotes", []),
                llm_enabled=any(
                    (
                        self.config_manager.get_topic_analysis_enabled(),
                        self.config_manager.get_user_title_analysis_enabled(),
                        self.config_manager.get_golden_quote_analysis_enabled(),
                    )
                ),
            )
            logger.info(
                "Built incremental final report for group %s from %s batches",
                group_id,
                len(batches),
            )
            return DailyAnalysisOutcome(
                success=True,
                report_text=report_text,
                group_id=group_id,
                group_name=group_name,
                analysis_result=analysis_result,
            )

    @staticmethod
    def _compute_hourly_counts(
        messages,
    ) -> tuple[dict[int, int], dict[int, int]]:
        hourly_msg: dict[int, int] = defaultdict(int)
        hourly_char: dict[int, int] = defaultdict(int)
        for message in messages:
            hour = dt.datetime.fromtimestamp(message.timestamp).hour
            hourly_msg[hour] += 1
            hourly_char[hour] += message.get_text_length()
        return dict(hourly_msg), dict(hourly_char)

    @staticmethod
    def _convert_user_activity_for_merge(
        user_activity: dict[str, dict],
        messages,
    ) -> dict[str, dict]:
        user_last_time: dict[str, int] = {}
        for message in messages:
            user_last_time[message.sender_id] = max(
                user_last_time.get(message.sender_id, 0),
                message.timestamp,
            )

        converted: dict[str, dict] = {}
        for user_id, stats in user_activity.items():
            converted[user_id] = {
                "nickname": stats.get("nickname", user_id),
                "message_count": stats.get("message_count", 0),
                "char_count": stats.get("char_count", 0),
                "emoji_count": stats.get("emoji_count", 0),
                "reply_count": stats.get("reply_count", 0),
                "hours": dict(stats.get("hours", {})),
                "last_message_time": user_last_time.get(user_id, 0),
            }
        return converted
