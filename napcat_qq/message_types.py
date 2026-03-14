"""Message value objects for the standalone runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class MessageContentType(Enum):
    TEXT = "text"
    IMAGE = "image"
    FILE = "file"
    EMOJI = "emoji"
    REPLY = "reply"
    FORWARD = "forward"
    AT = "at"
    VOICE = "voice"
    VIDEO = "video"
    LOCATION = "location"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class MessageContent:
    type: MessageContentType
    text: str = ""
    url: str = ""
    emoji_id: str = ""
    emoji_name: str = ""
    at_user_id: str = ""
    raw_data: Any = None

    def is_emoji(self) -> bool:
        return self.type == MessageContentType.EMOJI


@dataclass(frozen=True)
class UnifiedMessage:
    message_id: str
    sender_id: str
    sender_name: str
    group_id: str
    text_content: str
    contents: tuple[MessageContent, ...] = field(default_factory=tuple)
    timestamp: int = 0
    platform: str = "unknown"
    reply_to_id: str | None = None
    sender_card: str | None = None

    def get_display_name(self) -> str:
        return self.sender_card or self.sender_name or self.sender_id

    def get_datetime(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp)

    def get_text_length(self) -> int:
        return len(self.text_content)
