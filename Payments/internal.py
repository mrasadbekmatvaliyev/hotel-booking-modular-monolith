"""Internal simulated implementation for the Payments bounded context."""

from __future__ import annotations

from Payments.contracts import IPaymentGateway, PaymentRequest, PaymentResult, PaymentStatus


class SimulatedPaymentGateway(IPaymentGateway):
    """In-memory simulated payment gateway."""

    def __init__(self, max_allowed_amount: int = 10000) -> None:
        self._max_allowed_amount = max_allowed_amount
        self._seq = 0
        self.authorized_requests: list[PaymentRequest] = []

    def authorize(self, request: PaymentRequest) -> PaymentResult:
        if request.amount <= 0 or request.amount > self._max_allowed_amount:
            return PaymentResult(
                status=PaymentStatus.DECLINED,
                message=f"Amount {request.amount} {request.currency} declined.",
            )
        self._seq += 1
        self.authorized_requests.append(request)
        return PaymentResult(
            status=PaymentStatus.AUTHORIZED,
            transaction_id=f"PAY-{self._seq:04d}",
            message=f"Authorized {request.amount} {request.currency}.",
        )
