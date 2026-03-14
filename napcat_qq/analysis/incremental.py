"""Incremental analysis entities and merge logic."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .analytics import (
    ActivityVisualization,
    EmojiStatistics,
    GoldenQuote,
    GroupStatistics,
    SummaryTopic,
    TokenUsage,
)


@dataclass
class IncrementalBatch:
    group_id: str = ""
    batch_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: float = field(default_factory=time.time)
    messages_count: int = 0
    characters_count: int = 0
    hourly_msg_counts: dict[str, int] = field(default_factory=dict)
    hourly_char_counts: dict[str, int] = field(default_factory=dict)
    user_stats: dict[str, dict] = field(default_factory=dict)
    emoji_stats: dict[str, Any] = field(default_factory=dict)
    topics: list[dict] = field(default_factory=list)
    golden_quotes: list[dict] = field(default_factory=list)
    token_usage: dict[str, int] = field(
        default_factory=lambda: {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
    )
    last_message_timestamp: int = 0
    participant_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "batch_id": self.batch_id,
            "timestamp": self.timestamp,
            "messages_count": self.messages_count,
            "characters_count": self.characters_count,
            "hourly_msg_counts": self.hourly_msg_counts,
            "hourly_char_counts": self.hourly_char_counts,
            "user_stats": self.user_stats,
            "emoji_stats": self.emoji_stats,
            "topics": self.topics,
            "golden_quotes": self.golden_quotes,
            "token_usage": self.token_usage,
            "last_message_timestamp": self.last_message_timestamp,
            "participant_ids": self.participant_ids,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IncrementalBatch":
        return cls(
            group_id=str(data.get("group_id", "")),
            batch_id=str(data.get("batch_id", "")),
            timestamp=float(data.get("timestamp", 0.0)),
            messages_count=int(data.get("messages_count", 0)),
            characters_count=int(data.get("characters_count", 0)),
            hourly_msg_counts=dict(data.get("hourly_msg_counts", {})),
            hourly_char_counts=dict(data.get("hourly_char_counts", {})),
            user_stats=dict(data.get("user_stats", {})),
            emoji_stats=dict(data.get("emoji_stats", {})),
            topics=list(data.get("topics", [])),
            golden_quotes=list(data.get("golden_quotes", [])),
            token_usage=dict(data.get("token_usage", {})),
            last_message_timestamp=int(data.get("last_message_timestamp", 0)),
            participant_ids=[str(item) for item in data.get("participant_ids", [])],
        )

    def get_summary(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id[:8],
            "timestamp": datetime.fromtimestamp(self.timestamp).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "messages_count": self.messages_count,
            "topics_count": len(self.topics),
            "quotes_count": len(self.golden_quotes),
            "participants": len(self.participant_ids),
        }


@dataclass
class IncrementalState:
    group_id: str = ""
    window_start: float = 0.0
    window_end: float = 0.0
    topics: list[dict] = field(default_factory=list)
    golden_quotes: list[dict] = field(default_factory=list)
    hourly_message_counts: dict[str, int] = field(default_factory=dict)
    hourly_character_counts: dict[str, int] = field(default_factory=dict)
    user_activities: dict[str, dict] = field(default_factory=dict)
    emoji_counts: dict[str, Any] = field(default_factory=dict)
    total_message_count: int = 0
    total_character_count: int = 0
    total_analysis_count: int = 0
    total_token_usage: dict[str, int] = field(
        default_factory=lambda: {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
    )
    last_analyzed_message_timestamp: int = 0
    all_participant_ids: set[str] = field(default_factory=set)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    @staticmethod
    def is_duplicate_topic(topic: dict, existing: list[dict]) -> bool:
        topic_name = str(topic.get("topic", "")).strip().lower()
        if not topic_name:
            return False
        for item in existing:
            if str(item.get("topic", "")).strip().lower() == topic_name:
                return True
        return False

    @staticmethod
    def is_duplicate_quote(quote: dict, existing: list[dict]) -> bool:
        content = str(quote.get("content", "")).strip()
        if not content:
            return False
        for item in existing:
            if str(item.get("content", "")).strip() == content:
                return True
        return False

    def get_peak_hours(self, top_n: int = 3) -> list[int]:
        if not self.hourly_message_counts:
            return []
        sorted_hours = sorted(
            self.hourly_message_counts.items(),
            key=lambda item: item[1],
            reverse=True,
        )
        return [int(hour) for hour, _ in sorted_hours[:top_n]]

    def get_most_active_period(self) -> str:
        peak = self.get_peak_hours(1)
        if not peak:
            return "未知"
        hour = peak[0]
        next_hour = (hour + 1) % 24
        return f"{hour:02d}:00-{next_hour:02d}:00"

    def get_user_activity_ranking(self, top_n: int = 10) -> list[dict]:
        users = []
        for user_id, data in self.user_activities.items():
            users.append(
                {
                    "user_id": user_id,
                    "name": data.get("nickname", data.get("name", user_id)),
                    "nickname": data.get("nickname", data.get("name", user_id)),
                    "message_count": data.get("message_count", 0),
                    "char_count": data.get("char_count", 0),
                    "emoji_count": data.get("emoji_count", 0),
                    "reply_count": data.get("reply_count", 0),
                }
            )
        users.sort(key=lambda item: item["message_count"], reverse=True)
        return users[:top_n]

    def get_window_date_str(self) -> str:
        start = datetime.fromtimestamp(self.window_start).strftime("%m-%d %H:%M")
        end = datetime.fromtimestamp(self.window_end).strftime("%m-%d %H:%M")
        return f"{start} ~ {end}"


class IncrementalMergeService:
    """Merge incremental batches into a final report view."""

    def merge_batches(
        self,
        batches: list[IncrementalBatch],
        window_start: float,
        window_end: float,
    ) -> IncrementalState:
        state = IncrementalState(
            group_id=batches[0].group_id if batches else "",
            window_start=window_start,
            window_end=window_end,
            total_analysis_count=len(batches),
            created_at=window_start,
            updated_at=time.time(),
        )

        for batch in batches:
            state.total_message_count += batch.messages_count
            state.total_character_count += batch.characters_count

            for hour, count in batch.hourly_msg_counts.items():
                key = str(hour)
                state.hourly_message_counts[key] = (
                    state.hourly_message_counts.get(key, 0) + count
                )
            for hour, count in batch.hourly_char_counts.items():
                key = str(hour)
                state.hourly_character_counts[key] = (
                    state.hourly_character_counts.get(key, 0) + count
                )

            for user_id, stats in batch.user_stats.items():
                uid = str(user_id)
                if uid not in state.user_activities:
                    state.user_activities[uid] = {
                        "nickname": stats.get("nickname", stats.get("name", uid)),
                        "message_count": 0,
                        "char_count": 0,
                        "emoji_count": 0,
                        "reply_count": 0,
                        "hours": {},
                        "last_message_time": 0,
                    }
                current = state.user_activities[uid]
                current["message_count"] += int(stats.get("message_count", 0))
                current["char_count"] += int(stats.get("char_count", 0))
                current["emoji_count"] += int(stats.get("emoji_count", 0))
                current["reply_count"] += int(stats.get("reply_count", 0))
                hours = stats.get("hours", {})
                if isinstance(hours, dict):
                    for hour, hour_count in hours.items():
                        hour_int = int(hour)
                        current["hours"][hour_int] = (
                            current["hours"].get(hour_int, 0) + int(hour_count)
                        )
                current["last_message_time"] = max(
                    int(current.get("last_message_time", 0)),
                    int(stats.get("last_message_time", 0)),
                )
                nickname = str(stats.get("nickname", "")).strip()
                if nickname:
                    current["nickname"] = nickname

            for emoji_key, value in batch.emoji_stats.items():
                current = state.emoji_counts.get(emoji_key, {})
                if isinstance(value, dict):
                    if not isinstance(current, dict):
                        current = {}
                    for sub_key, sub_value in value.items():
                        current[str(sub_key)] = current.get(str(sub_key), 0) + int(sub_value)
                    state.emoji_counts[emoji_key] = current
                else:
                    if isinstance(current, dict):
                        continue
                    state.emoji_counts[emoji_key] = int(current or 0) + int(value)

            for topic in batch.topics:
                if not IncrementalState.is_duplicate_topic(topic, state.topics):
                    state.topics.append(topic)
            for quote in batch.golden_quotes:
                if not IncrementalState.is_duplicate_quote(quote, state.golden_quotes):
                    state.golden_quotes.append(quote)

            for token_key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                state.total_token_usage[token_key] = (
                    state.total_token_usage.get(token_key, 0)
                    + int(batch.token_usage.get(token_key, 0))
                )

            state.all_participant_ids.update(batch.participant_ids)
            state.last_analyzed_message_timestamp = max(
                state.last_analyzed_message_timestamp,
                batch.last_message_timestamp,
            )

        return state

    def build_final_statistics(self, state: IncrementalState) -> GroupStatistics:
        activity_visualization = ActivityVisualization(
            hourly_activity={
                hour: state.hourly_message_counts.get(str(hour), 0) for hour in range(24)
            },
            daily_activity={state.get_window_date_str(): state.total_message_count},
            user_activity_ranking=state.get_user_activity_ranking(10),
            peak_hours=[
                {"hour": hour, "count": state.hourly_message_counts.get(str(hour), 0)}
                for hour in state.get_peak_hours(3)
            ],
            activity_heatmap_data={},
        )
        emoji_statistics = self._build_emoji_statistics(state)
        token_usage = TokenUsage(
            prompt_tokens=state.total_token_usage.get("prompt_tokens", 0),
            completion_tokens=state.total_token_usage.get("completion_tokens", 0),
            total_tokens=state.total_token_usage.get("total_tokens", 0),
        )
        return GroupStatistics(
            message_count=state.total_message_count,
            total_characters=state.total_character_count,
            participant_count=len(state.all_participant_ids),
            most_active_period=state.get_most_active_period(),
            golden_quotes=[],
            emoji_count=emoji_statistics.total_emoji_count,
            emoji_statistics=emoji_statistics,
            activity_visualization=activity_visualization,
            token_usage=token_usage,
        )

    def build_topics_for_report(self, state: IncrementalState) -> list[SummaryTopic]:
        return [
            SummaryTopic(
                topic=str(item.get("topic", "未知话题")),
                contributors=list(item.get("contributors", [])),
                detail=str(item.get("detail", "")),
                contributor_ids=[str(value) for value in item.get("contributor_ids", [])],
            )
            for item in state.topics
        ]

    def build_quotes_for_report(self, state: IncrementalState) -> list[GoldenQuote]:
        return [
            GoldenQuote(
                content=str(item.get("content", "")),
                sender=str(item.get("sender", "")),
                reason=str(item.get("reason", "")),
                user_id=str(item.get("user_id", "")),
            )
            for item in state.golden_quotes
        ]

    def build_analysis_result(
        self,
        state: IncrementalState,
        user_titles: list[UserTitle] | None = None,
    ) -> dict[str, Any]:
        statistics = self.build_final_statistics(state)
        topics = self.build_topics_for_report(state)
        golden_quotes = self.build_quotes_for_report(state)
        statistics.golden_quotes = golden_quotes
        return {
            "statistics": statistics,
            "topics": topics,
            "user_titles": user_titles or [],
            "golden_quotes": golden_quotes,
            "user_activity": state.user_activities,
            "top_users": state.get_user_activity_ranking(10),
        }

    def _build_emoji_statistics(self, state: IncrementalState) -> EmojiStatistics:
        emoji_counts = state.emoji_counts
        face_details = emoji_counts.get("face_details", {})
        if not isinstance(face_details, dict):
            face_details = {}
        return EmojiStatistics(
            face_count=int(emoji_counts.get("face_count", 0)),
            mface_count=int(emoji_counts.get("mface_count", 0)),
            bface_count=int(emoji_counts.get("bface_count", 0)),
            sface_count=int(emoji_counts.get("sface_count", 0)),
            other_emoji_count=int(emoji_counts.get("other_emoji_count", 0)),
            face_details={str(key): int(value) for key, value in face_details.items()},
        )
