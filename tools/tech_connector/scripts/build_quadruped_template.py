"""Compile the depot's tagged, joint-only Maya quadruped template.

Run at development time with python -m tech_connector.scripts.build_quadruped_template.
The editor reads the resulting JSON, never Maya or a Maya scene file.
"""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re

from tech_connector.game_engine.authoring.tc_rig_template_service import (
    DEFAULT_TC_QUADRUPED_TEMPLATE, TC_RIG_TEMPLATE_SCHEMA, _validate_rows,
)


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "maya_tools/Rigging/templates/quadruped_rig_template.ma"


def convert_joint_template(source: Path = SOURCE) -> dict:
    """Read the known rest-transform subset as data. Reject unsupported transforms."""
    text = source.read_text(encoding="utf-8")
    if "currentUnit -l centimeter -a degree " not in text:
        raise ValueError("Expected centimeters and degrees.")
    rows = []
    roles = defaultdict(list)
    chunks = text.split("\nselect ")[0].split("\ncreateNode ")[1:]
    for chunk in chunks:
        declaration, *lines = chunk.splitlines()
        match = re.fullmatch(r'joint -n "(\w+)"(?: -p "(\w+)")?;', declaration)
        if not match:
            raise ValueError("Expected a joint-only skeleton with unique short names.")
        name, parent = match.groups()
        attrs = {}
        for line in lines:
            if not line.strip() or line.strip().startswith(("rename ", "addAttr ")):
                continue
            attr = re.fullmatch(r'setAttr "\.(\w+)" (?:-type "(?:double3|string)" )?([^;]+);', line.strip())
            if not attr or attr[1] not in {
                "t", "r", "jo", "radi", "tcQuadrupedRole", "tcQuadrupedSide",
                "tcRigTemplateSchema", "tcRigTemplateType",
            }:
                raise ValueError(f"Unrecognized statement for {name}. Check the template before conversion.")
            attrs[attr[1]] = attr[2].strip().strip('"')
        if [float(n) for n in attrs["jo"].split()] != [0., 0., 0.]:
            raise ValueError("Joint orientation must be baked into rotation before conversion.")
        side = attrs.get("tcQuadrupedSide", "")
        role = attrs["tcQuadrupedRole"]
        row = dict(id=name, parent=parent or "", t=list(map(float, attrs["t"].split())),
                   r=list(map(float, attrs["r"].split())), radius=float(attrs["radi"]))
        if role.endswith("_RFL"):
            row["category"] = "helper"
            role = name
        else:
            role = f"{side}_{role}" if side else role
        roles[role].append(row)
        rows.append(row)
    for role, group in roles.items():
        for index, row in enumerate(sorted(group, key=lambda part: part["id"]), 1):
            row["slot"] = role if len(group) == 1 else f"{role}_{index:02d}"
    if not rows or len(rows) != len({r["slot"] for r in rows}):
        raise ValueError("Check the source rig and its semantic role tags.")
    _validate_rows(rows)
    return dict(schema=TC_RIG_TEMPLATE_SCHEMA, id="tc_quadruped_v1", name="TC Quadruped",
                coordinate_system=dict(up_axis="y", forward_axis="z", handedness="right",
                                       linear_unit="centimeters"),
                joints=rows)


if __name__ == "__main__":
    data = convert_joint_template()
    Path(DEFAULT_TC_QUADRUPED_TEMPLATE).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
