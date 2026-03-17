from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable, TypeVar


T = TypeVar("T")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class EndpointHealth:
    endpoint: str
    healthy: bool = True
    failures: int = 0
    last_checked_at: datetime | None = None
    last_error: str | None = None


@dataclass(slots=True)
class RpcEndpointPool:
    endpoints: tuple[str, ...]
    failure_threshold: int = 3
    _health: dict[str, EndpointHealth] = field(init=False, default_factory=dict)
    _cursor: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        if not self.endpoints:
            raise ValueError("at least one RPC endpoint is required")
        self._health = {
            endpoint: EndpointHealth(endpoint=endpoint)
            for endpoint in self.endpoints
        }

    def ordered_endpoints(self) -> list[str]:
        health_order = list(self.endpoints[self._cursor :]) + list(self.endpoints[: self._cursor])
        healthy = [endpoint for endpoint in health_order if self._health[endpoint].healthy]
        degraded = [endpoint for endpoint in health_order if not self._health[endpoint].healthy]
        return healthy + degraded

    def current(self) -> str:
        return self.ordered_endpoints()[0]

    def mark_success(self, endpoint: str) -> None:
        status = self._health[endpoint]
        status.healthy = True
        status.failures = 0
        status.last_checked_at = utc_now()
        status.last_error = None
        self._cursor = self.endpoints.index(endpoint)

    def mark_failure(self, endpoint: str, error: str) -> None:
        status = self._health[endpoint]
        status.failures += 1
        status.last_checked_at = utc_now()
        status.last_error = error
        if status.failures >= self.failure_threshold:
            status.healthy = False
        if endpoint == self.current():
            self._cursor = (self._cursor + 1) % len(self.endpoints)

    def health_snapshot(self) -> list[EndpointHealth]:
        return [self._health[endpoint] for endpoint in self.endpoints]

    async def run_with_failover(
        self,
        operation: Callable[[str], Awaitable[T]],
    ) -> T:
        last_error: Exception | None = None
        for endpoint in self.ordered_endpoints():
            try:
                result = await operation(endpoint)
            except Exception as exc:
                self.mark_failure(endpoint, str(exc))
                last_error = exc
                continue
            self.mark_success(endpoint)
            return result
        if last_error is None:
            raise RuntimeError("RPC endpoint pool has no endpoints")
        raise RuntimeError("all RPC endpoints failed") from last_error