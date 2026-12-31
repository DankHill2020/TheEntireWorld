"""Connect rig attributes once and clear driven keys when rebuilding."""

import maya.cmds as cmds


def set_sdk(driver, driven_attr, keys):
    """
        set driven key function
    :param driver: 'ctrl.attr'
    :param driven_attr: 'node.attr'
    :param keys: list of tuples [(driver_value, driven_value)]
    :return:
    """
    for d_val, v_val in keys:
        cmds.setAttr(driver, d_val)
        cmds.setAttr(driven_attr, v_val)
        cmds.setDrivenKeyframe(
            driven_attr,
            cd=driver
        )


def _connect_attr_once(source_attr, dest_attr, force=False):
    """
        Connect source_attr to dest_attr only when that exact connection is missing.
    :param source_attr: source attr
    :param dest_attr: dest attr
    :param force: force
    :return: result
    """
    if cmds.isConnected(source_attr, dest_attr):
        return False
    if force:
        incoming = cmds.listConnections(dest_attr, source=True, destination=False, plugs=True) or []
        for src in incoming:
            if src != source_attr:
                try:
                    cmds.disconnectAttr(src, dest_attr)
                except Exception:
                    pass
    cmds.connectAttr(source_attr, dest_attr, force=force)
    return True


def _clear_sdk_anim_curves(driven_attrs):
    """
        Clear sdk anim curves.
    :param driven_attrs: list of driven attrs
    :return:
    """
    for driven_attr in driven_attrs:
        if not cmds.objExists(driven_attr):
            continue
        incoming = cmds.listConnections(driven_attr, source=True, destination=False, type="animCurve") or []
        for curve in incoming:
            if cmds.objExists(curve):
                cmds.delete(curve)
