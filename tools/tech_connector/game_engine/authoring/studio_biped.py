"""Read the local studio biped skeleton as data without loading Maya or executing scene commands.

Only unique, parent-first XYZ joints with centimetre translations and unit scale
are supported. Maya animation curves, controls and material nodes remain source-owned.
"""

from __future__ import annotations

from hashlib import sha256
import math
from pathlib import Path
import re
from typing import Any

from ..scene.coordinate_space_service import _multiply4
from .tc_rig_template_service import TC_RIG_TEMPLATE_SCHEMA, _joint_matrix, _validate_rows


DEFAULT_STUDIO_BIPED_TEMPLATE = str(Path(__file__).resolve().parents[4] / "ArtSource" / "Rigs" / "rig_template.ma")


def _studio_roles():
    """Translate the studio naming convention to the existing TC and HIK slots."""
    slots = {
        "origin": "Reference", "pelvis": "Hips", "spine1": "Spine", "spine3": "Spine1",
        "spine5": "Spine2", "spine5_Tip": "Spine3", "neck1": "Neck", "neck2": "Neck1", "head1": "Head",
    }
    face = {
        "jaw": "Jaw", "nose_root": "NoseRoot", "upper_teeth": "UpperTeeth", "lower_teeth": "LowerTeeth",
        "c_upper_lip": "UpperLipCenter", "c_lower_lip": "LowerLipCenter",
    }
    fingers = set()
    chains = {"Tongue": [f"tongue{i}" for i in range(1, 5)]}
    for prefix, side in (("l_", "Left"), ("r_", "Right")):
        face[prefix + "eye"] = side + "Eye"
        face[prefix + "lip_corner1"] = side + "LipCorner"
        chains[side + "Brow"] = [f"{prefix}brow{i}" for i in range(1, 6)]
        for name, role in (("clavicle", "Shoulder"), ("upperarm", "Arm"), ("lowerarm", "ForeArm"),
                           ("hand", "Hand"), ("thigh", "UpLeg"), ("knee", "Leg"),
                           ("ankle", "Foot"), ("toe", "ToeBase")):
            slots[prefix + name] = side + role
            if role not in ("Arm", "ForeArm", "UpLeg", "Leg"):
                continue
            for number in range(1, 4 if role == "Leg" else 5):
                leaf = "Forearm" if role == "ForeArm" else role
                joint = f"{name}{number}_twist" if role in ("Arm", "ForeArm") else f"{name}_twist{number}"
                slots[prefix + joint] = (f"{side}{role}Roll" if number == 1
                                         else f"Leaf{side}{leaf}Roll{number - 1}")
        for digit in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
            for index in range(1 if digit == "Thumb" else 0, 5):
                segment = index if digit == "Thumb" else index + 1
                name = f"{prefix}{digit.lower()}_{segment:02d}"
                fingers.add(name)
                slots[name] = f"{side}Hand{digit}{index}" if index else f"{side}InHand{digit}"
    return slots, face, fingers, chains


_JOINT = re.compile(r'^createNode joint -n "(\w+)"(?: -p "(\w+)")?;')
_SET = re.compile(r'^\s*setAttr\s+(?:-[^";]*\s+)?"\.(\w+)"\s*(?:-type "\w+"\s*)?([^;]*);', re.M)
_PASSIVE = {"mnrl", "mxrl", "oc", "typ", "sd", "v", "jot", "otp", "ds", "uoc"}


def _joint_channels(name: str, body: str) -> dict[str, list[float]]:
    channels = {}
    for key, raw in _SET.findall(body):
        if key in _PASSIVE or (not raw.strip() and key in {"tx", "ty", "tz"}):
            continue
        if key not in {"t", "r", "jo", "s", "pa", "radi", "bps"} or key in channels:
            raise ValueError(f"{name} has an unsupported or repeated channel: {key}.")
        values = list(map(float, raw.split()))
        expected = {"radi": 1, "bps": 16}.get(key, 3)
        if len(values) != expected or not all(map(math.isfinite, values)):
            raise ValueError(f"{name}.{key} expects {expected} finite values.")
        channels[key] = values
    if any(abs(value - 1.0) > 1e-8 for value in channels.get("s", ())):
        raise ValueError(f"{name} has non-unit scale. Supply a unit-scale skeleton.")
    return channels


def load_studio_biped(path: str | Path | None = None) -> dict[str, Any]:
    """Return native template rows. Current authored transforms take priority over stored bind poses."""
    source = Path(path or DEFAULT_STUDIO_BIPED_TEMPLATE).expanduser().resolve()
    raw = source.read_bytes()
    text = raw.decode("cp1252").replace("\r\n", "\n")
    if not re.search(r"^currentUnit -l centimeter -a degree[ ;]", text, re.M):
        raise ValueError("Studio template requires centimetres and degrees.")
    slots, face, fingers, chains = _studio_roles()
    rows = []
    world = {}
    different = []
    for node in re.split(r"(?=^createNode )", text, flags=re.M):
        if not node.startswith("createNode joint "):
            continue
        match = _JOINT.match(node)
        if not match:
            raise ValueError("Expected unique short joint names and direct joint parents.")
        name, parent = match.groups()
        if name in world or (parent and parent not in world):
            raise ValueError(f"Duplicate joint or missing parent for {name}.")
        attrs = _joint_channels(name, node)
        row = {"id": name, "parent": parent or "", "radius": attrs.get("radi", [1.0])[0]}
        for channel in ("t", "r", "jo"):
            row[channel] = attrs.get(channel, [0.0, 0.0, 0.0])
        if "pa" in attrs:
            row["preferred_angle"] = attrs["pa"]
        if name in slots:
            row["slot"] = slots[name]
        if name in face:
            row["face_slot"] = face[name]
        if name in fingers:
            row["category"] = "finger"
        elif name.endswith("_RFL"):
            row["category"] = "helper"
        local = _joint_matrix(row)
        matrix = _multiply4(local, world[parent]) if parent else local
        world[name] = matrix
        row["local_matrix"] = local
        row["world_position"] = matrix[12:15]
        if "bps" in attrs:
            row["source_bind_matrix"] = attrs["bps"]
            if any(abs(a - b) > 1e-4 for a, b in zip(matrix, attrs["bps"])):
                different.append(name)
        rows.append(row)
    if not {"origin", "pelvis"}.issubset(world):
        raise ValueError("Missing the studio biped root or pelvis.")
    _validate_rows(rows)
    return {
        "schema": TC_RIG_TEMPLATE_SCHEMA,
        "id": "studio_biped_v1",
        "name": "Studio Biped",
        "source_path": str(source),
        "coordinate_system": {"up_axis": "y", "forward_axis": "z", "handedness": "right", "linear_unit": "centimeters"},
        "joints": rows,
        "face_chains": {key: chain for key, chain in chains.items() if all(n in world for n in chain)},
        "source_metadata": {
            "sha256": sha256(raw).hexdigest(),
            "different_bind_joints": different,
            "pose_source": "authored_local_channels",
            "scope": "Joint hierarchy only. Source scripts, controls and animation curves are not executed.",
        },
    }
