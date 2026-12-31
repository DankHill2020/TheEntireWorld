"""Blackboard schema authoring helpers for Unreal Editor."""

from __future__ import annotations

import json


SUPPORTED_KEY_TYPES = {
    "bool": "Bool",
    "class": "Class",
    "enum": "Enum",
    "float": "Float",
    "int": "Int",
    "name": "Name",
    "object": "Object",
    "rotator": "Rotator",
    "string": "String",
    "vector": "Vector",
}


def _load_blackboard(unreal, asset_path):
    asset = unreal.EditorAssetLibrary.load_asset(str(asset_path or ""))
    if asset is None or not isinstance(asset, unreal.BlackboardData):
        raise ValueError("Blackboard Data asset not found: " + str(asset_path or ""))
    return asset


def inspect_schema(asset_path):
    """
        Inspects Blackboard keys and their reflected types.
    :param asset_path: Unreal Blackboard Data content path
    :return: JSON schema inspection receipt
    """
    import unreal

    asset = _load_blackboard(unreal, asset_path)
    rows = []
    for entry in list(asset.get_editor_property("keys")):
        key_type = entry.get_editor_property("key_type")
        row = {
            "name": str(entry.get_editor_property("entry_name")),
            "description": str(entry.get_editor_property("entry_description")),
            "category": str(entry.get_editor_property("entry_category")),
            "instance_synced": bool(entry.get_editor_property("instance_synced")),
            "type_class": str(key_type.get_class().get_path_name()) if key_type else "",
        }
        if key_type and row["type_class"].rsplit("_", 1)[-1] in {"Object", "Class"}:
            # new_object(UClass) may return a base Python wrapper in UE 5.8;
            # use the exact reflected name rather than a generated alias.
            base_class = key_type.get_editor_property("BaseClass")
            row["base_class"] = str(base_class.get_path_name()) if base_class else ""
        rows.append(row)
    return json.dumps({
        "ok": True,
        "status": "inspected",
        "asset_path": asset_path,
        "key_count": len(rows),
        "keys": rows,
    }, indent=2, default=str)


def set_schema(asset_path, keys, replace_existing=True, save=True):
    """
        Sets a Blackboard schema using reflected key-type subobjects.
    :param asset_path: Unreal Blackboard Data content path
    :param keys: key specifications; object/class keys accept a reflected base_class path
    :param replace_existing: whether to replace all existing keys
    :param save: whether to save the Blackboard package
    :return: JSON authoring and schema readback receipt
    """
    import unreal

    asset = _load_blackboard(unreal, asset_path)
    existing = list(asset.get_editor_property("keys"))
    rows = [] if replace_existing else existing
    names = {
        str(entry.get_editor_property("entry_name")).casefold()
        for entry in rows
    }
    specifications = []
    # Validate every requested key before allocating native subobjects.
    for spec in list(keys or []):
        if not isinstance(spec, dict):
            raise TypeError("Blackboard keys must be dictionaries")
        name = str(spec.get("name") or "").strip()
        if not name:
            raise ValueError("Blackboard key name cannot be blank")
        if name.casefold() in names:
            raise ValueError("Duplicate Blackboard key name: " + name)
        type_name = str(spec.get("type") or "").strip().lower()
        reflected_suffix = SUPPORTED_KEY_TYPES.get(type_name)
        if reflected_suffix is None:
            raise ValueError(
                "Unsupported Blackboard key type. Expected one of: "
                + ", ".join(sorted(SUPPORTED_KEY_TYPES))
            )
        key_class = unreal.load_class(
            None,
            "/Script/AIModule.BlackboardKeyType_" + reflected_suffix,
        )
        if key_class is None:
            raise RuntimeError("Blackboard key class unavailable: " + reflected_suffix)
        base_class = None
        if type_name in {"object", "class"}:
            base_path = str(spec.get("base_class") or "/Script/CoreUObject.Object")
            base_class = unreal.load_class(None, base_path)
            if base_class is None:
                raise ValueError("Blackboard base class was not found: " + base_path)
        elif "base_class" in spec:
            raise ValueError("Only object/class Blackboard keys support base_class")
        specifications.append((name, spec, key_class, base_class))
        names.add(name.casefold())
    if not rows and not specifications:
        raise ValueError("Blackboard schema requires at least one key")
    current = json.loads(inspect_schema(asset_path))
    desired = [
        {"name": name, "description": str(spec.get("description") or ""),
         "category": str(spec.get("category") or "Tech Connector"),
         "instance_synced": bool(spec.get("instance_synced", False)),
         "type_class": "/Script/AIModule.BlackboardKeyType_" + SUPPORTED_KEY_TYPES[str(spec["type"]).strip().lower()],
         **({"base_class": str(base_class.get_path_name())} if base_class else {})}
        for name, spec, key_class, base_class in specifications
    ]
    if replace_existing and current["keys"] == desired:
        saved = bool(unreal.EditorAssetLibrary.save_loaded_asset(asset, True)) if save else False
        return json.dumps({"ok": bool(saved or not save), "status": "already_satisfied",
                           "asset_path": asset_path, "saved": saved, "inspection": current}, indent=2)
    for name, spec, key_class, base_class in specifications:
        key_type = unreal.new_object(
            key_class,
            outer=asset,
        )
        if base_class is not None:
            key_type.set_editor_property("BaseClass", base_class)
        entry = unreal.BlackboardEntry()
        entry.set_editor_property("entry_name", name)
        entry.set_editor_property("entry_description", str(spec.get("description") or ""))
        entry.set_editor_property("entry_category", str(spec.get("category") or "Tech Connector"))
        entry.set_editor_property("instance_synced", bool(spec.get("instance_synced", False)))
        entry.set_editor_property("key_type", key_type)
        rows.append(entry)
    transaction = unreal.ScopedEditorTransaction("Tech Connector Blackboard Schema")
    try:
        asset.modify()
        asset.set_editor_property("keys", rows)
        inspection = json.loads(inspect_schema(asset_path))
        expected_rows = desired if replace_existing else [*current["keys"], *desired]
        if inspection["keys"] != expected_rows:
            raise RuntimeError("Blackboard schema readback differs from the requested keys")
        saved = bool(unreal.EditorAssetLibrary.save_loaded_asset(asset, False)) if save else False
        if save and not saved:
            raise RuntimeError("Blackboard schema could not be saved")
    except Exception:
        asset.set_editor_property("keys", existing)
        transaction.cancel()
        raise
    return json.dumps({
        "ok": bool(inspection.get("key_count") == len(rows) and (saved or not save)),
        "status": "authored_and_saved" if saved else "authored",
        "asset_path": asset_path,
        "saved": saved,
        "inspection": inspection,
    }, indent=2, default=str)
