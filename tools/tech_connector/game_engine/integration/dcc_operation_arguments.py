"""Parse literal arguments, scene names and file paths for Maya and Blender operations."""

from __future__ import annotations

import json
import re
from typing import Any


def _dcc_paths(text):
    paths = []
    # Match Windows paths or Unix paths or Unreal-like package paths
    for match in re.finditer(r"([A-Za-z]:[\\/][^'\"\s]+|/[A-Za-z0-9_/.-]+|['\"][^'\"\s]+\.[A-Za-z0-9]+['\"])", text):
        path = match.group(1).strip("'\"").rstrip(".,;:)").replace("\\", "/")
        if path not in paths:
            paths.append(path)
    return paths


def _absolute_paths(text):
    # Quoted camera names such as "Shot.001" are not file destinations.
    normalized = text.replace("\\", "/")
    pattern = r"""(?P<quote>["'])(?P<quoted>(?:[A-Za-z]:/|/)[^\r\n]*?)(?P=quote)|(?<![\w:/])(?P<plain>(?:[A-Za-z]:/|/)[^\s"']+)"""
    return [m["quoted"] or m["plain"].rstrip(".,;:)") for m in re.finditer(pattern, normalized)]


# Preserve the Blender helper and its public re-export for existing callers.
_blender_render_paths = _absolute_paths


def _blender_still_options(text, paths):
    params = {}
    # File and camera names can themselves contain engine names or dimensions.
    brief = text.replace(chr(92), "/")
    for path in paths:
        brief = brief.replace(path, " ")
    camera = re.search(r"""\bcamera\s+(?:(?:named|called)\s+)?(["'])([^"']+)\1""", brief, re.I)
    if camera:
        params["camera_name"] = camera.group(2)
        brief = brief[:camera.start()] + " " + brief[camera.end():]
    else:
        camera = re.search(r"\bcamera\s+(?:(?:named|called)\s+)?(?!to\b|in\b|with\b|using\b|at\b|from\b|view\b|and\b|or\b)([\w-]+(?:\.[\w-]+)*)(?=\s+(?:to|in|with|using|at|as|into)\b|[,.!?;]|\s*$)", brief, re.I)
        if camera:
            params["camera_name"] = camera.group(1)
            brief = brief[:camera.start()] + " " + brief[camera.end():]
        elif re.search(r"\bcamera\s+(?!(?:to|in|with|using|at|from|view)\b)\w", brief, re.I):
            return None
    if re.search(r"\b(?:viewport|current (?:3d )?view|active (?:3d )?view)\b", brief, re.I) and not re.search(
            r"\b(?:not|avoid|without|instead of|rather than)\s+(?:using\s+)?(?:the\s+)?(?:active |current )?(?:3d )?(?:view|viewport)\b",
            brief, re.I):
        params["use_viewport"] = True
    engines = {"cycles": "CYCLES", "eevee": "BLENDER_EEVEE", "blender_eevee": "BLENDER_EEVEE",
               "workbench": "BLENDER_WORKBENCH", "blender_workbench": "BLENDER_WORKBENCH"}
    positive = re.sub(r"\b(?:not|avoid|without|instead of|rather than)\s+(?:using\s+)?(?:cycles|eevee|workbench)\b",
                      " ", brief, flags=re.I)
    requested = {engines[m] for m in re.findall(r"\b(?:cycles|(?:blender_)?(?:eevee|workbench))\b", positive.lower())}
    if len(requested) == 1:
        params["engine"] = requested.pop()
    dimensions = re.findall(r"\b(\d{1,5})\s*(?:x|×|by)\s*(\d{1,5})\b", brief, re.I)
    if len(dimensions) == 1:
        params["resolution"] = list(map(int, dimensions[0]))
    if (len(requested)>1 or len(dimensions)>1 or len(paths)>1
            or (camera and params.get("use_viewport"))
            or len(re.findall(r"\bcameras?\b",brief,re.I)) + int(bool(camera)) > 1
            or re.search(r"\b(?:cameras|animation|frames|stereo|panorama|turntable)\b",brief,re.I)
            or re.search(r'\bcamera\s+(?:named|called)\b',brief,re.I)):
        return None
    return params


def _strip_quotes(value: str) -> str:
    """
        Strip quotes.
    :param value: value
    :return: result
    """
    return str(value or "").strip().strip("'\"`")


def _split_maya_names(raw: str) -> list[str]:
    """
        Split maya names.
    :param raw: raw
    :return: result
    """
    raw = re.split(
        r"\b(?:so|to verify|to check|if|only if|when|while|because|and report|report|but|then)\b",
        raw or "",
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cleaned = re.sub(r"\b(objects?|nodes?|transforms?|joints?|influences?)\b", "", raw or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:with|without|no)\s+offset\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace(" and ", ",")
    names: list[str] = []
    for token in re.split(r"[,\s]+", cleaned):
        token = _strip_quotes(token)
        if not token:
            continue
        if token.lower() in {
            "maya", "the", "to", "from", "with", "a", "an", "selected",
            "selection", "current", "object", "objects", "mesh", "joint",
            "joints", "influence", "influences", "using", "use", "bind",
            "skin", "smooth", "control", "exists", "existing", "verify", "check", "report",
        }:
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_:|.-]*$", token):
            names.append(token)
    return names


def _extract_maya_plugs(text: str) -> list[str]:
    """
        Extract maya plugs.
    :param text: text
    :return: result
    """
    return re.findall(r"\b[A-Za-z_][A-Za-z0-9_:|.-]*\.[A-Za-z_][A-Za-z0-9_]*\b", text or "")


def _extract_json_tail(text: str) -> dict[str, Any]:
    """
        Extract json tail.
    :param text: text
    :return: result
    """
    raw = (text or "").strip()
    start = raw.find("{")
    if start < 0:
        return {}
    try:
        value = json.loads(raw[start:])
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _maya_file_candidates(
    text: str, label: str, suffixes: str, *, as_role: str = ""
) -> set[str]:
    """Collect both word orders before deciding whether a role is unambiguous."""
    path = (
        rf"(?:\"([^\"\r\n]+\.(?:{suffixes}))\"|'([^'\r\n]+\.(?:{suffixes}))'|"
        rf"([^\s,;\"']+\.(?:{suffixes}))\b)"
    )
    patterns = [rf"\b(?:{label})\b\s*(?:file\s*)?(?:[=:]\s*|(?:from|at|to)\s+)?{path}"]
    if as_role:
        patterns.append(rf"{path}\s+as\s+(?:{as_role})\b")
    return {
        next(part for part in match.groups() if part)
        for pattern in patterns
        for match in re.finditer(pattern, text or "", re.IGNORECASE)
    }


def resolve_maya_transfer_files(operation: str, text: str) -> tuple[dict[str, Any], list[str]]:
    """Bind explicit files once. An ambiguous optional input also needs clarification."""
    params = _extract_json_tail(text)
    if params:
        text = text.partition("{")[0]
    target = r"target\s+(?:hik|human\s*ik)(?:\s+(?:fbx|skeleton))?"
    source = r"(?:source|sister(?:\s+source)?|companion)\s+(?:hik|human\s*ik)(?:\s+(?:fbx|skeleton))?"
    candidates = {
        "animation_fbx": _maya_file_candidates(text, r"(?:animation|motion|mocap)\s+fbx", "fbx"),
        "rig_scene": _maya_file_candidates(text, r"(?:(?:maya|animator)\s+)?control\s+rig|rig\s+scene", "ma|mb"),
        "target_hik_fbx": _maya_file_candidates(text, target, "fbx", as_role=target),
        "source_hik_fbx": _maya_file_candidates(text, source + r"|sister\s+fbx", "fbx", as_role=source),
        "output_scene": _maya_file_candidates(text, r"(?:output|saved?|baked)\s+scene|save(?:\s+(?:as|to))?", "ma|mb"),
    }
    if operation == "animation.fbx_to_engine":
        candidates["output_fbx"] = _maya_file_candidates(
            text, r"export\s+(?:(?:baked|clean)\s+)?(?:skeleton\s+|engine\s+)?fbx|(?:output|engine)\s+fbx", "fbx"
        )
    for key, values in candidates.items():
        if isinstance(params.get(key), str) and params[key]:
            values.add(params[key])
    # An import can name a skeleton rather than the animation. Never infer
    # that second role from the verb when the file already has a role.
    imports = _maya_file_candidates(
        text, r"(?:import|retarget|transfer)(?:\s+(?:an?\s+)?(?:animation|motion|mocap))?(?:\s+fbx)?", "fbx"
    )
    candidates["animation_fbx"].update(imports - candidates["target_hik_fbx"] - candidates["source_hik_fbx"])
    rigs = _maya_file_candidates(text, r"onto(?:\s+(?:maya\s+)?(?:control\s+)?rig)?", "ma|mb")
    candidates["rig_scene"].update(rigs - candidates["output_scene"])
    conflicts = []
    for key, values in candidates.items():
        if len(values) == 1:
            params[key] = next(iter(values))
        elif values:
            params.pop(key, None)
            conflicts.append(key)
    return params, conflicts


def _parse_scalar(value: str) -> Any:
    """
        Parses scalar.
    :param value: value
    :return: result
    """
    raw = _strip_quotes(value)
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if re.fullmatch(r"-?\d+\.\d+", raw):
        return float(raw)
    if raw.lower() in {"true", "false"}:
        return raw.lower() == "true"
    return raw


def _extract_arg_list(text: str) -> list[Any]:
    """
        Extract arg list.
    :param text: text
    :return: result
    """
    match = re.search(r"\b(?:args?|with args?)\s*[:=]\s*(\[[^\]]*\])", text or "", re.IGNORECASE)
    if match:
        try:
            value = json.loads(match.group(1).replace("'", '"'))
            if isinstance(value, list):
                return value
        except Exception:
            pass
    return []


def _extract_kwargs(text: str) -> dict[str, Any]:
    """
        Extract kwargs.
    :param text: text
    :return: result
    """
    match = re.search(r"\b(?:kwargs?|with kwargs?)\s*[:=]\s*(\{[^}]*\})", text or "", re.IGNORECASE)
    if match:
        try:
            value = json.loads(match.group(1).replace("'", '"'))
            if isinstance(value, dict):
                return value
        except Exception:
            pass
    pairs = {}
    for key, value in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^,\s]+)", text or ""):
        if key not in {"args", "kwargs"}:
            pairs[key] = _parse_scalar(value)
    return pairs


def _extract_function_path(text: str) -> str:
    """
        Extract function path.
    :param text: text
    :return: result
    """
    patterns = [
        r"\b((?:maya\.cmds|cmds|maya\.api\.OpenMaya(?:Anim|UI)?|maya\.OpenMaya|om2?|maya_tools)(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b",
        r"\b(?:call|run|execute)\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match:
            path = match.group(1)
            if path.startswith("cmds."):
                return "maya.cmds." + path[len("cmds."):]
            if path.startswith("om2."):
                return "maya.api.OpenMaya." + path[len("om2."):]
            if path.startswith("om."):
                return "maya.OpenMaya." + path[len("om."):]
            return path
    return ""


def _extract_color(text: str) -> Any:
    """
        Extract color.
    :param text: text
    :return: result
    """
    lower = (text or "").lower()
    number = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
    explicit = re.search(r"\b(?:base\s*colou?r|colou?r|rgba?|diffuse)\s*(?:(?:of|to|is)\s*|[=:]\s*)?[\[(]?\s*("
        + number + r")\s*[, ]\s*(" + number + r")\s*[, ]\s*(" + number + r")(?:\s*,\s*(" + number + r"))?", text or "", re.I)
    if explicit:
        values = tuple(float(value) for value in explicit.groups() if value is not None)
        return values
    hex_match = re.search(r"#([0-9A-Fa-f]{6})\b|\b(?:hex|colou?r)\s+([0-9A-Fa-f]{6})\b", text or "", re.I)
    if hex_match:
        raw = hex_match.group(1) or hex_match.group(2)
        return tuple(int(raw[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    named = {
        "red": (1.0, 0.0, 0.0),
        "green": (0.0, 1.0, 0.0),
        "blue": (0.0, 0.0, 1.0),
        "yellow": (1.0, 1.0, 0.0),
        "orange": (1.0, 0.5, 0.0),
        "purple": (0.5, 0.0, 1.0),
        "black": (0.0, 0.0, 0.0),
        "white": (1.0, 1.0, 1.0),
        "gray": (0.5, 0.5, 0.5),
        "grey": (0.5, 0.5, 0.5),
    }
    for name, rgb in named.items():
        if _word_in_text(lower, name):
            return rgb
    return None


def _word_in_text(text: str, word: str) -> bool:
    """
        Word in text.
    :param text: text
    :param word: word
    :return: result
    """
    return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text or ""))


def maya_template_request(text: str, operation: str = "") -> tuple[str, dict[str, Any]] | None:
    """Parse a single template load without treating a generic rig as a biped."""
    raw = text or ""
    brief, brace, tail = raw.partition("{")
    normalized = re.sub(r"[_-]+", " ", brief.lower())
    if not operation:
        if not re.search(r"\b(?:load|import|reference|bring in)\b", normalized):
            return None
        if not re.search(r"\b(?:templates?|rfl|reverse foot)\b", normalized):
            return None
    if brace:
        def unique_keys(pairs):
            if len(pairs) != len(dict(pairs)):
                raise ValueError("Use one value per template setting.")
            return dict(pairs)
        params = json.loads(brace + tail, object_pairs_hook=unique_keys)
        if not isinstance(params, dict):
            raise ValueError("Supply a template argument object.")
    else:
        params = {}

    def assign(key, value):
        if key in params and params[key] != value:
            raise ValueError("Conflicting template " + key)
        params[key] = value

    anatomy = set()
    if re.search(r"\b(?:quadrupeds?|quadrupedal|four legged|4 legged)\b", normalized):
        anatomy.add("quadruped")
    if re.search(r"\b(?:bipeds?|bipedal|two legged|2 legged)\b", normalized):
        anatomy.add("biped")
    if operation:
        anatomy.add(operation.removeprefix("rigging.load_").removesuffix("_template"))
    if not anatomy:
        if "template" in normalized:
            raise ValueError("Choose a biped or quadruped template.")
        return None
    if len(anatomy) != 1 or re.search(r"\b(?:vehicle|instead of|without|not|never|don't|merge|overwrite|replace|delete|remove|update|reload)\b", normalized):
        raise ValueError("Specify one unambiguous template and a new namespace.")
    key = f"rigging.load_{anatomy.pop()}_template"
    paths = _absolute_paths(brief)
    sources = [p for p in paths if p.lower().endswith(".ma")]
    if len(sources) != len(re.findall(r"\.ma\b", brief, re.I)) or re.search(r"\.mb\b", brief, re.I):
        raise ValueError("Use an absolute Maya ASCII path. Quote paths containing spaces.")
    if sources:
        if len(sources) != 1 or len(paths) != 1:
            raise ValueError("Choose a single template file.")
        assign("template_path", sources[0])
        brief = brief.replace("\\", "/").replace(sources[0], " ")
    elif re.search(r"[A-Za-z]:[\\/]|(?:^|\s)/\S+|\bfrom\s+[\"']", brief):
        raise ValueError("Specify an absolute .ma template path.")
    namespace = re.findall(
        r"""\b(?:namespace|ns)\s*(?:[=:]\s*|\s+)(?:named\s+)?["']?([A-Za-z_]\w*)["']?(?=$|[\s,.;])""",
        brief, re.I)
    if re.search(r"\b(?:namespace|ns)\b", brief, re.I):
        if (len(namespace) != 1 or len(re.findall(r"\b(?:namespace|ns)\b", brief, re.I)) != 1
                or re.search(r"\bor\b", brief, re.I)):
            raise ValueError("Specify one valid namespace.")
        assign("namespace", namespace[0])
    elif re.search(r"\b(?:named|called)\b", brief, re.I):
        raise ValueError("Identify a specific template by path or specify its namespace.")
    flag = re.search(r"\breference\s*(?:[=:]\s*|\s+)(true|false)\b", brief, re.I)
    if flag:
        assign("reference", flag.group(1).lower() == "true")
        brief = brief[:flag.start()] + brief[flag.end():]
    if re.search(r"\breference\b", brief, re.I):
        if re.search(r"\breference\s*[=:]", brief, re.I):
            raise ValueError("Reference must be true or false.")
        assign("reference", True)
    if re.search(r"\bimport\b", brief, re.I):
        assign("reference", False)
    return key, params


def _build_maya_operation_params(operation: str, text: str) -> dict[str, Any]:
    """
        Builds maya operation params.
    :param operation: operation
    :param text: text
    :return: result
    """
    if operation in {"animation.fbx_to_control_rig", "animation.fbx_to_engine"}:
        return resolve_maya_transfer_files(operation, text)[0]

    params = _extract_json_tail(text)
    if operation == "navigation.frame_selection":
        match = re.search(r"\b(?:frame|focus|zoom)\s+(?:on\s+)?(.+)$", text or "", re.IGNORECASE)
        if match and "selected" not in match.group(1).lower() and "selection" not in match.group(1).lower():
            params["objects"] = _split_maya_names(match.group(1))

    elif operation == "navigation.open_panel":
        panel_aliases = {
            "outliner": "outliner",
            "node editor": "node_editor",
            "graph editor": "graph_editor",
            "hypershade": "hypershade",
            "script editor": "script_editor",
            "connection editor": "connection_editor",
            "attribute editor": "attribute_editor",
            "channel box": "channel_box",
        }
        lower = (text or "").lower()
        for alias, panel in panel_aliases.items():
            if alias in lower:
                params["panel"] = panel
                break

    elif operation == "scene.select":
        match = re.search(r"\b(?:select|highlight)\s+(.+)$", text or "", re.IGNORECASE)
        if match:
            params["objects"] = _split_maya_names(match.group(1))

    elif operation == "scene.move":
        match = re.search(r"\b(?:move|translate|offset|nudge)\s+([A-Za-z_][A-Za-z0-9_:|.-]*)\b", text or "", re.IGNORECASE)
        if match:
            params["objects"] = [match.group(1)]
        amount_match = re.search(r"\b(?:up|down|left|right|forward|back|backward)?\s*(-?\d+(?:\.\d+)?)\s*(?:units?)?\s*(?:on|in|along)?\s*([XYZ])?\b", text or "", re.IGNORECASE)
        amount = float(amount_match.group(1)) if amount_match else 0.0
        lower = (text or "").lower()
        axis = (amount_match.group(2).lower() if amount_match and amount_match.group(2) else "")
        if not axis:
            axis = "y" if re.search(r"\b(up|down)\b", lower) else ("x" if re.search(r"\b(left|right)\b", lower) else "z")
        if "down" in lower or "left" in lower or "back" in lower:
            amount = -abs(amount)
        params["translation"] = {
            "x": [amount, 0.0, 0.0],
            "y": [0.0, amount, 0.0],
            "z": [0.0, 0.0, amount],
        }.get(axis, [0.0, amount, 0.0])
        params["relative"] = True
        if re.search(r"\b(?:keep|leave|make)\s+(?:it|them|the object|the objects)?\s*selected\b|\bselect\s+(?:it|them)\b", text or "", re.IGNORECASE):
            params["select_after"] = True

    elif operation == "scene.create_locator":
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?", text or "", re.IGNORECASE)
        if name_match:
            params["name"] = name_match.group(1)
        if re.search(r"\b(do not|don't|dont)\s+select\b", text or "", re.IGNORECASE):
            params["select"] = False

    elif operation == "scene.create_control":
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?", text or "", re.IGNORECASE)
        if name_match:
            params["name"] = name_match.group(1)
        if re.search(r"\b(circle|nurbs\s+circle)\b", text or "", re.IGNORECASE):
            params["shape"] = "circle"
        if re.search(r"\bif\b.{0,80}\b(?:does\s+not|doesn't|doesnt|not)\s+exist\b|\bif\b.{0,80}\bmissing\b", text or "", re.IGNORECASE):
            params["if_missing"] = True
        xyz = {}
        for axis, value in re.findall(r"\b([XYZ])\s*(-?\d+(?:\.\d+)?)\b", text or "", re.IGNORECASE):
            xyz[axis.lower()] = float(value)
        if len(xyz) == 3:
            params["position"] = [xyz["x"], xyz["y"], xyz["z"]]
        if re.search(r"\b(do not|don't|dont)\s+select\b", text or "", re.IGNORECASE):
            params["select"] = False
        elif re.search(r"\bselect\b", text or "", re.IGNORECASE):
            params["select"] = True

    elif operation in {"node.connect_attr", "node.disconnect_attr"}:
        plugs = _extract_maya_plugs(text)
        if len(plugs) >= 2:
            params["source_attr"] = plugs[0]
            params["destination_attr"] = plugs[1]
        if "without force" in (text or "").lower() or "no force" in (text or "").lower():
            params["force"] = False

    elif operation == "constraints.create":
        lower = (text or "").lower()
        for ctype in ("parent", "orient", "point", "scale", "aim"):
            if re.search(rf"\b{ctype}\s+(?:constraint|constrain|constrian|consrain)\b", lower):
                params["constraint_type"] = ctype
                break
        match = re.search(
            r"\b(?:parent|orient|point|scale|aim)\s+(?:constraint|constrain|constrian|consrain)\s+"
            r"(?:the\s+)?(?P<driven>[A-Za-z_][A-Za-z0-9_:|.-]*)\s+to\s+(?P<targets>.+)$",
            text or "",
            re.IGNORECASE,
        )
        if match:
            params["driven"] = match.group("driven")
            params["targets"] = _split_maya_names(match.group("targets"))
        else:
            names = _split_maya_names(text or "")
            if len(names) >= 2:
                params.setdefault("targets", names[:-1])
                params.setdefault("driven", names[-1])
        params["maintain_offset"] = "no offset" not in lower and "without offset" not in lower

    elif operation in {"material.create", "material.assign", "material.set_color"}:
        name_match = re.search(r"\b(?:material|shader|mat)\s+(?:(?:named|called|name)\s+)?['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text or "", re.IGNORECASE)
        if name_match and name_match.group(1).lower() not in {"in", "to", "with", "for", "on", "and", "named", "called"}:
            params["material_name"] = name_match.group(1).rstrip(".,;:")
        shader_match = re.search(r"\b(lambert|blinn|phong|standardSurface|aiStandardSurface)\b", text or "", re.IGNORECASE)
        if shader_match:
            params["shader_type"] = shader_match.group(1)
        color = _extract_color(text)
        if color is not None:
            params["color"] = color
        if operation == "material.assign":
            object_match = re.search(r"\b(?:to|onto|on)\s+(.+)$", text or "", re.IGNORECASE)
            if object_match and "selection" not in object_match.group(1).lower():
                params["objects"] = _split_maya_names(object_match.group(1))

    elif operation in {"skin.bind", "skin.add_influence", "skin.remove_influence", "skin.set_weights"}:
        mesh_match = re.search(r"\b(?:mesh|geometry|skin)\s+([A-Za-z_][A-Za-z0-9_:|.-]*)\b", text or "", re.IGNORECASE)
        if mesh_match and mesh_match.group(1).lower() not in {"to", "with", "using", "mesh"}:
            params["mesh"] = mesh_match.group(1)
        names = _split_maya_names(text or "")
        joint_like = [name for name in names if re.search(r"(?:_jnt|jnt_|joint|bind|root|spine|clav|arm|leg|hand|foot)", name, re.IGNORECASE)]
        if operation == "skin.bind":
            if not params.get("mesh") and names:
                params["mesh"] = names[0]
            influences = [name for name in names if name != params.get("mesh")]
            params["influences"] = joint_like or influences
            params["to_selected"] = "selected" in (text or "").lower() or "selection" in (text or "").lower()
        elif operation in {"skin.add_influence", "skin.remove_influence"}:
            if joint_like:
                params["influence"] = joint_like[-1]
            elif names:
                params["influence"] = names[-1]
        elif operation == "skin.set_weights":
            if joint_like:
                params["influence"] = joint_like[-1]
            weight_match = re.search(r"\b(?:weight|value)\s+([01](?:\.\d+)?|\.\d+)\b", text or "", re.IGNORECASE)
            if weight_match:
                params["weight"] = float(weight_match.group(1))
            component_matches = re.findall(r"\b[A-Za-z_][A-Za-z0-9_:|.-]*\.vtx\[[^\]]+\]", text or "")
            if component_matches:
                params["components"] = component_matches

    elif operation in {"rigging.load_biped_template", "rigging.load_quadruped_template"}:
        return maya_template_request(text, operation)[1]

    elif operation == "script.run":
        fenced_code = re.search(r"```(?:python|py)\s*\n(.*?)\n?```", text or "", re.IGNORECASE | re.DOTALL)
        code_match = re.search(r"\b(?:code|script)\s*[:=]\s*(.+)$", text or "", re.IGNORECASE | re.DOTALL)
        if fenced_code:
            params["code"] = fenced_code.group(1).strip()
        elif code_match:
            params["code"] = code_match.group(1).strip()
        elif "cmds." in (text or ""):
            params["code"] = (text or "")[(text or "").find("cmds."):]
        elif "maya." in (text or ""):
            params["code"] = (text or "")[(text or "").find("maya."):]

    elif operation in {"api.call", "tool.call"}:
        function = _extract_function_path(text)
        if operation == "tool.call" and function and not function.startswith("maya_tools."):
            function = "maya_tools." + function
        if function:
            params["function"] = function
        args = _extract_arg_list(text)
        kwargs = _extract_kwargs(text)
        if args:
            params["args"] = args
        if kwargs:
            params["kwargs"] = kwargs

    return params


def _build_blender_operation_params(operation: str, text: str) -> dict[str, Any]:
    """
        Builds blender operation params.
    :param operation: operation
    :param text: text
    :return: result
    """
    params: dict[str, Any] = {}
    json_payload = _extract_json_tail(text)
    if json_payload:
        params.update(json_payload)

    if operation == "modeling.create_procedural_wall":
        from tech_connector.services.dcc_literal_request_service import wall_literal_prompt_evidence
        for key, value in wall_literal_prompt_evidence(text)["params"].items():
            params.setdefault(key, value)

    elif operation == "script.run":
        code_match = re.search(r"\b(?:code|script)\s*[:=]\s*(.+)$", text or "", re.IGNORECASE | re.DOTALL)
        if code_match:
            params["code"] = code_match.group(1).strip()
        elif "bpy." in (text or ""):
            params["code"] = (text or "")[(text or "").find("bpy."):]

    elif operation == "api.call":
        function = _extract_blender_function_path(text)
        if function:
            params["function"] = function
        args = _extract_arg_list(text)
        kwargs = _extract_kwargs(text)
        if args:
            params["args"] = args
        if kwargs:
            params["kwargs"] = kwargs

    elif operation == "navigation.frame_selection":
        match = re.search(r"\b(?:frame|focus|zoom)\s+(?:on\s+)?(.+)$", text or "", re.IGNORECASE)
        if match and "selected" not in match.group(1).lower() and "selection" not in match.group(1).lower():
            params["objects"] = _split_blender_names(match.group(1))

    elif operation == "scene.select":
        match = re.search(r"\b(?:select|highlight)\s+(.+)$", text or "", re.IGNORECASE)
        if match:
            params["objects"] = _split_blender_names(match.group(1))

    elif operation in {"material.create", "material.assign", "material.set_color"}:
        name_match = re.search(r"\b(?:material|shader|mat)\s+(?:(?:named|called|name)\s+)?['\"]?([A-Za-z_][A-Za-z0-9_.-]*)['\"]?", text or "", re.IGNORECASE)
        if name_match and name_match.group(1).lower() not in {"in", "to", "with", "for", "on", "and", "named", "called"}:
            params["material_name"] = name_match.group(1).rstrip(".,;:")
        color = _extract_color(text)
        if color is not None:
            params["color"] = color
        if operation == "material.assign":
            object_match = re.search(r"\b(?:to|onto|on)\s+(.+)$", text or "", re.IGNORECASE)
            if object_match and "selection" not in object_match.group(1).lower():
                object_text = re.split(r"\s+in\s+Blender\b", object_match.group(1),
                                       maxsplit=1, flags=re.IGNORECASE)[0]
                params["objects"] = _split_blender_names(object_text.rstrip(".,;:"))

    return params


def _split_blender_names(raw: str) -> list[str]:
    """
        Split blender names.
    :param raw: raw
    :return: result
    """
    cleaned = re.sub(r"\b(objects?|meshes?|nodes?)\b", "", raw or "", flags=re.IGNORECASE)
    cleaned = cleaned.replace(" and ", ",")
    names: list[str] = []
    for token in re.split(r"[,\n]+|\s{2,}", cleaned):
        token = _strip_quotes(token.strip())
        if not token:
            continue
        if token.lower() in {"blender", "the", "to", "from", "with", "a", "an", "selected", "selection", "current"}:
            continue
        token = re.sub(r"^(?:to|on|onto|and)\s+", "", token, flags=re.IGNORECASE).strip()
        if token:
            names.append(token)
    if len(names) == 1 and " " in names[0]:
        maybe = [
            _strip_quotes(item)
            for item in re.split(r"\s+", names[0])
            if item.lower() not in {"to", "on", "onto", "and", "the"}
        ]
        if len(maybe) > 1:
            return maybe
    return names


def _extract_blender_function_path(text: str) -> str:
    """
        Extract blender function path.
    :param text: text
    :return: result
    """
    match = re.search(r"\b(bpy(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b", text or "")
    return match.group(1) if match else ""
