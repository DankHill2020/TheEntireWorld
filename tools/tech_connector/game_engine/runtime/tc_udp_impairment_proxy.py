from __future__ import annotations

"""Bounded UDP path impairment used by packaged-runtime qualification."""

from dataclasses import asdict
import heapq
import random
import socket
import threading
import time
from typing import Any

from tech_connector.game_engine.runtime.tc_network_impairment_service import (
    NetworkImpairmentProfile,
)


class UdpImpairmentProxy:
    """Forward authenticated UDP datagrams through deterministic downstream impairment.

    Client-to-server control traffic remains direct through the proxy. Server-to-client
    replication traffic receives the configured loss, latency, jitter, duplication,
    and reordering. The proxy never reads or changes authenticated payload bytes.
    """

    def __init__(
        self,
        client_endpoint: tuple[str, int],
        *,
        profile: NetworkImpairmentProfile | None = None,
        seed: int = 1,
        listen_address: str = "127.0.0.1",
        impair_upstream: bool = False,
        drop_first_upstream_datagrams: int = 0,
    ) -> None:
        self.profile = profile or NetworkImpairmentProfile()
        self.seed = int(seed)
        self.client_endpoint = (str(client_endpoint[0]), int(client_endpoint[1]))
        self.impair_upstream = bool(impair_upstream)
        self.drop_first_upstream_datagrams = max(0, int(drop_first_upstream_datagrams))
        self._forced_upstream_drops = 0
        self._random = random.Random(self.seed)
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind((str(listen_address), 0))
        self._socket.settimeout(0.01)
        bound = self._socket.getsockname()
        self.listen_endpoint = (str(bound[0]), int(bound[1]))
        self._server_endpoint: tuple[str, int] | None = None
        self._events: list[tuple[float, int, tuple[str, int], bytes, str]] = []
        self._order = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._metrics = {
            "received_downstream": 0,
            "received_upstream": 0,
            "forwarded_downstream": 0,
            "forwarded_upstream": 0,
            "dropped_downstream": 0,
            "dropped_upstream": 0,
            "duplicated_downstream": 0,
            "duplicated_upstream": 0,
            "reordered_downstream": 0,
            "reordered_upstream": 0,
            "unknown_upstream_dropped": 0,
            "forced_upstream_drops": 0,
            "queue_overflows": 0,
            "peak_queued_datagrams": 0,
        }

    def start(self) -> "UdpImpairmentProxy":
        if self._thread is not None:
            raise RuntimeError("UDP impairment proxy has already been started.")
        self._thread = threading.Thread(
            target=self._run, name="tc-udp-impairment-proxy", daemon=True,
        )
        self._thread.start()
        return self

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.0, float(timeout)))
            if thread.is_alive():
                raise TimeoutError("UDP impairment proxy did not stop cleanly.")
        self._socket.close()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._flush_due()
            try:
                payload, source = self._socket.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            normalized_source = (str(source[0]), int(source[1]))
            if normalized_source == self.client_endpoint:
                self._metrics["received_upstream"] += 1
                if self._forced_upstream_drops < self.drop_first_upstream_datagrams:
                    self._forced_upstream_drops += 1
                    self._metrics["forced_upstream_drops"] += 1
                    self._metrics["dropped_upstream"] += 1
                    continue
                if self._server_endpoint is None:
                    self._metrics["unknown_upstream_dropped"] += 1
                    continue
                if self.impair_upstream:
                    self._schedule(payload, self._server_endpoint, "upstream")
                else:
                    self._socket.sendto(payload, self._server_endpoint)
                    self._metrics["forwarded_upstream"] += 1
                continue
            self._server_endpoint = normalized_source
            self._metrics["received_downstream"] += 1
            self._schedule(payload, self.client_endpoint, "downstream")
        self._flush_due(force=True)

    def _schedule(self, payload: bytes, target: tuple[str, int], direction: str) -> None:
        if self._random.random() < self.profile.packet_loss:
            self._metrics[f"dropped_{direction}"] += 1
            return
        delay_ms = max(
            0.0,
            self.profile.latency_ms
            + self._random.uniform(-self.profile.jitter_ms, self.profile.jitter_ms),
        )
        if self._random.random() < self.profile.reorder_probability:
            delay_ms += self.profile.reorder_delay_ms
            self._metrics[f"reordered_{direction}"] += 1
        self._push(payload, target, direction, delay_ms)
        if self._random.random() < self.profile.duplicate_probability:
            self._metrics[f"duplicated_{direction}"] += 1
            self._push(
                payload, target, direction,
                delay_ms + max(0.1, self.profile.jitter_ms * 0.25),
            )

    def _push(
        self, payload: bytes, target: tuple[str, int], direction: str, delay_ms: float,
    ) -> None:
        if len(self._events) >= self.profile.maximum_queued_packets:
            self._metrics["queue_overflows"] += 1
            return
        self._order += 1
        heapq.heappush(
            self._events,
            (
                time.monotonic() + float(delay_ms) / 1000.0,
                self._order,
                target,
                bytes(payload),
                direction,
            ),
        )
        self._metrics["peak_queued_datagrams"] = max(
            self._metrics["peak_queued_datagrams"], len(self._events),
        )

    def _flush_due(self, *, force: bool = False) -> None:
        now = time.monotonic()
        while self._events and (force or self._events[0][0] <= now):
            _due, _order, target, payload, direction = heapq.heappop(self._events)
            try:
                self._socket.sendto(payload, target)
            except OSError:
                return
            self._metrics[f"forwarded_{direction}"] += 1

    def metrics(self) -> dict[str, Any]:
        return {
            "schema": "tech_connector.udp_impairment_proxy.v1",
            "seed": self.seed,
            "listen_endpoint": list(self.listen_endpoint),
            "client_endpoint": list(self.client_endpoint),
            "impair_upstream": self.impair_upstream,
            "drop_first_upstream_datagrams": self.drop_first_upstream_datagrams,
            "server_endpoint": list(self._server_endpoint) if self._server_endpoint else None,
            "profile": asdict(self.profile),
            "pending_datagrams": len(self._events),
            **self._metrics,
        }


__all__ = ["UdpImpairmentProxy"]
