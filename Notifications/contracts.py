"""Public contracts for the Notifications bounded context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class Confirmation:
    """Outbound confirmation message DTO owned by Notifications."""

    reservation_id: str
    room_id: str
    night: str
    guest_name: str


@dataclass(frozen=True)
class NotificationStats:
    """Queue telemetry exposed to monitoring / GET /stats."""

    accepted: int = 0
    rejected: int = 0
    completed: int = 0
    queued: int = 0


class INotificationSender(ABC):
    """Public notification dispatch contract."""

    @abstractmethod
    def send_confirmation(self, confirmation: Confirmation) -> None:
        raise NotImplementedError


class INotificationStatsProvider(ABC):
    """Contract for reading notification queue metrics."""

    @abstractmethod
    def stats(self) -> NotificationStats:
        raise NotImplementedError
