"""Report rendering and dispatch for the standalone runtime."""

from __future__ import annotations

import asyncio
import html
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp
from jinja2 import Environment, FileSystemLoader, TemplateNotFound, select_autoescape
from markupsafe import Markup
from playwright.async_api import async_playwright

from ..analysis.service import DailyAnalysisOutcome
from ..core.config import ConfigManager
from ..core.log import logger
from ..core.trace import TraceContext
from ..integration.adapter import NapCatQQAdapter


class TemplateReportBuilder:
    """Render HTML reports from migrated Jinja templates."""

    def __init__(self, config_manager: ConfigManager):
        self.config_manager = config_manager
        self.templates_root = Path(__file__).resolve().parent / "templates"
        self._environment_cache: dict[str, Environment] = {}
        self._avatar_cache: dict[str, str | None] = {}

    async def build_html(
        self,
        outcome: DailyAnalysisOutcome,
        *,
        render_pdf: bool = False,
    ) -> str:
        analysis_result = outcome.analysis_result or {}
        statistics = analysis_result.get("statistics")
        if statistics is None:
            raise ValueError("analysis_result.statistics is required for HTML report rendering")

        environment = self._get_environment()
        user_lookup = self._build_user_lookup(analysis_result)
        topics = analysis_result.get("topics", [])
        user_titles = analysis_result.get("user_titles", [])
        golden_quotes = analysis_result.get("golden_quotes", []) or getattr(
            statistics, "golden_quotes", []
        )

        topics_html = environment.get_template("topic_item.html").render(
            topics=[
                {
                    "index": index,
                    "topic": topic,
                    "contributors": "、".join(
                        str(name).strip()
                        for name in list(getattr(topic, "contributors", []))
                        if str(name).strip()
                    ),
                    "detail": self._format_rich_text(
                        str(getattr(topic, "detail", "")),
                        user_lookup,
                    ),
                }
                for index, topic in enumerate(
                    topics[: self.config_manager.get_max_topics()],
                    start=1,
                )
            ]
        )

        titles_html = environment.get_template("user_title_item.html").render(
            titles=await self._build_title_cards(user_titles)
        )

        quotes_html = environment.get_template("quote_item.html").render(
            quotes=await self._build_quote_cards(golden_quotes, user_lookup)
        )

        chart_template = "activity_chart_pdf.html" if render_pdf else "activity_chart.html"
        try:
            chart = environment.get_template(chart_template)
        except TemplateNotFound:
            chart = environment.get_template("activity_chart.html")
        hourly_chart_html = chart.render(
            chart_data=self._build_chart_data(
                getattr(statistics.activity_visualization, "hourly_activity", {}),
            )
        )

        template_name = "pdf_template.html" if render_pdf else "image_template.html"
        template = environment.get_template(template_name)
        return template.render(
            current_date=datetime.now().strftime("%Y年%m月%d日"),
            current_datetime=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            group_name=outcome.group_name,
            message_count=getattr(statistics, "message_count", 0),
            participant_count=getattr(statistics, "participant_count", 0),
            total_characters=getattr(statistics, "total_characters", 0),
            emoji_count=getattr(statistics, "emoji_count", 0),
            most_active_period=getattr(statistics, "most_active_period", "未知"),
            topics_html=Markup(topics_html),
            titles_html=Markup(titles_html),
            quotes_html=Markup(quotes_html),
            hourly_chart_html=Markup(hourly_chart_html),
            total_tokens=getattr(statistics.token_usage, "total_tokens", 0),
            prompt_tokens=getattr(statistics.token_usage, "prompt_tokens", 0),
            completion_tokens=getattr(statistics.token_usage, "completion_tokens", 0),
        )

    def _get_environment(self) -> Environment:
        requested = self.config_manager.get_report_template().strip() or "simple"
        if requested not in self._environment_cache:
            template_dir = self.templates_root / requested
            if not template_dir.exists():
                logger.warning("Template %s not found, falling back to simple", requested)
                template_dir = self.templates_root / "simple"

            self._environment_cache[requested] = Environment(
                loader=FileSystemLoader(str(template_dir)),
                autoescape=select_autoescape(["html", "xml"]),
                trim_blocks=True,
                lstrip_blocks=True,
            )
        return self._environment_cache[requested]

    def _build_user_lookup(self, analysis_result: dict[str, Any]) -> dict[str, str]:
        lookup: dict[str, str] = {}

        user_activity = analysis_result.get("user_activity", {})
        if isinstance(user_activity, dict):
            for user_id, stats in user_activity.items():
                if not isinstance(stats, dict):
                    continue
                nickname = str(stats.get("nickname") or stats.get("name") or "").strip()
                if nickname:
                    lookup[str(user_id)] = nickname

        for user in analysis_result.get("top_users", []):
            if not isinstance(user, dict):
                continue
            user_id = str(user.get("user_id", "")).strip()
            nickname = str(user.get("nickname") or user.get("name") or "").strip()
            if user_id and nickname:
                lookup[user_id] = nickname

        for title in analysis_result.get("user_titles", []):
            user_id = str(getattr(title, "user_id", "")).strip()
            name = str(getattr(title, "name", "")).strip()
            if user_id and name:
                lookup[user_id] = name

        return lookup

    async def _build_title_cards(self, user_titles: list[Any]) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        for title in user_titles[: self.config_manager.get_max_user_titles()]:
            cards.append(
                {
                    "name": str(getattr(title, "name", "未知用户")),
                    "title": str(getattr(title, "title", "")),
                    "mbti": str(getattr(title, "mbti", "")),
                    "reason": self._format_rich_text(str(getattr(title, "reason", "")), {}),
                    "avatar_data": await self._get_user_avatar_source(
                        str(getattr(title, "user_id", "")),
                    ),
                }
            )
        return cards

    async def _build_quote_cards(
        self,
        golden_quotes: list[Any],
        user_lookup: dict[str, str],
    ) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        for quote in golden_quotes[: self.config_manager.get_max_golden_quotes()]:
            user_id = str(getattr(quote, "user_id", "")).strip()
            cards.append(
                {
                    "content": str(getattr(quote, "content", "")),
                    "sender": str(getattr(quote, "sender", user_lookup.get(user_id, ""))),
                    "reason": self._format_rich_text(
                        str(getattr(quote, "reason", "")),
                        user_lookup,
                    ),
                    "avatar_url": await self._get_user_avatar_source(user_id),
                }
            )
        return cards

    def _build_chart_data(
        self,
        hourly_activity: dict[int, int] | dict[str, int],
    ) -> list[dict[str, int]]:
        normalized: dict[int, int] = {}
        for hour, count in hourly_activity.items():
            try:
                hour_value = int(hour)
                count_value = int(count)
            except (TypeError, ValueError):
                continue
            if 0 <= hour_value <= 23 and count_value >= 0:
                normalized[hour_value] = count_value
        max_count = max(normalized.values()) if normalized else 0
        chart_data: list[dict[str, int]] = []
        for hour in range(24):
            count = normalized.get(hour, 0)
            percentage = int((count / max_count) * 100) if max_count > 0 else 0
            chart_data.append(
                {
                    "hour": hour,
                    "count": count,
                    "percentage": percentage,
                }
            )
        return chart_data

    def _format_rich_text(self, text: str, user_lookup: dict[str, str]) -> Markup:
        def replace_match(match: re.Match[str]) -> str:
            user_id = match.group(1)
            display = user_lookup.get(user_id, user_id)
            return f"@{display}"

        replaced = re.sub(r"\[(\d+)\]", replace_match, text)
        escaped = html.escape(replaced).replace("\n", "<br>")
        return Markup(escaped)

    async def _get_user_avatar_source(self, user_id: str) -> str | None:
        if not self.config_manager.get_enable_user_card():
            return None

        user_id = user_id.strip()
        if not user_id:
            return None

        cached = self._avatar_cache.get(user_id)
        if cached is not None:
            return cached

        if not user_id.isdigit():
            self._avatar_cache[user_id] = None
            return None

        avatar_url = f"https://q4.qlogo.cn/headimg_dl?dst_uin={user_id}&spec=40"
        if not self.config_manager.get_enable_base64_image():
            self._avatar_cache[user_id] = avatar_url
            return avatar_url

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    avatar_url,
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as response:
                    if response.status != 200:
                        self._avatar_cache[user_id] = avatar_url
                        return avatar_url
                    data = await response.read()
        except Exception:
            logger.debug("Failed to download avatar for %s", user_id, exc_info=True)
            self._avatar_cache[user_id] = avatar_url
            return avatar_url

        if data.startswith(b"\x89PNG"):
            mime = "image/png"
        elif data.startswith(b"GIF8"):
            mime = "image/gif"
        elif data.startswith(b"RIFF") and b"WEBP" in data[:16]:
            mime = "image/webp"
        else:
            mime = "image/jpeg"

        import base64

        avatar_data = f"data:{mime};base64,{base64.b64encode(data).decode('utf-8')}"
        self._avatar_cache[user_id] = avatar_data
        return avatar_data


class PlaywrightReportRenderer:
    """Local renderer for image and PDF outputs."""

    def __init__(self, config_manager: ConfigManager):
        self.config_manager = config_manager

    async def render_image(self, html_content: str) -> str:
        temp_dir = Path(tempfile.mkdtemp(prefix="napcat_qq_image_"))
        output_path = temp_dir / "report.png"
        await self._render(html_content, output_path=output_path, render_pdf=False)
        return str(output_path)

    async def render_pdf(self, html_content: str, group_id: str) -> str:
        output_dir = Path(self.config_manager.get_pdf_output_dir())
        output_dir.mkdir(parents=True, exist_ok=True)
        filename = self.config_manager.get_pdf_filename_format().format(
            group_id=group_id,
            date=datetime.now().strftime("%Y-%m-%d"),
        )
        output_path = output_dir / filename
        await self._render(html_content, output_path=output_path, render_pdf=True)
        return str(output_path)

    async def _render(
        self,
        html_content: str,
        *,
        output_path: Path,
        render_pdf: bool,
    ) -> None:
        browser_path = self._resolve_browser_path()
        async with async_playwright() as playwright:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": [
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--font-render-hinting=none",
                ],
            }
            if browser_path:
                launch_kwargs["executable_path"] = browser_path

            browser = await playwright.chromium.launch(**launch_kwargs)
            try:
                page = await browser.new_page(viewport={"width": 1200, "height": 1600})
                await page.set_content(html_content, wait_until="networkidle")
                if render_pdf:
                    await page.pdf(
                        path=str(output_path),
                        format="A4",
                        print_background=True,
                    )
                else:
                    await page.screenshot(path=str(output_path), full_page=True)
            finally:
                await browser.close()

    def _resolve_browser_path(self) -> str | None:
        configured = self.config_manager.get_browser_path().strip()
        if configured:
            if Path(configured).exists():
                return configured
            logger.warning("Configured browser path does not exist: %s", configured)

        if sys.platform.startswith("darwin"):
            candidates = [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
            ]
        elif sys.platform.startswith("linux"):
            candidates = [
                "/usr/bin/google-chrome",
                "/usr/bin/google-chrome-stable",
                "/usr/bin/chromium",
                "/usr/bin/chromium-browser",
                "/snap/bin/chromium",
            ]
        elif sys.platform.startswith("win"):
            candidates = [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            ]
        else:
            candidates = []

        for candidate in candidates:
            if Path(candidate).exists():
                logger.info("Using detected browser executable: %s", candidate)
                return candidate
        return None


class ReportDispatcher:
    """Dispatch reports in text, image, or PDF form with fallback."""

    def __init__(
        self,
        config_manager: ConfigManager,
        adapter: NapCatQQAdapter,
        renderer: PlaywrightReportRenderer,
    ):
        self.config_manager = config_manager
        self.adapter = adapter
        self.renderer = renderer
        self.report_builder = TemplateReportBuilder(config_manager)

    async def dispatch(
        self,
        outcome: DailyAnalysisOutcome,
        *,
        reply_to_message_id: str | None = None,
    ) -> None:
        output_format = self.config_manager.get_output_format().lower()
        if output_format == "image":
            sent = await self._dispatch_image(
                outcome,
                reply_to_message_id=reply_to_message_id,
            )
            if sent:
                return
        elif output_format == "pdf":
            sent = await self._dispatch_pdf(outcome)
            if sent:
                return

        await self.adapter.send_text(
            outcome.group_id,
            outcome.report_text,
            reply_to=reply_to_message_id,
        )

    async def _dispatch_image(
        self,
        outcome: DailyAnalysisOutcome,
        *,
        reply_to_message_id: str | None = None,
    ) -> bool:
        if outcome.analysis_result is None:
            return False

        image_path: str | None = None
        try:
            html_content = await self.report_builder.build_html(outcome, render_pdf=False)
            image_path = await self.renderer.render_image(html_content)
            await self.adapter.send_image(
                outcome.group_id,
                image_path,
                caption=TraceContext.make_report_caption(),
                reply_to=reply_to_message_id,
            )
            await self._post_send_image_uploads(outcome.group_id, image_path)
            return True
        except Exception:
            logger.exception("Image report dispatch failed for group %s", outcome.group_id)
            return False
        finally:
            if image_path is not None:
                await asyncio.to_thread(_cleanup_temp_render_file, image_path)

    async def _dispatch_pdf(self, outcome: DailyAnalysisOutcome) -> bool:
        if outcome.analysis_result is None:
            return False

        try:
            html_content = await self.report_builder.build_html(outcome, render_pdf=True)
            pdf_path = await self.renderer.render_pdf(
                html_content,
                group_id=outcome.group_id,
            )
            folder_id = None
            if self.config_manager.get_enable_group_file_upload():
                folder_name = self.config_manager.get_group_file_folder().strip()
                if folder_name:
                    folder_id = await self.adapter.find_or_create_folder(
                        outcome.group_id,
                        folder_name,
                    )
            sent = await self.adapter.send_file(
                outcome.group_id,
                pdf_path,
                folder_id=folder_id,
            )
            return bool(sent)
        except Exception:
            logger.exception("PDF report dispatch failed for group %s", outcome.group_id)
            return False

    async def _post_send_image_uploads(self, group_id: str, image_path: str) -> None:
        if self.config_manager.get_enable_group_file_upload():
            await self._upload_group_file_copy(group_id, image_path)
        if self.config_manager.get_enable_group_album_upload():
            await self._upload_group_album_copy(group_id, image_path)

    async def _upload_group_file_copy(self, group_id: str, file_path: str) -> None:
        try:
            folder_id = None
            folder_name = self.config_manager.get_group_file_folder().strip()
            if folder_name:
                folder_id = await self.adapter.find_or_create_folder(group_id, folder_name)
            await self.adapter.upload_group_file_to_folder(
                group_id=group_id,
                file_path=file_path,
                folder_id=folder_id,
            )
        except Exception:
            logger.warning("Group file upload failed for %s", group_id, exc_info=True)

    async def _upload_group_album_copy(self, group_id: str, file_path: str) -> None:
        try:
            album_name = self.config_manager.get_group_album_name().strip()
            strict_mode = self.config_manager.get_group_album_strict_mode()
            album_id = None
            if album_name:
                album_id = await self.adapter.find_album_id(group_id, album_name)
                if not album_id and strict_mode:
                    logger.info(
                        "Strict album mode enabled and album %s missing in group %s; skipping upload",
                        album_name,
                        group_id,
                    )
                    return
            elif strict_mode:
                logger.info(
                    "Strict album mode enabled but no album name configured for group %s; skipping upload",
                    group_id,
                )
                return

            await self.adapter.upload_group_album(
                group_id,
                file_path,
                album_id=album_id,
                album_name=album_name or None,
            )
        except Exception:
            logger.warning("Group album upload failed for %s", group_id, exc_info=True)


async def build_report_html(
    outcome: DailyAnalysisOutcome,
    config_manager: ConfigManager,
    *,
    render_pdf: bool = False,
) -> str:
    """Build report HTML without dispatching it."""
    builder = TemplateReportBuilder(config_manager)
    return await builder.build_html(outcome, render_pdf=render_pdf)


def _cleanup_temp_render_file(file_path: str) -> None:
    path = Path(file_path)
    try:
        if path.exists():
            path.unlink()
        parent = path.parent
        if parent.name.startswith("napcat_qq_image_") and parent.exists():
            parent.rmdir()
    except OSError:
        logger.debug("Failed to clean temporary render artifact %s", file_path, exc_info=True)
