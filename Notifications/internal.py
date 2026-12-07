"""Internal notification sender implementations (Email, SMS, Slow, Bounded Async Queue)."""

from __future__ import annotations

import queue
import threading
import time

from Notifications.contracts import (
    Confirmation,
    INotificationSender,
    INotificationStatsProvider,
    NotificationStats,
)


class EmailNotificationSender(INotificationSender):
    """Simulated email notification sender."""

    def __init__(self) -> None:
        self.sent_messages: list[str] = []

    def send_confirmation(self, confirmation: Confirmation) -> None:
        self.sent_messages.append(
            f"[EMAIL] Confirmed {confirmation.reservation_id}: "
            f"Room {confirmation.room_id} on {confirmation.night} for {confirmation.guest_name}"
        )


class SmsNotificationSender(INotificationSender):
    """R6 SMS notification sender."""

    def __init__(self) -> None:
        self.sent_messages: list[str] = []

    def send_confirmation(self, confirmation: Confirmation) -> None:
        self.sent_messages.append(
            f"[SMS] Confirmed {confirmation.reservation_id}: "
            f"Room {confirmation.room_id} ({confirmation.night}) - {confirmation.guest_name}"
        )


class FakeNotificationSender(INotificationSender):
    """Deterministic test double capturing Notifications-owned Confirmation DTOs."""

    def __init__(self) -> None:
        self.sent_confirmations: list[Confirmation] = []

    def send_confirmation(self, confirmation: Confirmation) -> None:
        self.sent_confirmations.append(confirmation)


class SlowSender(INotificationSender):
    """Simulated slow email provider sleeping `delay_seconds` per message (P10)."""

    def __init__(
        self,
        delay_seconds: float = 1.0,
        inner: INotificationSender | None = None,
    ) -> None:
        self._delay_seconds = max(0.0, delay_seconds)
        self._inner = inner or EmailNotificationSender()
        self.sent_messages: list[str] = getattr(self._inner, "sent_messages", [])

    def send_confirmation(self, confirmation: Confirmation) -> None:
        if self._delay_seconds > 0:
            time.sleep(self._delay_seconds)
        self._inner.send_confirmation(confirmation)


class QueuedNotificationSender(INotificationSender, INotificationStatsProvider):
    """Async background notification dispatcher with bounded queue backpressure & graceful drain."""

    def __init__(
        self,
        delegate: INotificationSender,
        max_queue_size: int = 64,
        worker_count: int = 1,
    ) -> None:
        self._delegate = delegate
        # max_queue_size <= 0 creates an unbounded queue; > 0 enforces backpressure.
        self._queue: queue.Queue[Confirmation | None] = queue.Queue(
            maxsize=max(0, max_queue_size)
        )
        self._lock = threading.Lock()
        self._accepted = 0
        self._rejected = 0
        self._completed = 0
        self._closed = False
        self._workers: list[threading.Thread] = []
        self.sent_messages: list[str] = getattr(delegate, "sent_messages", [])

        for idx in range(max(1, worker_count)):
            worker = threading.Thread(
                target=self._run_worker,
                name=f"notif-worker-{idx}",
                daemon=True,
            )
            worker.start()
            self._workers.append(worker)

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            try:
                self._delegate.send_confirmation(item)
            finally:
                with self._lock:
                    self._completed += 1
                self._queue.task_done()

    def send_confirmation(self, confirmation: Confirmation) -> None:
        with self._lock:
            if self._closed:
                self._rejected += 1
                return
            try:
                self._queue.put_nowait(confirmation)
                self._accepted += 1
            except queue.Full:
                # Backpressure: reject excess items immediately rather than blocking HTTP workers.
                self._rejected += 1

    def stats(self) -> NotificationStats:
        with self._lock:
            return NotificationStats(
                accepted=self._accepted,
                rejected=self._rejected,
                completed=self._completed,
                queued=self._queue.qsize(),
            )

    def shutdown(self, timeout: float = 10.0) -> None:
        """Stop accepting new notifications and drain all queued items cleanly."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        for _ in self._workers:
            # Block until space exists for sentinel so existing queued items drain first.
            self._queue.put(None)
        deadline = time.monotonic() + timeout
        for worker in self._workers:
            remaining = max(0.05, deadline - time.monotonic())
            worker.join(timeout=remaining)
