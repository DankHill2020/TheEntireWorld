"""Deterministic two-player fighting rollback and late-input replay."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
from typing import Any

from .tc_temporal_debug_service import TemporalDebugRecorder


@dataclass(frozen=True)
class FighterInput:
    move: int = 0
    attack: bool = False
    guard: bool = False
    throw: bool = False

    def normalized(self) -> "FighterInput":
        return replace(self, move=max(-1, min(1, int(self.move))))


@dataclass(frozen=True)
class FighterState:
    position: float
    health: int = 100
    meter: int = 0
    hitstun_frames: int = 0


@dataclass(frozen=True)
class FightingFrame:
    frame: int
    player_one: FighterState
    player_two: FighterState
    round_frames_remaining: int


def initial_fighting_frame(*, round_frames: int = 60 * 99) -> FightingFrame:
    return FightingFrame(
        frame=0,
        player_one=FighterState(position=-1.5),
        player_two=FighterState(position=1.5),
        round_frames_remaining=max(1, int(round_frames)),
    )


def _advance_fighter(state: FighterState, controls: FighterInput) -> FighterState:
    if state.hitstun_frames > 0:
        return replace(state, hitstun_frames=state.hitstun_frames - 1)
    return replace(
        state,
        position=max(-6.0, min(6.0, state.position + controls.normalized().move * 0.09)),
    )


def _apply_hit(
    attacker: FighterState,
    defender: FighterState,
    attacker_input: FighterInput,
    defender_input: FighterInput,
) -> tuple[FighterState, FighterState]:
    distance = abs(attacker.position - defender.position)
    damage = 0
    hitstun = 0
    if attacker_input.throw and distance <= 0.7:
        damage, hitstun = 12, 14
    elif attacker_input.attack and distance <= 1.45:
        damage, hitstun = (2, 3) if defender_input.guard else (8, 9)
    if damage <= 0:
        return attacker, defender
    return (
        replace(attacker, meter=min(100, attacker.meter + damage)),
        replace(
            defender,
            health=max(0, defender.health - damage),
            hitstun_frames=max(defender.hitstun_frames, hitstun),
        ),
    )


def simulate_fighting_frame(
    previous: FightingFrame,
    player_one_input: FighterInput,
    player_two_input: FighterInput,
) -> FightingFrame:
    """Advance one deterministic frame from two independent control streams."""

    first_input = player_one_input.normalized()
    second_input = player_two_input.normalized()
    first = _advance_fighter(previous.player_one, first_input)
    second = _advance_fighter(previous.player_two, second_input)

    # Resolve both attacks from the same pre-hit state so simultaneous trades
    # are deterministic and independent of player iteration order.
    first_after_attack, second_after_defense = _apply_hit(
        first, second, first_input, second_input,
    )
    second_after_attack, first_after_defense = _apply_hit(
        second, first, second_input, first_input,
    )
    first = replace(
        first_after_defense,
        meter=first_after_attack.meter,
    )
    second = replace(
        second_after_defense,
        meter=second_after_attack.meter,
    )
    return FightingFrame(
        frame=previous.frame + 1,
        player_one=first,
        player_two=second,
        round_frames_remaining=max(0, previous.round_frames_remaining - 1),
    )


def fighting_frame_hash(frame: FightingFrame) -> str:
    payload = json.dumps(asdict(frame), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FightingRollbackSession:
    """Retain bounded snapshots and replay after authoritative late input."""

    def __init__(
        self, initial: FightingFrame | None = None, *, history_frames: int = 360,
        temporal_recorder: TemporalDebugRecorder | None = None,
        correlation_id: str = "",
    ) -> None:
        self.state = initial or initial_fighting_frame()
        self.history_frames = max(8, int(history_frames))
        self._states: dict[int, FightingFrame] = {self.state.frame: self.state}
        self._inputs: dict[int, tuple[FighterInput, FighterInput]] = {}
        self.corrections = 0
        self.replayed_frames = 0
        self.temporal_recorder = temporal_recorder
        self.timeline_id = TemporalDebugRecorder.new_timeline()
        self.correlation_id = str(correlation_id or "fighting_rollback")
        if self.temporal_recorder is not None:
            self.temporal_recorder.checkpoint(self.state.frame, asdict(self.state), timeline_id=self.timeline_id)

    def advance(self, player_one: FighterInput, player_two: FighterInput) -> FightingFrame:
        previous = self.state
        next_frame = self.state.frame + 1
        controls = (player_one.normalized(), player_two.normalized())
        self._inputs[next_frame] = controls
        self.state = simulate_fighting_frame(self.state, *controls)
        self._states[next_frame] = self.state
        self._trim_history()
        if self.temporal_recorder is not None:
            self.temporal_recorder.record(
                timeline_id=self.timeline_id,
                frame=next_frame,
                subsystem="network",
                event_type="fighting_frame",
                name="rollback_simulation",
                correlation_id=self.correlation_id,
                payload={
                    "player_one_input": asdict(controls[0]),
                    "player_two_input": asdict(controls[1]),
                    "state_hash": fighting_frame_hash(self.state),
                },
                changes={
                    "player_one.health": {"before": previous.player_one.health, "after": self.state.player_one.health},
                    "player_two.health": {"before": previous.player_two.health, "after": self.state.player_two.health},
                    "player_one.position": {"before": previous.player_one.position, "after": self.state.player_one.position},
                    "player_two.position": {"before": previous.player_two.position, "after": self.state.player_two.position},
                },
            )
            self.temporal_recorder.checkpoint(next_frame, asdict(self.state), timeline_id=self.timeline_id)
        return self.state

    def correct_input(self, frame: int, player: int, controls: FighterInput) -> dict[str, Any]:
        target = int(frame)
        if target not in self._inputs:
            raise KeyError(f"Fighting input frame is outside the rollback window: {target}")
        if int(player) not in {1, 2}:
            raise ValueError("Fighting rollback player must be 1 or 2.")
        existing = self._inputs[target]
        replacement = controls.normalized()
        index = int(player) - 1
        if existing[index] == replacement:
            return {"corrected": False, "from_frame": target, "replayed_frames": 0}
        self._inputs[target] = (
            replacement if index == 0 else existing[0],
            replacement if index == 1 else existing[1],
        )
        final_frame = self.state.frame
        base = self._states.get(target - 1)
        if base is None:
            raise KeyError(f"Fighting rollback base frame is unavailable: {target - 1}")
        self.state = base
        for replay_frame in range(target, final_frame + 1):
            self.state = simulate_fighting_frame(self.state, *self._inputs[replay_frame])
            self._states[replay_frame] = self.state
        replayed = final_frame - target + 1
        self.corrections += 1
        self.replayed_frames += replayed
        if self.temporal_recorder is not None:
            self.temporal_recorder.record(
                timeline_id=self.timeline_id,
                frame=final_frame,
                subsystem="network",
                event_type="rollback_correction",
                name="late_input_replay",
                entity_id=f"Player{player}",
                correlation_id=self.correlation_id,
                payload={
                    "corrected": True,
                    "from_frame": target,
                    "replayed_frames": replayed,
                    "corrected_input": asdict(replacement),
                    "state_hash": fighting_frame_hash(self.state),
                },
            )
            self.temporal_recorder.checkpoint(final_frame, asdict(self.state), timeline_id=self.timeline_id)
        return {"corrected": True, "from_frame": target, "replayed_frames": replayed}

    def _trim_history(self) -> None:
        oldest_input = self.state.frame - self.history_frames + 1
        for frame in [value for value in self._inputs if value < oldest_input]:
            self._inputs.pop(frame, None)
        oldest_state = max(0, oldest_input - 1)
        for frame in [value for value in self._states if value < oldest_state]:
            self._states.pop(frame, None)


__all__ = [
    "FighterInput",
    "FighterState",
    "FightingFrame",
    "FightingRollbackSession",
    "fighting_frame_hash",
    "initial_fighting_frame",
    "simulate_fighting_frame",
]
