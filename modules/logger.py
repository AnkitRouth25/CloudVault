"""Centralized application logging with rotating file and in-memory buffer."""

from __future__ import annotations

import logging
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List


class MemoryLogHandler(logging.Handler):
    """Stores recent log lines in a bounded ring buffer for UI inspection."""

    def __init__(self, capacity: int = 200) -> None:
        super().__init__()
        self._buffer: deque[str] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._buffer.append(msg)
        except Exception:
            self.handleError(record)

    def get_logs(self, limit: int = 100) -> List[str]:
        items = list(self._buffer)
        return items[-limit:]

    def clear(self) -> None:
        self._buffer.clear()


_MEMORY_HANDLER = MemoryLogHandler(capacity=300)
_CONFIGURED = False


def setup_logging(log_level: str = "INFO", log_dir: str = "logs") -> logging.Logger:
    """Configure CloudVault root logger once and return it."""
    global _CONFIGURED
    logger = logging.getLogger("cloudvault")
    level = getattr(logging, log_level.upper(), logging.INFO)
    logger.setLevel(level)

    if _CONFIGURED:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    try:
        log_path = Path(log_dir)
        log_path.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path / "cloudvault.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        # Read-only environments fall back gracefully to console + memory handler
        pass

    _MEMORY_HANDLER.setFormatter(formatter)
    logger.addHandler(_MEMORY_HANDLER)
    logger.propagate = False
    _CONFIGURED = True
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the cloudvault namespace."""
    setup_logging()
    if name.startswith("cloudvault"):
        return logging.getLogger(name)
    return logging.getLogger(f"cloudvault.{name}")


def get_recent_logs(limit: int = 100) -> List[str]:
    """Return recent formatted log entries from memory."""
    return _MEMORY_HANDLER.get_logs(limit=limit)
