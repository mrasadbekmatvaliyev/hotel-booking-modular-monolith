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


class INotificationSender(ABC):
    """Public notification dispatch contract."""

    @abstractmethod
    def send_confirmation(self, confirmation: Confirmation) -> None:
        raise NotImplementedError
