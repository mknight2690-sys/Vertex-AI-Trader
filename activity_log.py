"""Thread-safe activity log — Hermes-identical JSONL + in-memory feed."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from config import ACTIVITY_LOG, DATA_DIR

EventType = Literal[
    "system",
    "research",
    "trade",
    "account",
    "llm",
    "chat",
    "error",
]

_lock = threading.Lock()
_memory: deque[dict[str, Any]] = deque(maxlen=2000)
_subscribers: list[Any] = []


@dataclass
class ActivityEvent:
    ts: float
    type: EventType
    title: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def subscribe(callback) -> None:
    with _lock:
        _subscribers.append(callback)


def unsubscribe(callback) -> None:
    with _lock:
        if callback in _subscribers:
            _subscribers.remove(callback)


def log_event(
    event_type: EventType,
    title: str,
    detail: str = "",
    data: dict[str, Any] | None = None,
) -> ActivityEvent:
    event = ActivityEvent(
        ts=time.time(),
        type=event_type,
        title=title,
        detail=detail,
        data=data or {},
    )
    row = event.to_dict()
    with _lock:
        _memory.append(row)
        _ensure_data_dir()
        with ACTIVITY_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        for cb in list(_subscribers):
            try:
                cb(row)
            except Exception:
                pass
    return event


def recent_events(limit: int = 100) -> list[dict[str, Any]]:
    with _lock:
        return list(_memory)[-limit:]
