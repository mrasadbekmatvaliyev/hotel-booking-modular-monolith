"""Internal notification sender implementations."""

from __future__ import annotations

from Notifications.contracts import Confirmation, INotificationSender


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
