from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterable
from typing import Any

TERMINAL_EVENTS = {"run_finished", "run_failed"}


class ObservableEventList(list[dict[str, Any]]):
    """List wrapper that forwards appended items to a callback without altering caller code."""

    def __init__(
        self,
        initial: Iterable[dict[str, Any]] = (),
        *,
        on_append: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        super().__init__(initial)
        self._on_append = on_append

    def append(self, item: dict[str, Any]) -> None:
        super().append(item)
        if self._on_append is not None:
            self._on_append(item)

    def extend(self, items: Iterable[dict[str, Any]]) -> None:
        materialized = list(items)
        super().extend(materialized)
        if self._on_append is not None:
            for item in materialized:
                self._on_append(item)


class EventBus:
    """Thread-safe pub/sub event bus bridging sync/worker threads to async SSE streams."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._subscribers: dict[
            str,
            list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]],
        ] = {}

    def publish(self, run_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """Record an event in run history and fan it out to all active async subscribers."""
        with self._lock:
            bucket = self._history.setdefault(run_id, [])
            enriched = {
                "seq": len(bucket) + 1,
                "ts": time.time(),
                "run_id": run_id,
                **event,
            }
            bucket.append(enriched)
            targets = list(self._subscribers.get(run_id, []))

        for loop, queue in targets:
            if not loop.is_closed():
                loop.call_soon_threadsafe(queue.put_nowait, enriched)
        return enriched

    def history(self, run_id: str) -> list[dict[str, Any]]:
        """Return a shallow copy of all recorded events for a run."""
        with self._lock:
            return list(self._history.get(run_id, []))

    async def subscribe(
        self,
        run_id: str,
        *,
        replay: bool = True,
        stop_on_terminal: bool = True,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Yield historical (optional) and live events for a run until terminal or cancel."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        with self._lock:
            snapshot = list(self._history.get(run_id, [])) if replay else []
            self._subscribers.setdefault(run_id, []).append((loop, queue))

        last_seq = 0
        try:
            for item in snapshot:
                last_seq = int(item.get("seq", last_seq))
                yield item
                if stop_on_terminal and item.get("type") in TERMINAL_EVENTS:
                    return

            while True:
                item = await queue.get()
                seq = int(item.get("seq", 0))
                if seq <= last_seq:
                    continue
                last_seq = seq
                yield item
                if stop_on_terminal and item.get("type") in TERMINAL_EVENTS:
                    return
        finally:
            with self._lock:
                subs = self._subscribers.get(run_id)
                if subs:
                    subs[:] = [
                        pair for pair in subs if pair != (loop, queue)
                    ]
                    if not subs:
                        self._subscribers.pop(run_id, None)