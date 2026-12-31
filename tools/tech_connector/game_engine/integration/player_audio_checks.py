"""Create a sound cue and check packaged playback, Unicode paths and restart events."""

from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
from typing import Any
import wave
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.scene.federated_scene_service import (
    load_federated_scene,
    save_federated_scene,
)

from .player_build_inputs import (
    _hash,
)


def author_audio_cue(api: TCEditorAPI, level_asset_id: str, run: Path) -> dict[str, Any]:
    """Add overlapping mono and stereo PCM cues to the begin-play graph."""
    source = run / "audio-source" / "AcceptanceTone.wav"
    source.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(source), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(22050)
        frames = 2646
        samples = bytearray()
        for index in range(frames):
            envelope = min(1.0, index / 220.0, (frames - index - 1) / 220.0)
            amplitude = int(2400 * max(0.0, envelope) * math.sin(2.0 * math.pi * 440.0 * index / 22050.0))
            samples.extend(struct.pack("<h", amplitude))
        output.writeframes(samples)
    imported = api.import_asset(source, folder="Assets/Audio", type_id="tc.audio_clip")
    audio = api.database.asset(imported.asset_id)
    stereo_source = run / "audio-source" / "AcceptanceStereo.wav"
    stereo_samples = bytearray()
    stereo_frames = 6615
    for index in range(stereo_frames):
        envelope = min(1.0, index / 220.0, (stereo_frames - index - 1) / 220.0)
        left = int(2000 * max(0.0, envelope) * math.sin(2.0 * math.pi * 330.0 * index / 22050.0))
        right = int(2000 * max(0.0, envelope) * math.sin(2.0 * math.pi * 550.0 * index / 22050.0))
        stereo_samples.extend(struct.pack("<hh", left, right))
    with wave.open(str(stereo_source), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(22050)
        output.writeframes(stereo_samples)
    stereo_imported = api.import_asset(stereo_source, folder="Assets/Audio", type_id="tc.audio_clip")
    stereo_audio = api.database.asset(stereo_imported.asset_id)
    level = api.database.asset(level_asset_id)
    if audio is None or stereo_audio is None or level is None:
        raise RuntimeError("Imported audio or Level is absent from the asset database.")
    document, blobs = load_federated_scene(level.source_path)
    runtime = dict(document.metadata.get("runtime_world") or {})
    runtime.setdefault("begin_play", []).append({
        "node_id": "acceptance_audio", "operation": "audio.play",
        "arguments": [str(audio.source_path)],
    })
    runtime["begin_play"].append({
        "node_id": "acceptance_stereo_audio", "operation": "audio.play",
        "arguments": [str(stereo_audio.source_path)],
    })
    document.metadata["runtime_world"] = runtime
    save_federated_scene(level.source_path, document, blobs=blobs)
    dependencies = list(api.database.dependency_edges(level_asset_id))
    dependencies.append((audio.asset_id, "begin_play_audio"))
    dependencies.append((stereo_audio.asset_id, "begin_play_audio"))
    api.database.register_asset(
        level.source_path, level.asset_type, asset_id=level.asset_id,
        metadata=level.metadata, dependencies=dependencies,
    )
    return {"asset_id": audio.asset_id, "asset_ids": [audio.asset_id, stereo_audio.asset_id],
            "source": str(audio.source_path), "sources": [str(audio.source_path), str(stereo_audio.source_path)],
            "sha256": _hash(audio.source_path), "stereo_sha256": _hash(stereo_audio.source_path),
            "expected_cues": 2,
            "non_silent_samples": sum(samples[index:index + 2] != b"\0\0" for index in range(0, len(samples), 2)) +
            sum(stereo_samples[index:index + 2] != b"\0\0" for index in range(0, len(stereo_samples), 2))}


def check_packaged_audio(profile_path: Path) -> dict[str, Any]:
    events = []
    for line in profile_path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("type") == "audio_event":
            events.append(row)
    submitted = Counter(str(row.get("source") or "") for row in events if row.get("status") == "submitted")
    completed = Counter(str(row.get("source") or "") for row in events if row.get("status") == "completed")
    failed = [row for row in events if row.get("status") not in {"submitted", "completed"}]
    played = bool(submitted) and "" not in submitted and submitted == completed and not failed
    peak_active_voices = max((int(row.get("active_voices", 0)) for row in events), default=0)
    return {"submitted": bool(submitted), "played": played,
            "submitted_count": sum(submitted.values()), "completed_count": sum(completed.values()),
            "failed_events": len(failed), "peak_active_voices": peak_active_voices,
            "overlapping_distinct_cues": played and len(submitted) >= 2 and peak_active_voices >= 2,
            "events": events}


def check_unicode_packaged_audio(package: Path) -> dict[str, Any]:
    """Play a packaged PCM cue through a Unicode asset path on real D3D11/XAudio2."""
    package = package.resolve()
    content = package / "Content"
    manifest = content / "main.tcruntime"
    scene = content / "acceptance-unicode-audio.tcruntime"
    profile = content / "acceptance-unicode-audio-profile.jsonl"
    unicode_asset = content / "Assets" / "acceptance-音声.wav"
    if any(path.exists() for path in (scene, profile, unicode_asset)):
        raise FileExistsError("Unicode audio fixture names are already in use.")
    lines = manifest.read_text(encoding="utf-8").splitlines()
    audio_rows = [(index, line.split("\t")) for index, line in enumerate(lines)
                  if line.startswith("ASSET\t") and len(line.split("\t")) >= 5
                  and line.split("\t")[2] == "audio"]
    if len(audio_rows) < 2:
        raise ValueError("Unicode audio rehearsal requires two packaged PCM cues.")
    begin_play_audio = [parts[6] for line in lines if line.startswith("GRAPH\tbegin\t")
                        if (parts := line.split("\t")) and len(parts) >= 7
                        and parts[3] == "audio.play"]
    selected = next(((index, fields) for index, fields in audio_rows
                     if begin_play_audio and fields[1] == begin_play_audio[0]), None)
    if selected is None:
        raise ValueError("Unicode audio rehearsal requires a packaged begin-play cue.")
    index, fields = selected
    original = content / fields[3]
    if not original.is_file() or _hash(original) != fields[4]:
        raise ValueError("Unicode audio rehearsal source is missing or has a bad receipt.")
    shutil.copy2(original, unicode_asset)
    fields[3] = "Assets/acceptance-音声.wav"
    lines[index] = "\t".join(fields)
    scene.write_text("\n".join(lines) + "\n", encoding="utf-8")
    completed = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--frames", "120",
         "--log", str(profile)],
        cwd=package, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    audio = check_packaged_audio(profile) if profile.is_file() else {"played": False, "events": []}
    submitted_sources = {str(event.get("source", "")) for event in audio["events"]
                         if event.get("status") == "submitted"}
    checks = {
        "asset_receipt_preserved": _hash(unicode_asset) == fields[4],
        "windowed_d3d11_completed": completed.returncode == 0,
        "unicode_source_submitted": any("acceptance-音声.wav" in source for source in submitted_sources),
        "both_cues_played": bool(audio["played"]) and
            audio.get("submitted_count", 0) >= 2 and audio.get("overlapping_distinct_cues", False),
    }
    restart_profile = content / "acceptance-unicode-audio-restart-profile.jsonl"
    if restart_profile.exists():
        raise FileExistsError("Unicode audio restart profile name is already in use.")
    restarted = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(scene),
         "--renderer", "d3d11", "--require-renderer", "--scripted-audio-restart",
         "--frames", "120", "--log", str(restart_profile)],
        cwd=package, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    restart_events = []
    if restart_profile.is_file():
        for line in restart_profile.read_text(encoding="utf-8").splitlines():
            if line.startswith("{"):
                try:
                    restart_events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    restart = assess_audio_restart_events(restart_events)
    replay_index = next((i for i, row in enumerate(restart_events)
                         if row.get("type") == "audio_restart" and row.get("phase") == "replay"), -1)
    checks["unicode_source_survives_output_restart"] = (
        restarted.returncode == 0 and restart["status"] == "passed" and replay_index >= 0 and
        any(row.get("type") == "audio_event" and row.get("status") == "completed" and
            "acceptance-音声.wav" in str(row.get("source", ""))
            for row in restart_events[replay_index + 1:]))
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "scene": str(scene), "scene_sha256": _hash(scene),
            "asset": str(unicode_asset), "asset_sha256": _hash(unicode_asset),
            "profile": str(profile), "audio": audio, "exit_code": completed.returncode,
            "restart_profile": str(restart_profile), "restart": restart,
            "restart_exit_code": restarted.returncode,
            "stdout": completed.stdout[-400:], "stderr": completed.stderr[-400:]}


def assess_audio_restart_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate ordering as well as success of an intentional output restart."""
    requested = next((index for index, row in enumerate(events)
                      if row.get("type") == "audio_restart" and row.get("phase") == "requested"), -1)
    replay = next((index for index, row in enumerate(events)
                   if row.get("type") == "audio_restart" and row.get("phase") == "replay"), -1)
    failed = [row for row in events[requested + 1:replay]
              if row.get("type") == "audio_event" and row.get("status") == "failed"] if 0 <= requested < replay else []
    completed = [row for row in events[replay + 1:]
                 if row.get("type") == "audio_event" and row.get("status") == "completed"] if replay >= 0 else []
    checks = {
        "active_voices_at_request": requested >= 0 and events[requested].get("succeeded") is True
            and int(events[requested].get("active_voices", 0)) >= 2
            and events[requested].get("muted") is True,
        "active_voices_failed_and_drained": len({row.get("source") for row in failed}) >= 2
            and all(row.get("error") == "XAudio2 output restart requested" and
                    int(row.get("active_voices", -1)) == 0 for row in failed),
        "reinitialized_and_replayed": replay > requested >= 0 and events[replay].get("succeeded") is True
            and int(events[replay].get("active_voices", 0)) == 1
            and events[replay].get("muted") == events[requested].get("muted"),
        "default_endpoint_monitor_registered": replay > requested >= 0 and
            events[requested].get("endpoint_monitoring") is True and
            events[replay].get("endpoint_monitoring") is True,
        "replay_completed": any(row.get("source") in {failed_row.get("source") for failed_row in failed}
                                for row in completed),
        "no_unexpected_audio_failures": replay >= 0 and not any(
            row.get("type") == "audio_event" and row.get("status") == "failed"
            for row in events[replay + 1:]),
    }
    return {"status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "restart_events": [row for row in events if row.get("type") in {"audio_event", "audio_restart"}]}


def check_packaged_audio_restart(package: Path) -> dict[str, Any]:
    """Exercise software-requested XAudio2 teardown/recreation in the D3D11 player."""
    package = package.resolve()
    content = package / "Content"
    profile = content / "audio-output-restart-profile.jsonl"
    profile.unlink(missing_ok=True)
    completed = subprocess.run(
        [str(package / "TCPlayer.exe"), "--scene", str(content / "main.tcruntime"),
         "--renderer", "d3d11", "--require-renderer", "--scripted-audio-restart",
         "--frames", "120", "--log", str(profile)],
        cwd=package, capture_output=True, text=True, timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    events = []
    if profile.is_file():
        for line in profile.read_text(encoding="utf-8").splitlines():
            if line.startswith("{"):
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    result = assess_audio_restart_events(events)
    result["status"] = "passed" if completed.returncode == 0 and result["status"] == "passed" else "blocked"
    result.update({"profile": str(profile), "exit_code": completed.returncode,
                   "stdout": completed.stdout[-400:], "stderr": completed.stderr[-400:]})
    return result
