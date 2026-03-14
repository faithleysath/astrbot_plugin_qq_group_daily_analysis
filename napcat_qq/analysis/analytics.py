"""Standalone analytics building blocks reused by the NapCat runtime."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime

from ..core.message_types import MessageContent, MessageContentType, UnifiedMessage


@dataclass
class SummaryTopic:
    topic: str
    contributors: list[str]
    detail: str
    contributor_ids: list[str] = field(default_factory=list)


@dataclass
class UserTitle:
    name: str
    user_id: str
    title: str
    mbti: str
    reason: str


@dataclass
class GoldenQuote:
    content: str
    sender: str
    reason: str
    user_id: str = ""


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class EmojiStatistics:
    face_count: int = 0
    mface_count: int = 0
    bface_count: int = 0
    sface_count: int = 0
    other_emoji_count: int = 0
    face_details: dict[str, int] = field(default_factory=dict)

    @property
    def total_emoji_count(self) -> int:
        return (
            self.face_count
            + self.mface_count
            + self.bface_count
            + self.sface_count
            + self.other_emoji_count
        )


@dataclass
class ActivityVisualization:
    hourly_activity: dict[int, int] = field(default_factory=dict)
    daily_activity: dict[str, int] = field(default_factory=dict)
    user_activity_ranking: list[dict] = field(default_factory=list)
    peak_hours: list[dict] = field(default_factory=list)
    activity_heatmap_data: dict = field(default_factory=dict)


@dataclass
class GroupStatistics:
    message_count: int
    total_characters: int
    participant_count: int
    most_active_period: str
    golden_quotes: list[GoldenQuote]
    emoji_count: int
    emoji_statistics: EmojiStatistics = field(default_factory=EmojiStatistics)
    activity_visualization: ActivityVisualization = field(
        default_factory=ActivityVisualization
    )
    token_usage: TokenUsage = field(default_factory=TokenUsage)


class ActivityVisualizer:
    """Generate basic activity visualization metadata."""

    def generate_activity_visualization(
        self,
        messages: list[dict],
    ) -> ActivityVisualization:
        hourly_activity = defaultdict(int)
        emoji_activity = defaultdict(int)

        for message in messages:
            hour = datetime.fromtimestamp(message.get("time", 0)).hour
            hourly_activity[hour] += 1
            for content in message.get("message", []):
                if content.get("type") in {"face", "mface", "bface", "sface"}:
                    emoji_activity[hour] += 1
                elif content.get("type") == "image":
                    summary = content.get("data", {}).get("summary", "")
                    if "动画表情" in summary or "表情" in summary:
                        emoji_activity[hour] += 1

        peak_hours = sorted(hourly_activity.items(), key=lambda item: item[1], reverse=True)[:3]
        return ActivityVisualization(
            hourly_activity=dict(hourly_activity),
            peak_hours=[{"hour": hour, "count": count} for hour, count in peak_hours],
            activity_heatmap_data=self._generate_heatmap(
                hourly_activity,
                emoji_activity,
            ),
        )

    def _generate_heatmap(
        self,
        hourly_activity: dict[int, int],
        emoji_activity: dict[int, int],
    ) -> dict:
        max_hourly = max(hourly_activity.values()) if hourly_activity else 1
        max_emoji = max(emoji_activity.values()) if emoji_activity else 1
        return {
            "hourly_max": max_hourly,
            "emoji_max": max_emoji,
            "hourly_normalized": {
                hour: (count / max_hourly) * 100
                for hour, count in hourly_activity.items()
            },
            "emoji_normalized": {
                hour: (emoji_activity.get(hour, 0) / max_emoji) * 100
                for hour in range(24)
            },
        }


class StatisticsService:
    """Calculate basic group statistics from unified messages."""

    def __init__(self) -> None:
        self.activity_visualizer = ActivityVisualizer()

    def calculate_group_statistics(
        self,
        messages: list[UnifiedMessage],
    ) -> GroupStatistics:
        total_characters = 0
        participants: set[str] = set()
        hour_counts = defaultdict(int)
        emoji_statistics = EmojiStatistics()

        for message in messages:
            participants.add(message.sender_id)
            hour_counts[datetime.fromtimestamp(message.timestamp).hour] += 1

            for content in message.contents:
                if content.type == MessageContentType.TEXT:
                    total_characters += len(content.text or "")
                elif content.type == MessageContentType.EMOJI:
                    emoji_statistics.face_count += 1
                    emoji_id = content.emoji_id or "unknown"
                    key = f"emoji_{emoji_id}"
                    emoji_statistics.face_details[key] = (
                        emoji_statistics.face_details.get(key, 0) + 1
                    )
                elif content.type == MessageContentType.IMAGE:
                    if content.raw_data and (
                        "动画表情" in str(content.raw_data)
                        or "表情" in str(content.raw_data)
                    ):
                        emoji_statistics.mface_count += 1

        most_active_hour = max(hour_counts.items(), key=lambda item: item[1])[0] if hour_counts else 0
        most_active_period = f"{most_active_hour:02d}:00-{(most_active_hour + 1) % 24:02d}:00"
        activity_visualization = self.activity_visualizer.generate_activity_visualization(
            self._convert_to_legacy_dict(messages)
        )

        return GroupStatistics(
            message_count=len(messages),
            total_characters=total_characters,
            participant_count=len(participants),
            most_active_period=most_active_period,
            golden_quotes=[],
            emoji_count=emoji_statistics.total_emoji_count,
            emoji_statistics=emoji_statistics,
            activity_visualization=activity_visualization,
            token_usage=TokenUsage(),
        )

    def _convert_to_legacy_dict(self, messages: list[UnifiedMessage]) -> list[dict]:
        return [
            {
                "time": message.timestamp,
                "sender": {
                    "user_id": message.sender_id,
                    "nickname": message.sender_name,
                    "card": message.sender_card or "",
                },
                "message": [
                    {"type": "text", "data": {"text": message.text_content or ""}}
                ],
            }
            for message in messages
        ]


class AnalysisDomainService:
    """Analyze per-user activity patterns."""

    DISCORD_CUSTOM_EMOJI_PATTERN = r"<a?:.+?:\d+>"
    UNICODE_EMOJI_PATTERN = (
        r"[\U0001F000-\U0001F9FF]|[\U00002600-\U000026FF]|[\U00002700-\U000027BF]"
    )

    def analyze_user_activity(
        self,
        messages: list[UnifiedMessage],
        bot_self_ids: list[str] | None = None,
    ) -> dict[str, dict]:
        user_stats = defaultdict(
            lambda: {
                "message_count": 0,
                "char_count": 0,
                "emoji_count": 0,
                "nickname": "",
                "hours": defaultdict(int),
                "reply_count": 0,
            }
        )
        bot_ids = set(bot_self_ids or [])

        for message in messages:
            user_id = message.sender_id
            if user_id in bot_ids:
                continue

            user_stats[user_id]["message_count"] += 1
            user_stats[user_id]["nickname"] = message.sender_card or message.sender_name
            user_stats[user_id]["hours"][datetime.fromtimestamp(message.timestamp).hour] += 1

            for content in message.contents:
                if content.type == MessageContentType.TEXT:
                    text = content.text or ""
                    user_stats[user_id]["char_count"] += len(text)
                    user_stats[user_id]["emoji_count"] += len(
                        re.findall(self.DISCORD_CUSTOM_EMOJI_PATTERN, text)
                    )
                    user_stats[user_id]["emoji_count"] += len(
                        re.findall(self.UNICODE_EMOJI_PATTERN, text)
                    )
                elif content.type == MessageContentType.EMOJI:
                    user_stats[user_id]["emoji_count"] += 1
                elif content.type == MessageContentType.REPLY:
                    user_stats[user_id]["reply_count"] += 1

        return dict(user_stats)

    def get_top_users(
        self,
        user_activity: dict[str, dict],
        limit: int = 10,
    ) -> list[dict]:
        users = [
            {
                "user_id": user_id,
                "nickname": stats["nickname"],
                "message_count": stats["message_count"],
                "char_count": stats["char_count"],
                "emoji_count": stats["emoji_count"],
                "reply_count": stats["reply_count"],
            }
            for user_id, stats in user_activity.items()
        ]
        users.sort(key=lambda item: item["message_count"], reverse=True)
        return users[:limit]


class MessageCleanerService:
    """Remove bot messages, commands, and noisy text."""

    DISCORD_CUSTOM_EMOJI_PATTERN = re.compile(r"<a?:.+?:\d+>")
    COMMAND_PATTERN = re.compile(r"^\s*(?:<@\d+>\s+)?/")

    def clean_messages(
        self,
        messages: list[UnifiedMessage],
        bot_self_ids: list[str] | None = None,
        filter_commands: bool = True,
    ) -> list[UnifiedMessage]:
        bot_ids = set(bot_self_ids or [])
        cleaned_messages: list[UnifiedMessage] = []

        for message in messages:
            if message.sender_id in bot_ids:
                continue

            first_text = message.text_content
            if filter_commands and first_text and self.COMMAND_PATTERN.match(first_text):
                continue

            cleaned_contents: list[MessageContent] = []
            has_meaningful_content = False

            for content in message.contents:
                if content.type == MessageContentType.TEXT:
                    text = self.DISCORD_CUSTOM_EMOJI_PATTERN.sub("", content.text or "")
                    text = re.sub(r"<@\d+>", "", text).strip()
                    if text:
                        cleaned_contents.append(
                            MessageContent(type=MessageContentType.TEXT, text=text)
                        )
                        has_meaningful_content = True
                else:
                    cleaned_contents.append(content)
                    if content.type != MessageContentType.REPLY:
                        has_meaningful_content = True

            if has_meaningful_content:
                new_text_content = "".join(
                    content.text
                    for content in cleaned_contents
                    if content.type == MessageContentType.TEXT
                ).strip()
                cleaned_messages.append(
                    replace(
                        message,
                        contents=tuple(cleaned_contents),
                        text_content=new_text_content,
                    )
                )

        return cleaned_messages
