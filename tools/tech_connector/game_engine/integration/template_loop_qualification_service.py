"""Exercise saved starter projects through the native player, without injecting game state.

Run as python -m tech_connector.game_engine.integration.template_loop_qualification_service.
Replays start from the compiled saved level for each checkpoint. A failed step stops
the run and retains the recording and the native observation that failed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from ..assets.editor_python_api import open_editor_api
from ..authoring.game_template_service import GameTemplateService, available_game_templates
from ..authoring.playable_level_service import run_native_replay
from ..runtime.player_renderer import DEFAULT_RENDERER, PLAYER_RENDERERS, PREVIEW_DEVICE, player_renderer, preview_adapter
from ..runtime.tc_player_build_service import compile_tcscene_for_runtime
from .template_driving_checks import play_special_loop


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _position(state, name="Player"):
    return next(item["position"] for item in state["entities"] if item["name"] == name)


def _present(state, name):
    return any(item["name"] == name for item in state["entities"])


def _events(state, *events):
    return all(event in state["events"] for event in events)


def _samples(state, name="Player"):
    actor = next(row["id"] for row in state["entities"] if row["name"] == name)
    return next(t["samples"] for t in state["replay"]["tracks"] if t["id"] == actor)


def _recording(text):
    """Expand short input rows by padding only the optional trailing zero columns."""
    rows = []
    for row in text.split(";"):
        tokens = row.split()
        if not tokens:
            continue
        for i in range(5):
            try:
                float(tokens[i])
            except (IndexError, ValueError):
                tokens[i:i] = ["0"] * (5 - i)
                break
        rows.append(" ".join(tokens))
    return rows


def _observe(player, manifest, work, inputs, *, renderer=None, render_evidence=None):
    frames = sum(int(s.split()[0]) for s in inputs)
    receipt = run_native_replay(player, manifest, work, inputs, frames,
                                trace_events=True, level_asset_id="", qualification=True,
                                renderer=renderer, render_evidence=render_evidence)
    state = receipt["state"]
    if not state.get("replay", {}).get("complete"):
        raise RuntimeError("Incomplete native tracking data")
    counts = state["replay"].get("event_counts", [])
    if (len(counts) != frames + 1 or counts[-1] != len(receipt["events"])
            or any(current < previous for previous, current in zip(counts, counts[1:]))):
        raise RuntimeError("Incomplete event delivery during native replay")
    state["events"] = receipt["events"]
    return state


def _checkpoints(player, manifest, work, evidence, results, *, renderer=None):
    inputs = []

    def check(label, rows, probe):
        inputs.extend(rows)
        path = evidence / label
        path.with_suffix(".txt").write_text("\n".join(inputs) + "\n", encoding="ascii")
        options = {"renderer": renderer, "render_evidence": path.with_suffix(".render")} if renderer else {}
        state = _observe(player, manifest, work, inputs, **options)
        with gzip.open(path.with_suffix(".json.gz"), "wt", encoding="utf-8") as stream:
            json.dump(state, stream, separators=(",", ":"), allow_nan=False)
        if not probe(state):
            raise AssertionError(f"Native gameplay check failed at {path}")
        results.append({"check": label, "frame": state["frame"]})

    return check


def _blank(player, manifest, project, level, work, evidence, check, *, renderer=None):
    from PIL import Image, ImageChops

    def render(path, name):
        bmp = work / (name + ".bmp")
        backend = renderer or DEFAULT_RENDERER
        result = subprocess.run([str(player), "--scene", str(path), "--preview-frame", str(bmp),
                        "--screenshot-frame", "12", "--renderer", backend, "--require-renderer"],
                       cwd=work, capture_output=True, check=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = result.stdout.decode("utf-8", errors="replace").splitlines()
        preview_adapter(next((line for line in lines if line.startswith(PREVIEW_DEVICE)), ""), backend)
        with Image.open(bmp) as frame:
            rgb = frame.convert("RGB")
            rgb.save(evidence / (name + ".png"))
            return rgb

    before = render(manifest, "empty")
    editor = open_editor_api(project)
    name = "PracticeBlock"
    editor.create_level_actor(level, "cube", name=name, location=(0, 1, 2), scale=(2, 2, 2))
    saved = editor.database.asset(level).source_path
    digest = _hash(saved)
    compiled = compile_tcscene_for_runtime(saved, work / "saved.tcruntime")
    if compiled.warnings:
        raise RuntimeError(compiled.warnings)
    after = render(compiled.runtime_manifest, "authored")
    # A visible object changes a substantial area near the camera's aim point.
    histogram = ImageChops.difference(before, after).convert("L").histogram()
    if sum(histogram[12:]) < 2000:
        raise AssertionError("Saved actor was not visible in play")
    verify = _checkpoints(player, compiled.runtime_manifest, work, evidence, check, renderer=renderer)
    verify("saved_actor", ["60 0 0 0 0"], lambda s: _position(s, name) == [0, 1, 2])
    reopened = open_editor_api(project)
    if _hash(saved) != digest or not any(a.get("name") == name for a in reopened.level_actors(level)):
        raise AssertionError("Returning to editing lost the saved actor")
    check.append({"check": "visible_after_save_and_reopen", "changed_pixels": sum(histogram[12:])})


def _training(check):
    check("equip_sword", _recording("35 1 1 sprint;1 0 0 0 1"), lambda s: (
        _events(s, "ItemPickedUp:Player:training_sword", "ItemEquipped:Player:training_sword")
        and not _present(s, "TrainingSwordPickup") and s["variables"]["Player.equipped_item"] > 0))
    check("defeat", _recording("65 0 1 sprint;" + "5 attack;17;" * 9), lambda s: (
        _events(s, "SwordHit:TrainingEnemy", "EnemyDefeated:TrainingEnemy")
        and s["variables"]["TrainingEnemy.health"] <= 0 and not _present(s, "TrainingEnemy")))
    check("enemy_back", ["210 0 0 0 0"], lambda s: _respawned(s, "TrainingEnemy"))
    check("player_back", ["850 0 0 0 0"], _player_returned)


def _respawned(state, name):
    return (_events(state, "EnemyRespawned:" + name) and _present(state, name)
            and state["variables"][name + ".health"] > 0)


def _player_returned(state):
    v = state["variables"]
    return (_events(state, "PlayerDefeated:Player", "PlayerRespawned:Player")
            and v["Player.deaths"] >= 1 and v["Player.health"] > 0 and v["Player.alive"] == 1)


def _combat(check):
    check("lock_dodge_combo", _recording("1 target_lock;4 dodge;" +
          "9 0 1 0 0 sprint attack;15 0 1 sprint;" * 12), lambda s: (
        _events(s, "TargetLocked:CombatEnemy", "CombatDodge:Player", "CombatKilled:Player:CombatEnemy")
        and sum(e.startswith("CombatHit:Player:CombatEnemy:") for e in s["events"]) >= 2
        and s["variables"]["CombatEnemy.health"] <= 0 and not _present(s, "CombatEnemy")))
    check("combatant_returns", ["240 0 0 0 0"], lambda s: _respawned(s, "CombatEnemy"))


def _arena(check):
    check("one_kill", _recording("2 attack;10;" * 5), lambda s: (
        s["events"].count("CombatKilled:Player:ArenaEnemy") == 1
        and s["variables"]["Player.score"] == 100 and not _present(s, "ArenaEnemy")))
    check("launcher", _recording("125 -1 .42 sprint;28 0 1 sprint"), lambda s: (
        _events(s, "WeaponAcquired:Player:heavy_launcher")
        and s["variables"]["Player.weapon_count"] >= 2 and not _present(s, "HeavyLauncherPickup")
        and _respawned(s, "ArenaEnemy")))
    check("time_limit", ["17792 0 0 0 0"], lambda s: (
        _events(s, "MatchEnded:Player:time_limit", "PlayerRespawned:Player")
        and s["variables"]["Player.match_over"] == 1 and s["variables"]["Player.score"] > 0))
    check("fresh_match", ["310 0 0 0 0"], lambda s: (
        _events(s, "MatchRestarted:Player") and s["variables"]["Player.score"] == 0
        and s["variables"]["Player.match_over"] == 0 and s["variables"]["Player.match_remaining"] > 290))


def _versus(check):
    check("approach_guard", _recording("85 1;80 guard"), lambda s: (
        _position(s)[0] > -3 and 0 < s["variables"]["Player.health"] < 100
        and _events(s, "FightingHit:Opponent:Player", "FightingGuard:Player")))
    check("best_of_three", _recording("3 1 0 0 0 attack;15 1;" * 45), lambda s: (
        _events(s, "FightingRoundStarted", "FightingMatchWon:Player")
        and s["events"].count("FightingRoundWon:Player") == 2
        and s["variables"]["Player.rounds"] == 2 and s["variables"]["Opponent.health"] <= 0))


def _escape(check):
    check("flashlight_off", ["4 0 0 0 0 flashlight"], lambda s: s["variables"]["PlayerFlashlight.enabled"] == 0)
    check("escape", _recording("2;196 0 1 sprint flashlight;55"), lambda s: (
        s["variables"]["PlayerFlashlight.enabled"] == 1 and s["variables"]["AutomaticDoor.open_fraction"] == 1
        and _position(s, "AutomaticDoor")[1] >= 4.49 and _position(s)[2] > _position(s, "AutomaticDoor")[2]
        and s["variables"]["Player.health"] > 0 and s["variables"]["Player.stamina"] < 100))
    check("caught_and_restored", ["470 0 0 0 0"], _player_returned)


def _navigate(check):
    # The navmesh projects a blocked click onto the nearest walkable cell.
    # Subsequent cursor offsets are relative to the player's current position.
    check("blocked_destination", _recording("1 attack aim_x=.22;65"), lambda s: (
        _events(s, "NavigationArrived:Player") and s["variables"]["Player.reached_move_target"] == 1
        and 1.8 < _position(s)[0] < 2.7 and all(p[0] < 2.7 for p in _samples(s))))
    check("detour", _recording("1 attack aim_x=.6;210"), lambda s: (
        s["events"].count("NavigationArrived:Player") == 2 and s["variables"]["Player.reached_move_target"] == 1
        and all(abs(p[2]) > 3 for p in _samples(s) if 3 <= p[0] <= 5)
        and max(abs(p[2]) for p in _samples(s)) > 3
        and abs(_position(s)[0] - _samples(s)[66][0] - 10.8) < .35))
    check("second_order", _recording("1 attack aim_y=.32;120"), lambda s: (
        s["events"].count("NavigationArrived:Player") == 3
        and abs(_position(s)[2] - _samples(s)[277][2] - 5.76) < .35))


def _squad(check):
    check("select_and_assign", _recording(
        "2 attack aim_x=-.35 aim_y=-.3;1;1 attack aim_x=.4 aim_y=.3;1;1 group=1 assign;1"), lambda s: (
        s["variables"]["Player.control_group_1_count"] == 4
        and s["variables"]["Squad.reached_command_target"] == 0))
    check("command", _recording("2 secondary aim_x=.68;330"), lambda s: (
        s["variables"]["Squad.reached_command_target"] == 1
        and sum(e.startswith("NavigationArrived:StrategyUnit") for e in s["events"]) == 4
        and all(_position(s, "StrategyUnit" + suffix)[0] > 10 for suffix in ("", "2", "3", "4"))))
    check("recall", _recording("1 attack aim_x=-1;1;1 group=1"), lambda s: (
        s["variables"]["Player.selected_unit_count"] == 4))


def _twin_stick(check):
    check("aim_while_retreating", _recording(
        "20 0 -.4 attack aim_x=.95 aim_y=1;100 attack aim_x=.95 aim_y=1"), lambda s: (
        _events(s, "EnemyHit:TwinStickEnemy", "EnemyDefeated:TwinStickEnemy")
        and _position(s)[2] < -.05 and s["variables"]["TwinStickEnemy.health"] <= 0
        and not _present(s, "TwinStickEnemy")))
    check("enemy_returns", ["210 0 0 0 0"], lambda s: _respawned(s, "TwinStickEnemy"))
    check("player_returns", ["600 0 0 0 0"], _player_returned)


def _start_and_finish(player, project, receipt, evidence, *, renderer=None):
    """Verify one freshly generated project. Unqualified devices remain labelled."""
    key = receipt["template_id"] + "/" + receipt["variant_id"]
    desktop_xr = key in {"virtual_reality/standard", "handheld_ar/standard"}
    validation = receipt["validation"]
    issues = [issue for issue in validation["issues"] if issue["severity"] == "error"]
    if not receipt["ready_to_play"] or issues:
        if not (desktop_xr and issues and all(i["code"] == "template_native_runtime_pending" for i in issues)):
            raise RuntimeError(f"{key} is not ready for play: {issues}")
    manifest = Path(validation["runtime_compile"]["runtime_manifest"])
    checks = []
    evidence.mkdir(exist_ok=True, parents=True)
    result = {"template": key, "desktop_fallback": desktop_xr, "player": _hash(player),
              "manifest": _hash(manifest), "checks": checks, "passed": False}
    if renderer:
        result["renderer"] = renderer
    report = evidence / "result.json"
    try:
        with tempfile.TemporaryDirectory(prefix="tc_template_run_") as scratch:
            work = Path(scratch)
            check = _checkpoints(player, manifest, work, evidence, checks, renderer=renderer)
            if key == "blank/none":
                _blank(player, manifest, project, receipt["level_asset_id"], work, evidence, checks,
                       renderer=renderer)
            elif desktop_xr or key.startswith("vehicle/"):
                play_special_loop(key, check)
            else:
                routes = {
                    "playable_sandbox/standard": _training,
                    "first_person/none": _training,
                    "third_person/combat": _combat,
                    "first_person/arena_shooter": _arena,
                    "first_person/survival_horror": _escape,
                    "fighting/versus": _versus,
                    "top_down/none": _navigate,
                    "top_down/strategy": _squad,
                    "top_down/twin_stick": _twin_stick,
                    "third_person/none": _adventure,
                    "third_person/platforming": _ascent,
                    "third_person/side_scroller": _switch,
                    "side_scroller/platformer": _coins,
                    "pixel_platformer/8bit": _coins,
                }
                routes[key](check)
                if routes[key] in (_switch, _coins):
                    _drop_from_ledge(_checkpoints(player, manifest, work, evidence, checks, renderer=renderer),
                                     has_switch=routes[key] is _switch)
                if key == "third_person/platforming":
                    wall = _checkpoints(player, manifest, work, evidence, checks, renderer=renderer)
                    wall("wall_jump", _recording(
                        "60 .9 1 sprint;2 .9 1 1 0 sprint;6 .9 1 sprint;4 .9 1 1 0 sprint"), lambda s: (
                        _events(s, "CharacterJump:Player", "CharacterWallJump:Player")
                        and _position(s)[1] > .3 and _position(s)[2] < _samples(s)[68][2] - .20))
            if not checks or result["player"] != _hash(player) or result["manifest"] != _hash(manifest):
                raise RuntimeError("No observations or tested inputs changed during replay")
            result["passed"] = True
    except Exception as exc:
        result["failure"] = str(exc)
        raise
    finally:
        report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def playtest_templates(player: Path, output: Path, templates=(), *, renderer=None):
    """Create isolated projects and play their advertised loops, stopping on the first discrepancy."""
    if renderer is not None:
        renderer = player_renderer(renderer)
    player = player.resolve(strict=True)
    catalog = {r["qualified_id"]: r for r in available_game_templates()}
    results = []
    for key in templates or catalog:
        recipe = catalog[key]
        with tempfile.TemporaryDirectory(prefix="tc_starter_") as temp:
            root = Path(temp)
            editor = open_editor_api(root)
            receipt = GameTemplateService(root, editor.database).create_project(
                project_name=key.replace("/", "_"), template_id=recipe["template_id"],
                variant_id=recipe["variant_id"])
            results.append(_start_and_finish(player, root, receipt.to_dict(), output / key.replace("/", "_"),
                                             renderer=renderer))
    return results


def _adventure(check):
    check("trail_and_summit", _recording(
        "75 -1 .8 sprint;30 -1 .8 1 0 sprint;50;32 .88 1 1 0 sprint;39 .88 1 sprint;20;"
        "30 1 -.2 1 0 sprint;80;25 1 -.55 1 0 sprint;45;38 1 -.54 1 0 sprint;45;44 1 .71 1 0 sprint;60"),
        lambda s: (_collected(s, "TrailBeacon") and _position(s)[1] >= 2.6))
    # Jump the courtyard wall from the summit, then run beyond the outer floor.
    _fall_and_recover(check, "42 1 0 sprint;65 1 0 1 0 sprint;140 1 0 sprint;690 0 1 sprint")


def _collected(s, name):
    v = s["variables"]
    return v["Player.objective_complete"] == 1 and v["Player.pickups_collected"] == 5 and all(
        not _present(s, f"{name}{i}") and s["events"].count(f"PickupCollected:{name}{i}") == 1
        for i in range(1, 6))


def _fall_and_recover(check, exit_route="600 1 0 sprint"):
    def restored(state):
        path = _samples(state)
        falls = [i for i, p in enumerate(path) if p[1] < -4]
        return (_events(state, "CharacterReset:Player") and bool(falls)
                and any(abs(p[0]) + abs(p[2]) < .25 and abs(p[1]) < .15 for p in path[falls[0]:]))
    check("fall_and_recover", _recording(exit_route), restored)


def _ascent(check):
    check("summit", _recording(
        "44 .75 1 sprint;33 .75 1 1 0 sprint;60;26 1 .7 1 0 sprint;45;3 1 .2 1 0 sprint dash;"
        "90;24 1 .55 sprint;28"), lambda s: (
        s["variables"]["Player.reached_route_goal"] == 1 and _position(s)[1] > 3.8
        and _events(s, "CharacterJump:Player", "CharacterDash:Player")))
    _fall_and_recover(check, "680 0 1 sprint")


def _reach_ledge(has_switch):
    if has_switch:
        return "20 1 0 0 1 sprint;" + "3 attack;20;" * 6 + "28 1 0 1 0 sprint;45;"
    return ("4 1 0 0 1 sprint;12 1 0 1 1 sprint;3 1 0 0 0 sprint dash;43 1 0 sprint;20;" +
            "3 attack;20;" * 6)


def _drop_from_ledge(check, *, has_switch):
    approach = _reach_ledge(has_switch) + (
        "42 1 0 1 0 sprint;33;" if has_switch else "48 1 0 1 0 sprint;30;")

    def landed_below(state):
        ledge = next(e["id"] for e in state["entities"] if e["name"] == "DropPlatform")
        samples = _samples(state)
        start, end = samples[-68], samples[-1]
        return (start[-1] == ledge and abs(start[1] - 2.4) < .02
                and _events(state, "PlatformDropThrough:Player")
                and abs(start[0] - end[0]) < .1 and end[-1] not in (0, ledge)
                and abs(end[1]) < .02 and state["variables"]["Player.drop_through_seconds"] == 0)

    check("land_below_ledge", _recording(approach + "2 drop_through;65"), landed_below)


def _switch(check):
    check("switch_and_cross", _recording(
        _reach_ledge(True) + "54 1 0 1 0 sprint;21;85 1 0 sprint;32"),
        lambda s: _collected(s, "Coin") and s["variables"]["Player.route_complete"] == 1
        and s["variables"]["InteractionSwitch.active"] == 1 and _position(s)[0] > 10)
    _fall_and_recover(check)


def _coins(check):
    check("coin_route", _recording(
        _reach_ledge(False) + "48 1 0 1 0 sprint;30;115 1 0 sprint;10"), lambda s: (
        _events(s, "CharacterDash:Player", "CharacterJump:Player", "EnemyDefeated:TrainingEnemy")
        and _collected(s, "Coin") and _position(s)[0] >= 11 and abs(_position(s)[2]) < .1))
    _fall_and_recover(check)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--renderer", choices=tuple(PLAYER_RENDERERS),
                        help="Render every checkpoint on this GPU backend and retain review frames alongside the logs.")
    parser.add_argument("templates", nargs="*")
    args = parser.parse_args()
    print(json.dumps(playtest_templates(args.player, args.output, args.templates, renderer=args.renderer), indent=2))
