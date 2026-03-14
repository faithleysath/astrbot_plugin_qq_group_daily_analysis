"""Message routing for the standalone NapCat runtime."""

from __future__ import annotations

from dataclasses import dataclass

from napcat.types.events import GroupMessageEvent

from ..analysis.service import DailyAnalysisService
from ..core.config import ConfigManager
from ..core.log import logger
from ..core.trace import TraceContext
from ..output.reporting import ReportDispatcher


@dataclass(slots=True)
class ParsedCommand:
    name: str
    days: int | None = None


class GroupCommandRouter:
    """Route group commands for the standalone runtime."""

    def __init__(
        self,
        config_manager: ConfigManager,
        service: DailyAnalysisService,
        dispatcher: ReportDispatcher,
    ):
        self.config_manager = config_manager
        self.service = service
        self.dispatcher = dispatcher

    async def handle_event(self, event: GroupMessageEvent) -> None:
        """Inspect one group message and handle supported commands."""
        command = self._parse_command(event.raw_message)
        if command is None:
            return

        group_id = str(event.group_id)
        if not self.config_manager.is_group_allowed(group_id):
            await event.reply("这个群目前不在分析白名单内。", at=False)
            return

        if self.config_manager.get_require_admin_for_manual_analysis():
            role = str(event.sender.role or "member")
            if role not in self.config_manager.get_admin_roles():
                await event.reply("只有群主或管理员可以触发 /群分析。", at=False)
                return

        with TraceContext(
            trace_id=TraceContext.generate(prefix="manual", group_name=str(event.group_id)),
            group_id=group_id,
            platform="onebot",
            operation="manual_analysis",
            metadata={"sender_id": str(event.sender.user_id)},
        ):
            logger.info("Handling manual analysis command for group %s", group_id)
            outcome = await self.service.run_manual_analysis(group_id, days=command.days)

        if outcome.success:
            await self.dispatcher.dispatch(
                outcome,
                reply_to_message_id=str(event.message_id),
            )
            return

        await event.reply(outcome.report_text, at=False)

    def _parse_command(self, raw_message: str) -> ParsedCommand | None:
        text = raw_message.strip()
        prefix = self.config_manager.get_command_prefix()
        candidates = (
            f"{prefix}群分析",
            f"{prefix}group_analysis",
        )
        matched = None
        for candidate in candidates:
            if text == candidate or text.startswith(f"{candidate} "):
                matched = candidate
                break
        if matched is None:
            return None

        rest = text[len(matched) :].strip()
        if not rest:
            return ParsedCommand(name="group_analysis")
        try:
            days = int(rest)
        except ValueError:
            return ParsedCommand(name="group_analysis")
        if days <= 0:
            return ParsedCommand(name="group_analysis")
        return ParsedCommand(name="group_analysis", days=days)
