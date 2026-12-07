"""Read-your-writes cookie-based DB router for primary vs. read-replica reads (P12)."""

from __future__ import annotations

import time
from typing import Callable, Mapping
from flask import Response

from Reservations.contracts import IBookingService


class ReadYourWrites:
    """Routes a guest's reads to primary for `window_seconds` after their write, else replica."""

    COOKIE_NAME = "hotel_ryw"

    def __init__(
        self,
        primary_service: IBookingService,
        replica_service: IBookingService | None = None,
        window_seconds: float = 5.0,
        clock_fn: Callable[[], float] = time.time,
    ) -> None:
        self._primary = primary_service
        self._replica = replica_service or primary_service
        self._window_seconds = window_seconds
        self._clock = clock_fn

    @property
    def window_seconds(self) -> float:
        return self._window_seconds

    def mark_write(self, response: Response) -> Response:
        """Set a short-lived cookie recording when this client last wrote to primary."""
        now = self._clock()
        max_age = max(1, int(round(self._window_seconds)))
        response.set_cookie(
            self.COOKIE_NAME,
            value=f"{now:.6f}",
            max_age=max_age,
            path="/",
            httponly=True,
            samesite="Lax",
        )
        return response

    def should_read_primary(self, cookies: Mapping[str, str]) -> bool:
        raw = cookies.get(self.COOKIE_NAME)
        if not raw:
            return False
        try:
            write_ts = float(raw)
        except ValueError:
            return False
        elapsed = self._clock() - write_ts
        return 0.0 <= elapsed < self._window_seconds

    def select_reader(self, cookies: Mapping[str, str]) -> tuple[IBookingService, str]:
        if self.should_read_primary(cookies):
            return self._primary, "primary"
        return self._replica, "replica"
