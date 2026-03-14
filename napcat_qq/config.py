"""Config loading and getters for the standalone runtime."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

DEFAULT_TOPIC_PROMPTS: dict[str, str] = {
    "topic_prompt": (
        "你是一名群聊归纳助手。请从下面的聊天记录中提炼不超过 {max_topics} 个核心话题。\n"
        "必须只输出 JSON 数组，不要加解释，不要加 Markdown 代码块。\n"
        "数组中每项格式为："
        '{"topic":"话题名","contributors":["用户A","用户B"],"detail":"50字内摘要"}。\n\n'
        "聊天记录：\n{messages_text}"
    )
}

DEFAULT_USER_TITLE_PROMPTS: dict[str, str] = {
    "user_title_prompt": (
        "你是一名群聊观察助手。请根据聊天记录和活跃用户信息，为不超过 {max_user_titles} 位用户生成有趣但不过分冒犯的称号。\n"
        "必须只输出 JSON 数组，不要加解释，不要加 Markdown 代码块。\n"
        "数组中每项格式为："
        '{"name":"昵称","user_id":"123","title":"称号","mbti":"INTJ","reason":"30字内理由"}。\n\n'
        "活跃用户：\n{top_users_text}\n\n聊天记录：\n{messages_text}"
    )
}

DEFAULT_GOLDEN_QUOTE_PROMPTS: dict[str, str] = {
    "golden_quote_prompt": (
        "你是一名群聊摘录助手。请从聊天记录中挑选不超过 {max_golden_quotes} 条值得记录的金句。\n"
        "必须只输出 JSON 数组，不要加解释，不要加 Markdown 代码块。\n"
        "数组中每项格式为："
        '{"content":"原句","sender":"发送者昵称","reason":"20字内理由","user_id":"123"}。\n\n'
        "聊天记录：\n{messages_text}"
    )
}


class ConfigManager:
    """Standalone config manager for the new config schema only."""

    def __init__(self, data: dict[str, Any], source_path: Path):
        self._data = data
        self.source_path = source_path

    @classmethod
    def load(cls, path: str | Path | None = None) -> "ConfigManager":
        """Load config from the provided path or a supported default location."""
        source = cls.resolve_path(path)
        with source.open("rb") as file:
            data = tomllib.load(file)
        return cls(data=data, source_path=source)

    @staticmethod
    def resolve_path(path: str | Path | None = None) -> Path:
        """Resolve the config file path."""
        candidates: list[Path] = []
        if path is not None:
            candidates.append(Path(path).expanduser())
        else:
            repo_root = Path(__file__).resolve().parent.parent
            candidates.extend(
                [
                    repo_root / "config.toml",
                    repo_root / "napcat_qq" / "config.toml",
                ]
            )

        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.exists():
                return resolved

        looked_up = ", ".join(str(candidate) for candidate in candidates)
        raise FileNotFoundError(f"Config file not found. Looked in: {looked_up}")

    def _lookup(self, *paths: str, default: Any = None) -> Any:
        for path in paths:
            value = self._get_path(path)
            if value is not None:
                return value
        return default

    def _get_path(self, path: str) -> Any:
        current: Any = self._data
        for part in path.split("."):
            if not isinstance(current, dict) or part not in current:
                return None
            current = current[part]
        return current

    def get_napcat_ws_url(self) -> str:
        return str(self._lookup("napcat.ws_url", default="ws://127.0.0.1:3001"))

    def get_napcat_token(self) -> str:
        return str(self._lookup("napcat.token", default=""))

    def get_command_prefix(self) -> str:
        return str(self._lookup("bot.command_prefix", default="/"))

    def get_require_admin_for_manual_analysis(self) -> bool:
        return bool(
            self._lookup("bot.require_admin_for_manual_analysis", default=True)
        )

    def get_admin_roles(self) -> list[str]:
        roles = self._lookup("bot.admin_roles", default=["owner", "admin"])
        if isinstance(roles, list):
            return [str(role) for role in roles]
        return ["owner", "admin"]

    def get_group_list_mode(self) -> str:
        return str(self._lookup("analysis.group_list_mode", default="none"))

    def get_group_list(self) -> list[str]:
        group_list = self._lookup("analysis.group_list", default=[])
        if isinstance(group_list, list):
            return [str(group_id) for group_id in group_list]
        return []

    def is_group_allowed(self, group_id_or_umo: str) -> bool:
        """Check whether a group is allowed by the whitelist/blacklist rules."""
        mode = self.get_group_list_mode().lower()
        if mode not in {"whitelist", "blacklist", "none"}:
            mode = "none"

        if mode == "none":
            return True

        target = str(group_id_or_umo)
        target_simple_id = target.split(":")[-1] if ":" in target else target
        target_parent_id = (
            target_simple_id.split("#", 1)[0]
            if "#" in target_simple_id
            else target_simple_id
        )
        group_list = self.get_group_list()

        def matches(item: str) -> bool:
            if ":" in item:
                if item == target:
                    return True
                if "#" in target_simple_id and ":" in target:
                    item_prefix, item_tail = item.rsplit(":", 1)
                    target_prefix, _ = target.rsplit(":", 1)
                    return item_prefix == target_prefix and item_tail == target_parent_id
                return False
            if item == target_simple_id:
                return True
            return "#" in target_simple_id and item == target_parent_id

        listed = any(matches(item) for item in group_list)
        if mode == "whitelist":
            return listed
        if mode == "blacklist":
            return not listed
        return True

    def get_max_messages(self) -> int:
        return int(self._lookup("analysis.max_messages", default=1000))

    def get_analysis_days(self) -> int:
        return int(self._lookup("analysis.days", default=1))

    def get_auto_analysis_time(self) -> list[str]:
        value = self._lookup("schedule.auto_analysis_time", default=["09:00"])
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(item) for item in value]
        return ["09:00"]

    def get_enable_auto_analysis(self) -> bool:
        return bool(self._lookup("schedule.enable_auto_analysis", default=False))

    def get_schedule_timezone(self) -> str:
        return str(self._lookup("schedule.timezone", default="Asia/Shanghai"))

    def get_output_format(self) -> str:
        return str(self._lookup("analysis.output_format", default="text"))

    def get_report_template(self) -> str:
        return str(self._lookup("analysis.report_template", default="simple"))

    def get_min_messages_threshold(self) -> int:
        return int(self._lookup("analysis.min_messages_threshold", default=50))

    def get_topic_analysis_enabled(self) -> bool:
        return bool(self._lookup("analysis.features.topic_analysis_enabled", default=True))

    def get_user_title_analysis_enabled(self) -> bool:
        return bool(
            self._lookup("analysis.features.user_title_analysis_enabled", default=True)
        )

    def get_golden_quote_analysis_enabled(self) -> bool:
        return bool(
            self._lookup("analysis.features.golden_quote_analysis_enabled", default=True)
        )

    def get_max_topics(self) -> int:
        return int(self._lookup("analysis.limits.max_topics", default=5))

    def get_max_user_titles(self) -> int:
        return int(self._lookup("analysis.limits.max_user_titles", default=8))

    def get_max_golden_quotes(self) -> int:
        return int(self._lookup("analysis.limits.max_golden_quotes", default=5))

    def get_llm_retries(self) -> int:
        return int(self._lookup("llm.max_retries", default=0))

    def get_llm_backoff(self) -> int:
        return int(self._lookup("llm.backoff_seconds", default=2))

    def get_topic_max_tokens(self) -> int:
        return int(self._lookup("llm.topic_max_output_tokens", default=12288))

    def get_golden_quote_max_tokens(self) -> int:
        return int(self._lookup("llm.golden_quote_max_output_tokens", default=4096))

    def get_user_title_max_tokens(self) -> int:
        return int(self._lookup("llm.user_title_max_output_tokens", default=4096))

    def get_debug_mode(self) -> bool:
        return bool(self._lookup("debug.debug_mode", default=False))

    def get_enable_base64_image(self) -> bool:
        return bool(self._lookup("report.enable_base64_image", default=False))

    def get_llm_api_key(self) -> str:
        return str(self._lookup("llm.api_key", default=""))

    def get_llm_base_url(self) -> str:
        return str(self._lookup("llm.base_url", default=""))

    def get_llm_api(self) -> str:
        return str(self._lookup("llm.api", default="responses"))

    def get_llm_model(self) -> str:
        return str(self._lookup("llm.model", default="gpt-4o"))

    def get_topic_model(self) -> str:
        return str(self._lookup("llm.topic_model", default=""))

    def get_user_title_model(self) -> str:
        return str(self._lookup("llm.user_title_model", default=""))

    def get_golden_quote_model(self) -> str:
        return str(self._lookup("llm.golden_quote_model", default=""))

    def get_llm_timeout_seconds(self) -> int:
        return int(self._lookup("llm.timeout_seconds", default=30))

    def get_pdf_output_dir(self) -> str:
        return str(self._lookup("report.pdf_output_dir", default="data/reports"))

    def get_pdf_filename_format(self) -> str:
        return str(
            self._lookup(
                "report.pdf_filename_format",
                default="群聊分析报告_{group_id}_{date}.pdf",
            )
        )

    def get_browser_path(self) -> str:
        return str(self._lookup("report.browser_path", default=""))

    def get_bot_self_ids(self) -> list[str]:
        ids = self._lookup("bot.bot_self_ids", default=[])
        if isinstance(ids, list):
            return [str(item) for item in ids]
        return []

    def get_enable_user_card(self) -> bool:
        return bool(self._lookup("report.enable_user_card", default=True))

    def get_enable_group_file_upload(self) -> bool:
        return bool(self._lookup("report.upload.enable_group_file_upload", default=False))

    def get_group_file_folder(self) -> str:
        return str(self._lookup("report.upload.group_file_folder", default="群聊日报"))

    def get_enable_group_album_upload(self) -> bool:
        return bool(self._lookup("report.upload.enable_group_album_upload", default=False))

    def get_group_album_name(self) -> str:
        return str(self._lookup("report.upload.group_album_name", default="群聊日报"))

    def get_group_album_strict_mode(self) -> bool:
        return bool(self._lookup("report.upload.group_album_strict_mode", default=False))

    def get_incremental_enabled(self) -> bool:
        return bool(self._lookup("incremental.enabled", default=False))

    def get_incremental_report_immediately(self) -> bool:
        return bool(self._lookup("incremental.report_immediately", default=False))

    def get_incremental_interval_minutes(self) -> int:
        return int(self._lookup("incremental.interval_minutes", default=120))

    def get_incremental_max_daily_analyses(self) -> int:
        return int(self._lookup("incremental.max_daily_analyses", default=8))

    def get_incremental_max_messages(self) -> int:
        return int(self._lookup("incremental.max_messages", default=500))

    def get_incremental_min_messages(self) -> int:
        return int(self._lookup("incremental.min_messages", default=20))

    def get_incremental_topics_per_batch(self) -> int:
        return int(self._lookup("incremental.topics_per_batch", default=3))

    def get_incremental_quotes_per_batch(self) -> int:
        return int(self._lookup("incremental.quotes_per_batch", default=3))

    def get_incremental_active_start_hour(self) -> int:
        return int(self._lookup("incremental.active_start_hour", default=8))

    def get_incremental_active_end_hour(self) -> int:
        return int(self._lookup("incremental.active_end_hour", default=23))

    def get_incremental_stagger_seconds(self) -> int:
        return int(self._lookup("incremental.stagger_seconds", default=10))

    def get_llm_max_concurrent(self) -> int:
        return int(self._lookup("performance.max_concurrent_llm", default=3))

    def get_max_concurrent_tasks(self) -> int:
        return int(self._lookup("performance.max_concurrent_tasks", default=3))

    def get_t2i_max_concurrent(self) -> int:
        return int(self._lookup("performance.max_concurrent_t2i", default=2))

    def get_sqlite_path(self) -> str:
        return str(self._lookup("storage.sqlite_path", default="data/runtime.db"))

    @property
    def playwright_available(self) -> bool:
        try:
            import playwright.async_api  # noqa: F401
        except ImportError:
            return False
        return True

    def get_topic_analysis_prompt(self, style: str = "topic_prompt") -> str:
        prompts = self._lookup("prompts.topic_analysis_prompts", default={})
        if isinstance(prompts, dict) and prompts.get(style):
            return str(prompts[style])
        return DEFAULT_TOPIC_PROMPTS.get(style, DEFAULT_TOPIC_PROMPTS["topic_prompt"])

    def get_user_title_analysis_prompt(self, style: str = "user_title_prompt") -> str:
        prompts = self._lookup("prompts.user_title_analysis_prompts", default={})
        if isinstance(prompts, dict) and prompts.get(style):
            return str(prompts[style])
        return DEFAULT_USER_TITLE_PROMPTS.get(
            style,
            DEFAULT_USER_TITLE_PROMPTS["user_title_prompt"],
        )

    def get_golden_quote_analysis_prompt(
        self, style: str = "golden_quote_prompt"
    ) -> str:
        prompts = self._lookup("prompts.golden_quote_analysis_prompts", default={})
        if isinstance(prompts, dict) and prompts.get(style):
            return str(prompts[style])
        return DEFAULT_GOLDEN_QUOTE_PROMPTS.get(
            style,
            DEFAULT_GOLDEN_QUOTE_PROMPTS["golden_quote_prompt"],
        )

    def save_config(self) -> None:
        """Standalone runtime does not support writing config back."""

    def reload_config(self) -> None:
        """Standalone runtime loads config at startup only."""
