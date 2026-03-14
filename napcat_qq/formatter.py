"""Text report rendering for the standalone runtime."""

from __future__ import annotations

from datetime import datetime


def _safe_join(items: list[str]) -> str:
    return "、".join(item for item in items if item)


def build_text_report(
    *,
    group_name: str,
    days: int,
    statistics,
    top_users: list[dict],
    topics: list,
    user_titles: list,
    golden_quotes: list,
    llm_enabled: bool,
) -> str:
    """Build a compact text report suitable for QQ group delivery."""
    average_message_length = (
        statistics.total_characters / statistics.message_count
        if statistics.message_count
        else 0.0
    )
    lines = [
        f"📊 群聊分析报告 - {group_name}",
        f"统计范围: 最近 {days} 天",
        f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "【统计概览】",
        f"消息总数: {statistics.message_count}",
        f"字符总数: {statistics.total_characters}",
        f"参与人数: {statistics.participant_count}",
        f"平均消息长度: {average_message_length:.1f}",
        f"最活跃时段: {statistics.most_active_period}",
        f"表情数量: {statistics.emoji_count}",
    ]

    if top_users:
        lines.extend(["", "【活跃成员 Top 5】"])
        for index, user in enumerate(top_users[:5], start=1):
            lines.append(
                (
                    f"{index}. {user.get('nickname') or user.get('user_id')} "
                    f"- {user.get('message_count', 0)} 条"
                )
            )

    if topics:
        lines.extend(["", "【讨论话题】"])
        for index, topic in enumerate(topics[:3], start=1):
            contributors = _safe_join(list(getattr(topic, "contributors", []))[:3])
            detail = str(getattr(topic, "detail", "")).strip()
            lines.append(f"{index}. {getattr(topic, 'topic', '未知话题')}")
            if contributors:
                lines.append(f"   参与者: {contributors}")
            if detail:
                lines.append(f"   摘要: {detail[:120]}")

    if user_titles:
        lines.extend(["", "【用户称号】"])
        for title in user_titles[:3]:
            lines.append(
                f"- {getattr(title, 'name', '未知用户')}: {getattr(title, 'title', '')}"
            )

    if golden_quotes:
        lines.extend(["", "【金句】"])
        for quote in golden_quotes[:3]:
            lines.append(
                f'- "{getattr(quote, "content", "")[:60]}" - {getattr(quote, "sender", "")}'
            )

    if not llm_enabled:
        lines.extend(
            [
                "",
                "【语义分析】",
                "当前未启用话题、称号和金句分析。",
            ]
        )

    return "\n".join(lines)
