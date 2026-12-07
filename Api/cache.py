"""Redis cache-aside availability cache and request/DB stats tracker (P08)."""

from __future__ import annotations

import json
import threading
from typing import Any


class StatsTracker:
    """Thread-safe metrics exposed on GET /stats."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.db_queries = 0
        self.cache_hits = 0
        self.cache_misses = 0
        self.total_searches = 0

    def inc_db_query(self) -> None:
        with self._lock:
            self.db_queries += 1

    def record_search(self, hit: bool) -> None:
        with self._lock:
            self.total_searches += 1
            if hit:
                self.cache_hits += 1
            else:
                self.cache_misses += 1

    def snapshot(self, cache_version: int) -> dict[str, int]:
        with self._lock:
            return {
                "dbQueries": self.db_queries,
                "cacheHits": self.cache_hits,
                "cacheMisses": self.cache_misses,
                "cacheVersion": cache_version,
                "totalSearches": self.total_searches,
            }


class AvailabilityCache:
    """Cache-aside Redis store using versioned keys `availability:v{version}:{checkIn}:{checkOut}`."""

    VERSION_KEY = "availability:version"

    def __init__(
        self,
        redis_client: Any | None,
        ttl_seconds: int = 30,
        invalidate_on_write: bool = True,
    ) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._invalidate_on_write = invalidate_on_write

    @property
    def enabled(self) -> bool:
        return self._redis is not None

    def get_version(self) -> int:
        if self._redis is None:
            return 0
        raw = self._redis.get(self.VERSION_KEY)
        if raw is None:
            self._redis.set(self.VERSION_KEY, "1", nx=True)
            raw = self._redis.get(self.VERSION_KEY)
        return int(raw or 1)

    def build_key(self, version: int, check_in: str, check_out: str) -> str:
        return f"availability:v{version}:{check_in}:{check_out}"

    def get_available(self, check_in: str, check_out: str) -> list[dict[str, Any]] | None:
        if self._redis is None:
            return None
        version = self.get_version()
        key = self.build_key(version, check_in, check_out)
        raw = self._redis.get(key)
        if raw is None:
            return None
        return json.loads(raw)

    def set_available(
        self, check_in: str, check_out: str, rooms: list[dict[str, Any]]
    ) -> str | None:
        if self._redis is None:
            return None
        version = self.get_version()
        key = self.build_key(version, check_in, check_out)
        self._redis.set(key, json.dumps(rooms), ex=self._ttl)
        return key

    def invalidate(self) -> int:
        if self._redis is None or not self._invalidate_on_write:
            return self.get_version()
        return int(self._redis.incr(self.VERSION_KEY))
