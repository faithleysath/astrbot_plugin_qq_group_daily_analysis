"""Application bootstrap for the standalone NapCat runtime."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from napcat import NapCatClient
from napcat.types.events import GroupMessageEvent

from ..analysis.openai_client import OpenAIAnalysisClient
from ..analysis.providers import NoopAnalysisProvider, OpenAIAnalysisProvider
from ..analysis.service import DailyAnalysisService
from ..core.config import ConfigManager
from ..core.log import configure_logging, logger
from ..integration.adapter import NapCatQQAdapter
from ..integration.router import GroupCommandRouter
from ..output.reporting import PlaywrightReportRenderer, ReportDispatcher
from ..storage.sqlite import SqliteStore
from .scheduler import AnalysisScheduler


@dataclass(slots=True)
class AppComponents:
    config_manager: ConfigManager
    history_store: SqliteStore
    client: NapCatClient
    adapter: NapCatQQAdapter
    service: DailyAnalysisService
    router: GroupCommandRouter
    analysis_provider: NoopAnalysisProvider | OpenAIAnalysisProvider
    scheduler: AnalysisScheduler
    dispatcher: ReportDispatcher
    renderer: PlaywrightReportRenderer


async def build_app(config_path: str | Path | None = None) -> AppComponents:
    """Build the standalone application components."""
    config_manager = ConfigManager.load(config_path)
    configure_logging(config_manager.get_debug_mode())

    history_store = SqliteStore(config_manager.get_sqlite_path())
    await history_store.initialize()

    client = NapCatClient(
        ws_url=config_manager.get_napcat_ws_url(),
        token=config_manager.get_napcat_token() or None,
    )
    adapter = NapCatQQAdapter(client, bot_self_ids=config_manager.get_bot_self_ids())
    if _should_enable_openai(config_manager):
        provider = OpenAIAnalysisProvider(
            config_manager=config_manager,
            client=OpenAIAnalysisClient(config_manager),
        )
        logger.info("OpenAI analysis provider enabled")
    else:
        provider = NoopAnalysisProvider()
        logger.info("OpenAI analysis provider disabled; using noop provider")
    service = DailyAnalysisService(
        config_manager=config_manager,
        adapter=adapter,
        history_store=history_store,
        analysis_provider=provider,
    )
    renderer = PlaywrightReportRenderer(config_manager=config_manager)
    dispatcher = ReportDispatcher(
        config_manager=config_manager,
        adapter=adapter,
        renderer=renderer,
    )
    router = GroupCommandRouter(
        config_manager=config_manager,
        service=service,
        dispatcher=dispatcher,
    )
    scheduler = AnalysisScheduler(
        config_manager=config_manager,
        adapter=adapter,
        service=service,
        dispatcher=dispatcher,
    )

    return AppComponents(
        config_manager=config_manager,
        history_store=history_store,
        client=client,
        adapter=adapter,
        service=service,
        router=router,
        analysis_provider=provider,
        scheduler=scheduler,
        dispatcher=dispatcher,
        renderer=renderer,
    )


def _should_enable_openai(config_manager: ConfigManager) -> bool:
    return bool(config_manager.get_llm_api_key().strip()) and any(
        (
            config_manager.get_topic_analysis_enabled(),
            config_manager.get_user_title_analysis_enabled(),
            config_manager.get_golden_quote_analysis_enabled(),
        )
    )


async def check_config(config_path: str | Path | None = None) -> AppComponents:
    """Load the app without connecting to NapCat."""
    components = await build_app(config_path=config_path)
    logger.info("Config loaded from %s", components.config_manager.source_path)
    logger.info("SQLite store ready at %s", components.history_store.path)
    return components


async def run_app(config_path: str | Path | None = None) -> None:
    """Run the standalone NapCat event loop."""
    components = await build_app(config_path=config_path)
    logger.info("Starting standalone QQ/NapCat runtime")
    logger.info("Config path: %s", components.config_manager.source_path)
    logger.info("Waiting for NapCat events from %s", components.config_manager.get_napcat_ws_url())

    try:
        async with components.client:
            logger.info("Connected to NapCat as self_id=%s", components.client.self_id)
            await components.scheduler.start()
            async for event in components.client.events():
                if isinstance(event, GroupMessageEvent):
                    await components.router.handle_event(event)
    finally:
        await components.scheduler.stop()
        close = getattr(components.analysis_provider, "close", None)
        if callable(close):
            await close()
