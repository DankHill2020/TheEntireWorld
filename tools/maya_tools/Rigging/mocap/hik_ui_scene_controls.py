"""Find scene controls, parents, switching targets and incoming connections."""

from maya_tools.Rigging.mocap.hik_ui_bindings import cmds


class HIKSceneControlsMixin:
    """Look up the controls displayed for a module in the rig editor."""

    # Primary control candidates per module (tried in order; first existing wins)
    _MODULE_CTRL_CANDIDATES = {
        "Root / Origin": ["origin_ctrl"],
        "Pelvis & Hips": ["pelvis_ctrl", "hipswing_ctrl"],
        "Spine": ["spine1_ctrl", "spine3_ctrl", "spine5_ctrl"],
        "Left Clavicle": ["l_clavicle_ctrl"],
        "Right Clavicle": ["r_clavicle_ctrl"],
        "Neck": ["neck1_ctrl", "neck2_ctrl"],
        "Head": ["head1_ctrl"],
        "Left Arm": ["l_upperarm_fk_ctrl", "l_hand_switch_ctrl"],
        "Right Arm": ["r_upperarm_fk_ctrl", "r_hand_switch_ctrl"],
        "Left Leg": ["l_thigh_fk_ctrl", "l_ankle_switch_ctrl"],
        "Right Leg": ["r_thigh_fk_ctrl", "r_ankle_switch_ctrl"],
        "Brows (Left)": ["l_brow_main_ctrl", "l_brow1_ctrl"],
        "Brows (Right)": ["r_brow_main_ctrl", "r_brow1_ctrl"],
        "Eyelids (Left)": ["l_eyelid_main_ctrl", "l_upper_eyelid1_ctrl"],
        "Eyelids (Right)": ["r_eyelid_main_ctrl", "r_upper_eyelid1_ctrl"],
        "Mouth & Lips": ["c_upper_lip_main_ctrl", "l_lip_corner1_main_ctrl"],
        "Eyes Aim": ["eye_aim_ctrl", "l_eye_aim_ctrl"],
        "Tongue": ["tongue1_ctrl"],
        "Teeth": ["upper_teeth_ctrl"],
        "Other Face Joints": [],
    }

    def _get_first_existing_ctrl(self, module_id, meta=None):
        """Return the first scene-existing control for a module (candidates + metadata fallback)."""
        candidates = []
        if meta:
            candidates.extend(meta.get("controls", []))
        candidates.extend(self._MODULE_CTRL_CANDIDATES.get(module_id, []))
        if meta:
            for jnt in meta.get("joints", []):
                if jnt:
                    candidates.append(jnt + "_ctrl")
                    candidates.append(jnt + "_fk_ctrl")
        # Fallback to active UI mappings if metadata doesn't have joints (useful for face modules)
        if not meta or not meta.get("joints"):
            face_joints = self._get_face_module_joints(module_id)
            for jnt in face_joints:
                if jnt:
                    candidates.append(jnt + "_ctrl")
                    candidates.append(jnt + "_fk_ctrl")
        for c in candidates:
            if c and cmds.objExists(c):
                return c
        return None

    def _select_module_root(self, module_name):
        """Select the first existing control for a module."""
        ctrl = self._get_first_existing_ctrl(module_name)
        if ctrl and cmds.objExists(ctrl):
            cmds.select(ctrl, replace=True)
        else:
            cmds.warning(f"Root control for module '{module_name}' not found. Is the module built?")

    def _get_ctrl_scene_parent(self, ctrl):
        """Traverse up the DAG hierarchy to find the first ancestor ending with '_ctrl'."""
        if not ctrl or not cmds.objExists(ctrl):
            return None
        curr = ctrl
        while True:
            parents = cmds.listRelatives(curr, parent=True, fullPath=False)
            if not parents:
                break
            curr = parents[0]
            if curr.endswith("_ctrl"):
                return curr
        return None

    def _get_space_targets(self, ctrl):
        """Return the list of (display_name, actual_node_name) space switch option names for *ctrl*, if any."""
        if not cmds.objExists(ctrl):
            return []

        # 1. Collect orientConstraint, parentConstraint, pointConstraint on ctrl, parent, grandparent
        nodes_to_check = [ctrl]
        curr = ctrl
        for _ in range(2):
            if cmds.objExists(curr):
                parents = cmds.listRelatives(curr, parent=True) or []
                if parents:
                    nodes_to_check.append(parents[0])
                    curr = parents[0]
                else:
                    break

        con_nodes = []
        for node in nodes_to_check:
            con_nodes.extend(
                cmds.listRelatives(node, type=["orientConstraint", "parentConstraint", "pointConstraint"]) or [])
            # Also check for duplicate target constraints (e.g. _spaceTarget parent group)
            parents = cmds.listRelatives(node, parent=True) or []
            for p in parents:
                if p.endswith("_spaceTarget"):
                    con_nodes.extend(
                        cmds.listRelatives(p, type=["orientConstraint", "parentConstraint", "pointConstraint"]) or [])

        con_nodes = list(dict.fromkeys(con_nodes))
        actual_targets = []
        for con in con_nodes:
            try:
                ct = cmds.nodeType(con)
                if "orient" in ct:
                    t = cmds.orientConstraint(con, q=True, targetList=True) or []
                elif "parent" in ct:
                    t = cmds.parentConstraint(con, q=True, targetList=True) or []
                else:
                    t = cmds.pointConstraint(con, q=True, targetList=True) or []
                actual_targets.extend(t)
            except Exception:
                pass
        actual_targets = list(dict.fromkeys(actual_targets))

        # Helper to resolve _spaceTarget back to original control
        def resolve_target(target_node):
            if target_node and target_node.endswith("_spaceTarget"):
                parents = cmds.listRelatives(target_node, parent=True) or []
                if parents:
                    return parents[0]
            return target_node

        resolved_targets = [resolve_target(t) for t in actual_targets]

        # 2. Enum 'space' attribute on the ctrl itself
        if cmds.attributeQuery("space", node=ctrl, exists=True):
            try:
                enum_str = cmds.attributeQuery("space", node=ctrl, listEnum=True)
                if enum_str:
                    options = [e.strip() for e in enum_str[0].split(":") if e.strip()]
                    result = []
                    for idx, opt in enumerate(options):
                        target_node = resolved_targets[idx] if idx < len(resolved_targets) else None
                        result.append((opt, target_node))
                    return result
            except Exception:
                pass

        # Only return spaces if there is a 'space' attribute defining them.
        return []

    def _get_incoming_connections(self, ctrl):
        """Return external nodes driving *ctrl* via connections or constraints (excluding its own pad/sdk chain)."""
        if not cmds.objExists(ctrl):
            return []

        # Collect ctrl, parent, and grandparent
        nodes_to_check = [ctrl]
        curr = ctrl
        for _ in range(2):
            if cmds.objExists(curr):
                parents = cmds.listRelatives(curr, parent=True) or []
                if parents:
                    nodes_to_check.append(parents[0])
                    curr = parents[0]
                else:
                    break

        internal_nodes = set(nodes_to_check)
        driven_by = set()

        for node in nodes_to_check:
            if not cmds.objExists(node):
                continue
            cons = cmds.listConnections(node, source=True, destination=False, skipConversionNodes=True) or []
            for c in cons:
                node_type = cmds.nodeType(c)
                if node_type in ("nodeGraphEditorInfo", "hyperLayout", "hyperView", "time"):
                    continue
                # If it's a constraint, get its target list
                if "Constraint" in node_type:
                    try:
                        if "orient" in node_type:
                            targets = cmds.orientConstraint(c, q=True, targetList=True) or []
                        elif "parent" in node_type:
                            targets = cmds.parentConstraint(c, q=True, targetList=True) or []
                        else:
                            targets = cmds.pointConstraint(c, q=True, targetList=True) or []
                        for t in targets:
                            if t not in internal_nodes and t.split("_")[0] != ctrl.split("_")[0]:
                                resolved = t
                                if t.endswith("_spaceTarget"):
                                    pts = cmds.listRelatives(t, parent=True) or []
                                    if pts:
                                        resolved = pts[0]
                                if resolved not in internal_nodes:
                                    driven_by.add(resolved)
                    except Exception:
                        pass
                else:
                    if c not in internal_nodes:
                        driven_by.add(c)

        return sorted(list(driven_by))
