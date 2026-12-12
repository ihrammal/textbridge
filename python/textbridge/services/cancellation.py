"""Cancelling long work such as recognition.

Services run in a background thread and are plain blocking functions. The window creates a
CancellationToken, passes it in, and calls cancel() when the user presses Escape. Services call
raise_if_cancelled() between steps and stop child programs through register().
"""

from __future__ import annotations

import threading
from typing import Callable, Optional


class OperationCancelled(Exception):
    """Raised inside a service when the user cancelled the work."""


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._callbacks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise OperationCancelled()

    def register(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Calls callback when cancelled (at once if already cancelled). Returns a function that unregisters it."""
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(callback)
                return lambda: self._unregister(callback)
        callback()
        return lambda: None

    def _unregister(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)


NEVER_CANCELLED: Optional[CancellationToken] = None
