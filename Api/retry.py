"""Storm-safe HTTP client retry helper with exponential backoff, full jitter, and deadline (P11)."""

from __future__ import annotations

from dataclasses import dataclass
import random
import time
from typing import Callable, TypeVar
import uuid


T = TypeVar("T")


class RetryDeadlineExceeded(TimeoutError):
    """Raised when the retry loop exhausts the caller's total deadline."""

    def __init__(self, attempts: int, last_error: Exception | None = None) -> None:
        super().__init__(f"Retry deadline exceeded after {attempts} attempt(s).")
        self.attempts = attempts
        self.last_error = last_error


@dataclass(frozen=True)
class RetryPolicy:
    base_delay_seconds: float = 0.05
    max_delay_seconds: float = 1.0
    deadline_seconds: float = 1.0
    retryable_statuses: tuple[int, ...] = (429, 500, 502, 503, 504)


def compute_full_jitter_delay(
    attempt: int,
    base_delay_seconds: float,
    max_delay_seconds: float,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    """Compute full-jitter backoff: random(0, min(max_delay, base * 2**attempt))."""
    exp_cap = min(max_delay_seconds, base_delay_seconds * (2**attempt))
    return max(0.0, rng(0.0, exp_cap))


def call_with_retry(
    operation: Callable[[str], T],
    *,
    idempotency_key: str | None = None,
    policy: RetryPolicy | None = None,
    is_retryable_result: Callable[[T], bool] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    rng: Callable[[float, float], float] = random.uniform,
) -> T:
    """Execute an idempotent operation with exponential backoff, full jitter, and a total deadline."""
    cfg = policy or RetryPolicy()
    key = idempotency_key or str(uuid.uuid4())
    deadline = clock_fn() + cfg.deadline_seconds
    attempt = 0
    last_error: Exception | None = None

    while True:
        attempt += 1
        try:
            result = operation(key)
            if is_retryable_result is None or not is_retryable_result(result):
                return result
            last_error = RuntimeError("Retryable response status received.")
        except (ConnectionError, TimeoutError, OSError) as exc:
            last_error = exc

        now = clock_fn()
        remaining = deadline - now
        if remaining <= 0:
            raise RetryDeadlineExceeded(attempts=attempt, last_error=last_error)

        delay = compute_full_jitter_delay(
            attempt=attempt - 1,
            base_delay_seconds=cfg.base_delay_seconds,
            max_delay_seconds=cfg.max_delay_seconds,
            rng=rng,
        )
        sleep_time = min(delay, remaining)
        if sleep_time > 0:
            sleep_fn(sleep_time)
        if clock_fn() >= deadline:
            raise RetryDeadlineExceeded(attempts=attempt, last_error=last_error)
