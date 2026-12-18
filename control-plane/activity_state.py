"""Canonical Home activity lifecycle and asynchronous avatar presentation.

The control plane owns one operational state stream.  The browser reads its
snapshot for status text and the optional native host receives a mapped avatar
state on a background executor.  Avatar delivery is deliberately best effort:
it must never add latency to the request that produced the state.
"""
from __future__ import annotations

from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass
import threading
import time
from typing import Callable


CANONICAL_ACTIVITY_STATES = (
    "idle",
    "reading",
    "searching",
    "thinking",
    "answering",
    "complete",
    "error",
)
ACTIVITY_LABELS = {
    "idle": "Idle",
    "reading": "Reading sources",
    "searching": "Searching",
    "thinking": "Thinking",
    "answering": "Answering",
    "complete": "Idle",
    "error": "Error",
}
# These are the established host/asset states.  The operational stream stays
# small and stable while the existing avatar protocol remains compatible.
AVATAR_STATE_FOR_ACTIVITY = {
    "idle": "idle",
    "reading": "reading",
    "searching": "searching_vault",
    "thinking": "thinking",
    "answering": "speaking",
    "complete": "idle",
    "error": "error",
}


@dataclass(frozen=True)
class ActivitySnapshot:
    chat_id: str
    state: str
    label: str
    sequence: int
    changed_at: float
    message: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "chat_id": self.chat_id,
            "state": self.state,
            "label": self.label,
            "sequence": self.sequence,
            "changed_at": self.changed_at,
            "message": self.message,
        }


class ActivityStateStream:
    """Small per-chat state stream shared by Home status and avatar output."""

    def __init__(
        self,
        *,
        emit_avatar_state: Callable[[str, str], bool] | None = None,
        executor: Executor | None = None,
        terminal_dwell_seconds: float = 4.0,
    ) -> None:
        self._emit_avatar_state = emit_avatar_state
        self._executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix="activity-avatar")
        self._owns_executor = executor is None
        self._lock = threading.RLock()
        self._snapshots: dict[str, ActivitySnapshot] = {}
        self._current_snapshot: ActivitySnapshot | None = None
        self._sequence = 0
        self._last_avatar_state: str | None = None
        self._last_avatar_status: str | None = None
        self._terminal_dwell_seconds = terminal_dwell_seconds
        self._terminal_timer: threading.Timer | None = None

    def publish(self, chat_id: str, state: str, message: str = "") -> ActivitySnapshot:
        if state not in CANONICAL_ACTIVITY_STATES:
            raise ValueError(f"Unknown Home activity state: {state}")
        now = time.time()
        with self._lock:
            if self._terminal_timer is not None:
                self._terminal_timer.cancel()
                self._terminal_timer = None
            self._sequence += 1
            snapshot = ActivitySnapshot(
                chat_id=str(chat_id), state=state, label=ACTIVITY_LABELS[state],
                sequence=self._sequence, changed_at=now, message=str(message or ""),
            )
            self._snapshots[str(chat_id)] = snapshot
            self._current_snapshot = snapshot
            if state in {"complete", "error"}:
                timer = threading.Timer(self._terminal_dwell_seconds, self._return_to_idle, args=(snapshot,))
                timer.daemon = True
                self._terminal_timer = timer
                timer.start()
            avatar_state = AVATAR_STATE_FOR_ACTIVITY[state]
            status_text = str(message or ACTIVITY_LABELS[state]).strip()
            should_emit = bool(
                avatar_state
                and (avatar_state != self._last_avatar_state or status_text != self._last_avatar_status)
            )
            if should_emit:
                self._last_avatar_state = str(avatar_state)
                self._last_avatar_status = status_text
        if should_emit and self._emit_avatar_state is not None:
            # Submission is intentionally not awaited.  The native host has
            # its own 800 ms minimum-dwell/coalescing policy.
            self._executor.submit(self._deliver_avatar_state, str(avatar_state), status_text)
        return snapshot

    def _return_to_idle(self, terminal: ActivitySnapshot) -> None:
        with self._lock:
            # A newer turn must never be cleared by an older timer.
            if self._current_snapshot is terminal:
                self.publish(terminal.chat_id, "idle", "Idle")

    def snapshot(self, chat_id: str) -> ActivitySnapshot:
        with self._lock:
            return self._snapshots.get(str(chat_id)) or ActivitySnapshot(
                chat_id=str(chat_id), state="idle", label=ACTIVITY_LABELS["idle"],
                sequence=0, changed_at=time.time(), message="",
            )

    def current_snapshot(self) -> ActivitySnapshot:
        """Return the current application-wide state shown by the Rust host."""
        with self._lock:
            return self._current_snapshot or ActivitySnapshot(
                chat_id="", state="idle", label=ACTIVITY_LABELS["idle"],
                sequence=0, changed_at=time.time(), message=ACTIVITY_LABELS["idle"],
            )

    def _deliver_avatar_state(self, state: str, status: str) -> None:
        try:
            self._emit_avatar_state(state, status)
        except Exception:
            # Avatar presentation is optional and never part of request work.
            return

    def close(self) -> None:
        with self._lock:
            if self._terminal_timer is not None:
                self._terminal_timer.cancel()
                self._terminal_timer = None
        if self._owns_executor and hasattr(self._executor, "shutdown"):
            self._executor.shutdown(wait=False, cancel_futures=True)


__all__ = [
    "ACTIVITY_LABELS", "AVATAR_STATE_FOR_ACTIVITY", "ActivitySnapshot",
    "ActivityStateStream", "CANONICAL_ACTIVITY_STATES",
]
