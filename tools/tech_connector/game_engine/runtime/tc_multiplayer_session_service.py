"""Authoritative lobby, host migration, travel, and reconnect continuity."""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
from typing import Any, Mapping

from .tc_temporal_debug_service import TemporalDebugRecorder


SCHEMA = "tech_connector.multiplayer_session.v1"


@dataclass
class SessionPlayer:
    player_id: str
    display_name: str
    join_order: int
    connected: bool = True
    reconnect_generation: int = 0


class MultiplayerSession:
    """Keep player identity and ownership stable across host/runtime changes."""

    def __init__(
        self,
        session_id: str,
        *,
        session_secret: bytes,
        max_players: int = 8,
        level: str = "DefaultLevel",
        temporal_recorder: TemporalDebugRecorder | None = None,
        correlation_id: str = "",
    ) -> None:
        session = str(session_id or "").strip()
        secret = bytes(session_secret or b"")
        if not session:
            raise ValueError("Multiplayer sessions require a stable session ID.")
        if len(secret) < 16:
            raise ValueError("Multiplayer session secrets must contain at least 16 bytes.")
        self.session_id = session
        self._secret = secret
        self.max_players = max(1, int(max_players))
        self.level = str(level or "DefaultLevel")
        self.epoch = 1
        self.world_revision = 0
        self.host_player_id = ""
        self.host_migrations = 0
        self.players: dict[str, SessionPlayer] = {}
        self.entity_owners: dict[str, str] = {}
        self.temporal_recorder = temporal_recorder
        self.timeline_id = TemporalDebugRecorder.new_timeline()
        self.correlation_id = str(correlation_id or session)
        self._debug_frame = 0
        if self.temporal_recorder is not None:
            self.temporal_recorder.checkpoint(0, self.snapshot(), timeline_id=self.timeline_id)

    def join(
        self,
        player_id: str,
        display_name: str = "",
        *,
        reconnect_ticket: str = "",
    ) -> dict[str, Any]:
        key = str(player_id or "").strip()
        if not key:
            raise ValueError("Joining a multiplayer session requires a player ID.")
        existing = self.players.get(key)
        reconnected = existing is not None
        if existing is None:
            if reconnect_ticket:
                raise ValueError("A reconnect ticket cannot create a new player identity.")
            if len(self.players) >= self.max_players:
                raise RuntimeError("The multiplayer session is full.")
            existing = SessionPlayer(
                player_id=key,
                display_name=str(display_name or key),
                join_order=len(self.players),
            )
            self.players[key] = existing
        else:
            if existing.connected:
                raise RuntimeError(f"Player is already connected: {key}")
            self._verify_reconnect_ticket(key, reconnect_ticket)
            existing.connected = True
            existing.reconnect_generation += 1
            if display_name:
                existing.display_name = str(display_name)
        if not self.host_player_id:
            self.host_player_id = key
            if len(self.players) > 1:
                self.epoch += 1
        result = {
            "session_id": self.session_id,
            "player_id": key,
            "host_player_id": self.host_player_id,
            "epoch": self.epoch,
            "reconnected": reconnected,
            "reconnect_ticket": self.reconnect_ticket(key),
        }
        self._record(
            "player_reconnected" if reconnected else "player_joined", key,
            payload={key_name: value for key_name, value in result.items() if key_name != "reconnect_ticket"},
            changes={f"players.{key}.connected": {"after": True}},
        )
        return result

    def disconnect(self, player_id: str) -> dict[str, Any]:
        player = self._player(player_id)
        player.connected = False
        old_host = self.host_player_id
        migrated = old_host == player.player_id
        if migrated:
            connected = sorted(
                (row for row in self.players.values() if row.connected),
                key=lambda row: (row.join_order, row.player_id),
            )
            self.host_player_id = connected[0].player_id if connected else ""
            self.epoch += 1
            self.host_migrations += int(bool(self.host_player_id))
        result = {
            "player_id": player.player_id,
            "old_host_player_id": old_host,
            "host_player_id": self.host_player_id,
            "host_migrated": migrated and bool(self.host_player_id),
            "epoch": self.epoch,
            "owned_entities_preserved": sorted(
                entity for entity, owner in self.entity_owners.items() if owner == player.player_id
            ),
        }
        self._record(
            "host_migrated" if result["host_migrated"] else "player_disconnected",
            player.player_id, payload=result,
            changes={
                f"players.{player.player_id}.connected": {"before": True, "after": False},
                "host_player_id": {"before": old_host, "after": self.host_player_id},
            },
        )
        return result

    def assign_owner(self, entity_id: str, player_id: str) -> None:
        entity = str(entity_id or "").strip()
        if not entity:
            raise ValueError("Network ownership requires an entity ID.")
        player = self._player(player_id)
        previous = self.entity_owners.get(entity, "")
        self.entity_owners[entity] = player.player_id
        self._record(
            "ownership_assigned", entity,
            payload={"owner_player_id": player.player_id},
            changes={f"entity_owners.{entity}": {"before": previous, "after": player.player_id}},
        )

    def travel(self, level: str, *, seamless: bool = True) -> dict[str, Any]:
        target = str(level or "").strip()
        if not target:
            raise ValueError("Session travel requires a target level.")
        previous = self.level
        self.level = target
        self.world_revision += 1
        if not seamless:
            self.entity_owners.clear()
        result = {
            "previous_level": previous,
            "level": target,
            "seamless": bool(seamless),
            "world_revision": self.world_revision,
            "ownership": dict(self.entity_owners),
        }
        self._record(
            "seamless_travel" if seamless else "travel", "",
            payload=result,
            changes={
                "level": {"before": previous, "after": target},
                "world_revision": {"before": self.world_revision - 1, "after": self.world_revision},
            },
        )
        return result

    def reconnect_ticket(self, player_id: str) -> str:
        player = self._player(player_id)
        payload = {
            "session_id": self.session_id,
            "player_id": player.player_id,
            "generation": player.reconnect_generation,
        }
        encoded = base64.urlsafe_b64encode(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).decode("ascii").rstrip("=")
        signature = hmac.new(self._secret, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "session_id": self.session_id,
            "max_players": self.max_players,
            "level": self.level,
            "epoch": self.epoch,
            "world_revision": self.world_revision,
            "host_player_id": self.host_player_id,
            "host_migrations": self.host_migrations,
            "players": [
                asdict(player)
                for player in sorted(self.players.values(), key=lambda row: row.join_order)
            ],
            "entity_owners": dict(sorted(self.entity_owners.items())),
        }

    @classmethod
    def restore(
        cls, snapshot: Mapping[str, Any], *, session_secret: bytes,
        temporal_recorder: TemporalDebugRecorder | None = None,
        correlation_id: str = "",
    ) -> "MultiplayerSession":
        if str(snapshot.get("schema") or "") != SCHEMA:
            raise ValueError("Unsupported multiplayer session snapshot schema.")
        session = cls(
            str(snapshot.get("session_id") or ""),
            session_secret=session_secret,
            max_players=int(snapshot.get("max_players") or 8),
            level=str(snapshot.get("level") or "DefaultLevel"),
            temporal_recorder=temporal_recorder,
            correlation_id=correlation_id,
        )
        session.epoch = max(1, int(snapshot.get("epoch") or 1))
        session.world_revision = max(0, int(snapshot.get("world_revision") or 0))
        session.host_player_id = str(snapshot.get("host_player_id") or "")
        session.host_migrations = max(0, int(snapshot.get("host_migrations") or 0))
        for row in snapshot.get("players") or ():
            if not isinstance(row, Mapping):
                continue
            player = SessionPlayer(
                player_id=str(row.get("player_id") or ""),
                display_name=str(row.get("display_name") or row.get("player_id") or ""),
                join_order=int(row.get("join_order") or 0),
                connected=bool(row.get("connected")),
                reconnect_generation=max(0, int(row.get("reconnect_generation") or 0)),
            )
            if player.player_id:
                session.players[player.player_id] = player
        session.entity_owners = {
            str(entity): str(owner)
            for entity, owner in dict(snapshot.get("entity_owners") or {}).items()
            if str(owner) in session.players
        }
        if session.host_player_id and session.host_player_id not in session.players:
            raise ValueError("Session snapshot host is not present in the player roster.")
        session._record("session_restored", "", payload={"source_schema": SCHEMA})
        return session

    def _record(
        self, event_type: str, entity_id: str, *,
        payload: Mapping[str, Any] | None = None,
        changes: Mapping[str, Any] | None = None,
    ) -> None:
        if self.temporal_recorder is None:
            return
        self._debug_frame += 1
        self.temporal_recorder.record(
            timeline_id=self.timeline_id,
            frame=self._debug_frame,
            subsystem="network",
            event_type=event_type,
            name=self.session_id,
            entity_id=entity_id,
            correlation_id=self.correlation_id,
            payload=payload,
            changes=changes,
        )
        self.temporal_recorder.checkpoint(self._debug_frame, self.snapshot(), timeline_id=self.timeline_id)

    def _verify_reconnect_ticket(self, player_id: str, ticket: str) -> None:
        try:
            encoded, supplied_signature = str(ticket or "").rsplit(".", 1)
            expected_signature = hmac.new(
                self._secret, encoded.encode("ascii"), hashlib.sha256,
            ).hexdigest()
            if not hmac.compare_digest(supplied_signature, expected_signature):
                raise ValueError("signature")
            padding = "=" * (-len(encoded) % 4)
            payload = json.loads(base64.urlsafe_b64decode(encoded + padding).decode("utf-8"))
        except Exception as exc:
            raise ValueError("Reconnect ticket is invalid or has been modified.") from exc
        player = self._player(player_id)
        if (
            str(payload.get("session_id") or "") != self.session_id
            or str(payload.get("player_id") or "") != player.player_id
            or int(payload.get("generation") or 0) != player.reconnect_generation
        ):
            raise ValueError("Reconnect ticket does not match the current player generation.")

    def _player(self, player_id: str) -> SessionPlayer:
        key = str(player_id or "").strip()
        player = self.players.get(key)
        if player is None:
            raise KeyError(f"Unknown multiplayer player: {key}")
        return player


__all__ = ["MultiplayerSession", "SCHEMA", "SessionPlayer"]
