"""Upgrade existing Fighting Versus assets to independent local-player controls."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import shutil
import sys

from tech_connector.game_engine.authoring.game_template_service import _input_properties, resolve_game_template
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene, save_federated_scene


_PLAYER2_BINDINGS = {
    "player2_move_left": "J", "player2_move_right": "L", "player2_jump": "I",
    "player2_attack": "U", "player2_guard": "O", "player2_throw": "P",
}
_PLAYER2_ACTIONS = (
    "Player2Move", "Player2Jump", "Player2Attack", "Player2Guard", "Player2Throw",
)


def migrate_project(project_root: str | Path) -> dict[str, object]:
    root = Path(project_root).expanduser().resolve()
    levels = root / "Assets" / "Levels"
    backup_root = root / ".tech_connector" / "backups"
    backup_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    changed: list[dict[str, str]] = []
    recipe = resolve_game_template("fighting", "versus")

    for level in sorted(levels.glob("*.tcscene")):
        document, blobs = load_federated_scene(level)
        world = dict(document.metadata.get("runtime_world") or {})
        contract = dict(world.get("template_contract") or {})
        if contract.get("template_id") != "fighting" or contract.get("variant_id") != "versus":
            continue
        prefix = level.stem.removeprefix("L_").removesuffix("_Default")
        input_asset = root / "Assets" / "Input" / f"IM_{prefix}.input.tcasset"
        level_backup = backup_root / f"{level.stem}.before_local_multiplayer_{timestamp}.tcscene"
        shutil.copy2(level, level_backup)

        bindings = dict(world.get("input_bindings") or {})
        bindings.update(_PLAYER2_BINDINGS)
        world["input_bindings"] = bindings
        world["hud_text"] = (
            "Fighting — P1: A/D, Space, mouse attack, Shift guard, E throw · "
            "P2: J/L, I jump, U attack, O guard, P throw · gamepads 1 and 2"
        )
        world["local_multiplayer"] = {
            "enabled": True, "maximum_players": 2,
            "join_policy": "player_2_input_or_second_gamepad",
            "opponent_mode_before_join": "ai",
            "players": [
                {"slot": 0, "entity": "Player", "gamepad_index": 0},
                {"slot": 1, "entity": "Opponent", "gamepad_index": 1},
            ],
        }
        contract["required_actions"] = list(dict.fromkeys([
            *(contract.get("required_actions") or ()), *_PLAYER2_ACTIONS,
        ]))
        world["template_contract"] = contract
        document.metadata["runtime_world"] = world
        document.metadata.setdefault("template_source", {
            "schema": "tech_connector.game_template_catalog.v1", "catalog_version": 1,
            "template_id": "fighting", "variant_id": "versus",
        })
        save_federated_scene(level, document, blobs=blobs)

        input_backup = ""
        if input_asset.is_file():
            backup = backup_root / f"{input_asset.name}.before_local_multiplayer_{timestamp}"
            shutil.copy2(input_asset, backup)
            payload = json.loads(input_asset.read_text(encoding="utf-8"))
            payload["properties"] = _input_properties(recipe)
            temporary = input_asset.with_suffix(input_asset.suffix + ".tmp")
            temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            temporary.replace(input_asset)
            input_backup = str(backup)
        changed.append({
            "level": str(level), "level_backup": str(level_backup),
            "input_asset": str(input_asset) if input_asset.is_file() else "",
            "input_backup": input_backup,
        })
    return {"status": "passed", "project_root": str(root), "changed": changed}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: migrate_fighting_local_multiplayer.py <project-root>")
    print(json.dumps(migrate_project(sys.argv[1]), indent=2))
