"""APScheduler integration for automatic group analysis."""

from __future__ import annotations

import asyncio
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from ..analysis.service import DailyAnalysisService
from ..core.config import ConfigManager
from ..core.log import logger
from ..core.trace import TraceContext
from ..integration.adapter import NapCatQQAdapter
from ..output.reporting import ReportDispatcher


class AnalysisScheduler:
    """Schedule automatic daily analysis jobs."""

    def __init__(
        self,
        config_manager: ConfigManager,
        adapter: NapCatQQAdapter,
        service: DailyAnalysisService,
        dispatcher: ReportDispatcher,
    ):
        self.config_manager = config_manager
        self.adapter = adapter
        self.service = service
        self.dispatcher = dispatcher
        self.scheduler = AsyncIOScheduler(
            timezone=ZoneInfo(config_manager.get_schedule_timezone())
        )
        self._job_ids: list[str] = []
        self._task_semaphore = asyncio.Semaphore(
            config_manager.get_max_concurrent_tasks()
        )

    async def start(self) -> None:
        """Register jobs and start the scheduler if enabled."""
        if not self.config_manager.get_enable_auto_analysis():
            logger.info("Automatic analysis disabled; scheduler not started")
            return

        if self.config_manager.get_incremental_enabled():
            self._register_incremental_jobs()
        else:
            self._register_daily_jobs()

        self.scheduler.start()
        logger.info("APScheduler started with %s jobs", len(self._job_ids))

    async def stop(self) -> None:
        """Stop the scheduler if it was started."""
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
            logger.info("APScheduler stopped")

    async def _run_daily_analysis_job(self) -> None:
        group_ids = await self._resolve_group_ids()
        if not group_ids:
            logger.info("No groups resolved for automatic analysis")
            return

        logger.info("Starting automatic analysis for %s groups", len(group_ids))
        tasks = [
            asyncio.create_task(self._run_group_analysis(group_id))
            for group_id in group_ids
        ]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _resolve_group_ids(self) -> list[str]:
        mode = self.config_manager.get_group_list_mode().lower()
        configured = self.config_manager.get_group_list()
        if mode == "whitelist" and configured:
            return configured

        discovered = await self.adapter.get_group_ids()
        return [group_id for group_id in discovered if self.config_manager.is_group_allowed(group_id)]

    async def _run_group_analysis(self, group_id: str) -> None:
        async with self._task_semaphore:
            with TraceContext(
                trace_id=TraceContext.generate(prefix="auto", group_name=group_id),
                group_id=group_id,
                platform="onebot",
                operation="auto_analysis",
            ):
                outcome = await self.service.run_analysis(group_id=group_id, manual=False)
                if not outcome.success:
                    logger.info(
                        "Automatic analysis skipped/failed for %s: %s",
                        group_id,
                        outcome.reason or "unknown",
                    )
                    return
                await self.dispatcher.dispatch(outcome)
                logger.info("Automatic analysis report sent to group %s", group_id)

    async def _run_incremental_analysis_job(self) -> None:
        group_ids = await self._resolve_group_ids()
        if not group_ids:
            logger.info("No groups resolved for incremental analysis")
            return

        stagger = self.config_manager.get_incremental_stagger_seconds()
        tasks = []
        for index, group_id in enumerate(group_ids):
            tasks.append(
                asyncio.create_task(
                    self._run_group_incremental_analysis(
                        group_id,
                        delay=index * stagger,
                    )
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_incremental_final_report_job(self) -> None:
        group_ids = await self._resolve_group_ids()
        if not group_ids:
            logger.info("No groups resolved for incremental final report")
            return

        stagger = self.config_manager.get_incremental_stagger_seconds()
        tasks = []
        for index, group_id in enumerate(group_ids):
            tasks.append(
                asyncio.create_task(
                    self._run_group_incremental_final_report(
                        group_id,
                        delay=index * stagger,
                    )
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_group_incremental_analysis(self, group_id: str, delay: int = 0) -> None:
        if delay > 0:
            await asyncio.sleep(delay)

        async with self._task_semaphore:
            with TraceContext(
                trace_id=TraceContext.generate(prefix="incr", group_name=group_id),
                group_id=group_id,
                platform="onebot",
                operation="incremental_analysis",
            ):
                result = await self.service.run_incremental_analysis(group_id)
                if not result.success:
                    logger.info(
                        "Incremental analysis skipped/failed for %s: %s",
                        group_id,
                        result.reason or "unknown",
                    )
                    return
                logger.info(
                    "Incremental analysis completed for %s: %s",
                    group_id,
                    result.batch_summary,
                )

                if self.config_manager.get_incremental_report_immediately():
                    final_outcome = await self.service.run_incremental_final_report(group_id)
                    if final_outcome.success:
                        await self.dispatcher.dispatch(final_outcome)

    async def _run_group_incremental_final_report(
        self,
        group_id: str,
        delay: int = 0,
    ) -> None:
        if delay > 0:
            await asyncio.sleep(delay)

        async with self._task_semaphore:
            with TraceContext(
                trace_id=TraceContext.generate(prefix="final", group_name=group_id),
                group_id=group_id,
                platform="onebot",
                operation="incremental_final_report",
            ):
                outcome = await self.service.run_incremental_final_report(group_id)
                if not outcome.success:
                    logger.info(
                        "Incremental final report skipped/failed for %s: %s",
                        group_id,
                        outcome.reason or "unknown",
                    )
                    return
                await self.dispatcher.dispatch(outcome)
                cutoff = self._batch_retention_cutoff()
                cleaned = await self.service.history_store.cleanup_old_batches(
                    group_id,
                    cutoff,
                )
                logger.info(
                    "Incremental final report sent to %s; cleaned %s old batches",
                    group_id,
                    cleaned,
                )

    def _parse_time(self, time_str: str) -> tuple[int, int]:
        normalized = str(time_str).replace("：", ":").strip()
        hour_str, minute_str = normalized.split(":")
        return int(hour_str), int(minute_str)

    def _register_daily_jobs(self) -> None:
        for index, time_str in enumerate(self.config_manager.get_auto_analysis_time()):
            hour, minute = self._parse_time(time_str)
            job_id = f"daily_analysis_{index}"
            trigger = CronTrigger(hour=hour, minute=minute)
            self.scheduler.add_job(
                self._run_daily_analysis_job,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
                misfire_grace_time=60,
            )
            self._job_ids.append(job_id)
            logger.info("Registered automatic analysis job at %02d:%02d", hour, minute)

    def _register_incremental_jobs(self) -> None:
        active_start = self.config_manager.get_incremental_active_start_hour()
        active_end = self.config_manager.get_incremental_active_end_hour()
        interval_minutes = self.config_manager.get_incremental_interval_minutes()
        max_daily = self.config_manager.get_incremental_max_daily_analyses()

        trigger_times: list[tuple[int, int]] = []
        current_minutes = active_start * 60
        end_minutes = active_end * 60
        while current_minutes < end_minutes and len(trigger_times) < max_daily:
            trigger_times.append((current_minutes // 60, current_minutes % 60))
            current_minutes += interval_minutes

        for hour, minute in trigger_times:
            job_id = f"incremental_analysis_{hour:02d}{minute:02d}"
            trigger = CronTrigger(hour=hour, minute=minute)
            self.scheduler.add_job(
                self._run_incremental_analysis_job,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
                misfire_grace_time=60,
            )
            self._job_ids.append(job_id)
            logger.info(
                "Registered incremental analysis job at %02d:%02d",
                hour,
                minute,
            )

        for index, time_str in enumerate(self.config_manager.get_auto_analysis_time()):
            hour, minute = self._parse_time(time_str)
            job_id = f"incremental_final_report_{index}"
            trigger = CronTrigger(hour=hour, minute=minute)
            self.scheduler.add_job(
                self._run_incremental_final_report_job,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
                misfire_grace_time=60,
            )
            self._job_ids.append(job_id)
            logger.info(
                "Registered incremental final report job at %02d:%02d",
                hour,
                minute,
            )

    def _batch_retention_cutoff(self) -> float:
        import time

        return time.time() - (self.config_manager.get_analysis_days() * 24 * 3600)
