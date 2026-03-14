"""Trace context utilities for the standalone runtime."""

from __future__ import annotations

import logging
import re
import uuid
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

_MAX_GROUP_NAME_LEN = 10
REPORT_CAPTION_PATTERN = re.compile(r"\| (\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_current_trace: ContextVar["TraceContext | None"] = ContextVar(
    "napcat_qq_current_trace",
    default=None,
)


@dataclass
class TraceContext:
    """Async trace context for logging and request correlation."""

    trace_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    group_id: str = ""
    platform: str = ""
    operation: str = ""
    start_time: datetime = field(default_factory=datetime.now)
    metadata: dict[str, Any] = field(default_factory=dict)
    _token: Token | None = field(default=None, init=False, repr=False)

    def __enter__(self) -> "TraceContext":
        self._token = _current_trace.set(self)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._token is not None:
            _current_trace.reset(self._token)
            self._token = None

    @classmethod
    def current(cls) -> "TraceContext | None":
        return _current_trace.get()

    @classmethod
    def generate(cls, prefix: str = "", group_name: str = "") -> str:
        timestamp = datetime.now().strftime("%H%M")
        parts: list[str] = []
        if prefix:
            parts.append(prefix)
        if group_name:
            safe_name = re.sub(r'[\s\n\r\t/\\:*?"<>|\[\]{}]', "", group_name)
            safe_name = safe_name[:_MAX_GROUP_NAME_LEN]
            if safe_name:
                parts.append(safe_name)
        parts.append(timestamp)
        return "_".join(parts)

    @staticmethod
    def make_report_caption() -> str:
        timestamp = datetime.now().strftime("%m-%d %H:%M:%S")
        return f"📊 每日群聊分析报告已生成 | {timestamp}"


class TraceLogFilter(logging.Filter):
    """Inject the current trace ID into log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        trace = TraceContext.current()
        record.trace_id = trace.trace_id if trace else str(uuid.uuid4())[:8]
        return True

