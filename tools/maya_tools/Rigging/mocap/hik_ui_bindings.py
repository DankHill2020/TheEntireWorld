"""Select the Qt bindings used by Maya or the standalone rig editor."""

import re


try:
    import maya.cmds as cmds
    from maya import OpenMayaUI as omui
    MAYA_HOST = True
except ImportError:
    from tech_connector.services.dcc.tc_hik_ui_host import cmds, omui
    MAYA_HOST = False


def _maya_major_version():
    match = re.search(r"\d{4}", str(cmds.about(version=True))) if MAYA_HOST else None
    return int(match.group(0)) if match else 0


if MAYA_HOST and _maya_major_version() < 2025:
    from PySide2 import QtWidgets, QtCore, QtGui
    from shiboken2 import wrapInstance
else:
    from PySide6 import QtWidgets, QtCore, QtGui
    from shiboken6 import wrapInstance
