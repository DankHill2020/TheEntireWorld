from __future__ import annotations

"""Deterministic latency/loss simulation for networked runtime qualification."""

from copy import deepcopy
from dataclasses import asdict, dataclass
import heapq
import math
import random
from typing import Any


@dataclass(frozen=True)
class NetworkImpairmentProfile:
    latency_ms: float = 80.0
    jitter_ms: float = 25.0
    packet_loss: float = 0.12
    duplicate_probability: float = 0.05
    reorder_probability: float = 0.10
    reorder_delay_ms: float = 90.0
    retry_ms: float = 70.0
    maximum_attempts: int = 8
    maximum_queued_packets: int = 4096

    def __post_init__(self) -> None:
        for name in ("latency_ms", "jitter_ms", "reorder_delay_ms", "retry_ms"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and non-negative.")
        for name in ("packet_loss", "duplicate_probability", "reorder_probability"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between zero and one.")
        if self.maximum_attempts < 1 or self.maximum_queued_packets < 1:
            raise ValueError("Network impairment bounds must be positive.")


@dataclass(frozen=True)
class DeliveredPacket:
    sequence: int
    payload: dict[str, Any]
    sent_at_ms: float
    delivered_at_ms: float
    attempt: int
    duplicate: bool = False


@dataclass(order=True)
class _ScheduledEvent:
    due_ms: float
    order: int
    kind: str
    sequence: int
    sent_at_ms: float
    attempt: int
    reliable: bool
    payload: dict[str, Any]
    duplicate: bool = False


class DeterministicNetworkSimulator:
    """Bounded virtual network whose impairment decisions replay from a seed."""

    def __init__(self, profile: NetworkImpairmentProfile | None = None, *, seed: int = 1) -> None:
        self.profile = profile or NetworkImpairmentProfile()
        self.seed = int(seed)
        self._random = random.Random(self.seed)
        self._events: list[_ScheduledEvent] = []
        self._next_sequence = 1
        self._order = 0
        self._stats = {
            "logical_packets": 0, "transmissions": 0, "delivered": 0,
            "dropped_transmissions": 0, "duplicates": 0, "reordered": 0,
            "retries": 0, "abandoned": 0, "queue_overflows": 0,
            "peak_queued_packets": 0,
        }

    def send(
        self, payload: dict[str, Any], *, now_ms: float, reliable: bool = False,
    ) -> int:
        if not math.isfinite(float(now_ms)) or now_ms < 0.0:
            raise ValueError("Virtual network time must be finite and non-negative.")
        if not isinstance(payload, dict):
            raise TypeError("Network payload must be a mapping.")
        sequence = self._next_sequence
        self._next_sequence += 1
        self._stats["logical_packets"] += 1
        self._schedule_attempt(sequence, deepcopy(payload), float(now_ms), 1, bool(reliable))
        return sequence

    def advance(self, now_ms: float) -> tuple[DeliveredPacket, ...]:
        if not math.isfinite(float(now_ms)) or now_ms < 0.0:
            raise ValueError("Virtual network time must be finite and non-negative.")
        delivered: list[DeliveredPacket] = []
        while self._events and self._events[0].due_ms <= float(now_ms):
            event = heapq.heappop(self._events)
            if event.kind == "retry":
                self._stats["retries"] += 1
                self._schedule_attempt(
                    event.sequence, event.payload, event.due_ms, event.attempt, event.reliable,
                )
                continue
            self._stats["delivered"] += 1
            delivered.append(DeliveredPacket(
                event.sequence, deepcopy(event.payload), event.sent_at_ms,
                event.due_ms, event.attempt, event.duplicate,
            ))
        return tuple(delivered)

    def _schedule_attempt(
        self, sequence: int, payload: dict[str, Any], now_ms: float,
        attempt: int, reliable: bool,
    ) -> None:
        self._stats["transmissions"] += 1
        if self._random.random() < self.profile.packet_loss:
            self._stats["dropped_transmissions"] += 1
            if reliable and attempt < self.profile.maximum_attempts:
                self._push(_ScheduledEvent(
                    now_ms + self.profile.retry_ms, self._next_order(), "retry", sequence,
                    now_ms, attempt + 1, reliable, deepcopy(payload), False,
                ))
            elif reliable:
                self._stats["abandoned"] += 1
            return
        jitter = self._random.uniform(-self.profile.jitter_ms, self.profile.jitter_ms)
        delay = max(0.0, self.profile.latency_ms + jitter)
        if self._random.random() < self.profile.reorder_probability:
            delay += self.profile.reorder_delay_ms
            self._stats["reordered"] += 1
        delivery = now_ms + delay
        self._push(_ScheduledEvent(
            delivery, self._next_order(), "delivery", sequence, now_ms,
            attempt, reliable, deepcopy(payload), False,
        ))
        if self._random.random() < self.profile.duplicate_probability:
            self._stats["duplicates"] += 1
            self._push(_ScheduledEvent(
                delivery + max(0.01, self.profile.jitter_ms * 0.25), self._next_order(),
                "delivery", sequence, now_ms, attempt, reliable, deepcopy(payload), True,
            ))

    def _push(self, event: _ScheduledEvent) -> None:
        if len(self._events) >= self.profile.maximum_queued_packets:
            self._stats["queue_overflows"] += 1
            if event.reliable:
                self._stats["abandoned"] += 1
            return
        heapq.heappush(self._events, event)
        self._stats["peak_queued_packets"] = max(
            self._stats["peak_queued_packets"], len(self._events),
        )

    def _next_order(self) -> int:
        self._order += 1
        return self._order

    @property
    def pending_count(self) -> int:
        return len(self._events)

    def metrics(self) -> dict[str, Any]:
        return {
            "schema": "tech_connector.network_impairment_metrics.v1",
            "seed": self.seed,
            "profile": asdict(self.profile),
            **self._stats,
            "pending_packets": len(self._events),
        }


__all__ = [
    "DeliveredPacket", "DeterministicNetworkSimulator", "NetworkImpairmentProfile",
]
