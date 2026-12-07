"""Public contracts for the Payments bounded context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum


class PaymentStatus(str, Enum):
    AUTHORIZED = "Authorized"
    DECLINED = "Declined"


@dataclass(frozen=True)
class PaymentRequest:
    reservation_ref: str
    room_id: str
    night: str
    guest_name: str
    amount: int
    currency: str = "USD"


@dataclass(frozen=True)
class PaymentResult:
    status: PaymentStatus
    transaction_id: str | None = None
    message: str = ""


class IPaymentGateway(ABC):
    """Public simulated payment contract exposed by the Payments module."""

    @abstractmethod
    def authorize(self, request: PaymentRequest) -> PaymentResult:
        raise NotImplementedError
