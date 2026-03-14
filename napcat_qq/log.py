"""Logging helpers for the standalone NapCat runtime."""

from __future__ import annotations

import logging

from .trace import TraceLogFilter

LOGGER_NAME = "napcat_qq"


def configure_logging(debug: bool = False) -> logging.Logger:
    """Configure process logging once and return the app logger."""
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        logger.setLevel(logging.DEBUG if debug else logging.INFO)
        return logger

    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)s [%(trace_id)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    handler.addFilter(TraceLogFilter())

    logger.addHandler(handler)
    logger.addFilter(TraceLogFilter())
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    return logger


logger = logging.getLogger(LOGGER_NAME)
