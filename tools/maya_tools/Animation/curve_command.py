"""Undoable native animation-curve edits; temporary payloads never leave Maya."""
import os
import uuid

import maya.cmds as cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

COMMAND = 'techConnectorMergeAnimationCurvesV1'
_PENDING = {}


def maya_useNewAPI():
    pass


def _take_pending(token):
    return _PENDING.pop(token)


def _plug(name):
    selected = om.MSelectionList()
    selected.add(name)
    return selected.getPlug(0)


class AnimationCurveCommand(om.MPxCommand):
    def doIt(self, args):
        from maya_tools.Animation.curve_command import _take_pending
        from maya_tools.Animation.reference_animation import curve_data, curves_equal
        payload = _take_pending(args.asString(0))
        self.modifier = om.MDGModifier()
        self.change = oma.MAnimCurveChange()
        self.handles = []
        try:
            for name, data in payload.items():
                plug = _plug(name)
                incoming = plug.connectedTo(True, False)
                fn = oma.MFnAnimCurve(incoming[0].node()) if incoming else oma.MFnAnimCurve()
                if not incoming:
                    fn.create(plug, data['type'], self.modifier)
                self.handles.append(om.MObjectHandle(fn.object()))
                for index in range(fn.numKeys - 1, -1, -1):
                    fn.remove(index, self.change)
                fn.setIsWeighted(data['weighted'], self.change)
                fn.setPreInfinityType(data['pre'], self.change)
                fn.setPostInfinityType(data['post'], self.change)
                for key in data['keys']:
                    fn.addKey(om.MTime(key['time'], om.MTime.kSeconds), key['value'],
                              key['in_type'], key['out_type'], self.change)
                for index, key in enumerate(data['keys']):
                    fn.setTangentsLocked(index, False, self.change)
                    fn.setWeightsLocked(index, False, self.change)
                    # Automatic tangents recompute from their complete key set.
                    # Fixed tangents must retain the authored native XY values.
                    for is_in, field, kind in ((True, 'in_xy', 'in_type'), (False, 'out_xy', 'out_type')):
                        if key[kind] == oma.MFnAnimCurve.kTangentFixed:
                            fn.setTangent(index, *key[field], is_in, self.change, False)
                    fn.setTangentsLocked(index, key['tangent_lock'], self.change)
                    fn.setWeightsLocked(index, key['weight_lock'], self.change)
                    fn.setIsBreakdown(index, key['breakdown'], self.change)
                if not curves_equal(curve_data(fn), data):
                    raise RuntimeError('Native curve readback differs from the imported motion: ' + name)
        except Exception:
            try:
                self.change.undoIt()
            finally:
                self.modifier.undoIt()
            raise

    def _check_handles(self):
        if any(not handle.isValid() or not handle.isAlive() for handle in self.handles):
            raise RuntimeError('An original animation curve no longer exists')

    def undoIt(self):
        self._check_handles()
        self.change.undoIt()
        self.modifier.undoIt()

    def redoIt(self):
        self.modifier.doIt()
        self._check_handles()
        self.change.redoIt()

    def isUndoable(self):
        return True


def initializePlugin(plugin):
    om.MFnPlugin(plugin, 'Tech Connector', '1.0', 'Any').registerCommand(COMMAND, lambda: AnimationCurveCommand())


def uninitializePlugin(plugin):
    om.MFnPlugin(plugin).deregisterCommand(COMMAND)


def apply_curves(payload):
    path = os.path.abspath(__file__)
    if not cmds.pluginInfo(path, q=True, loaded=True):
        # Loading a non-undoable plug-in command must not flush user history.
        enabled = cmds.undoInfo(q=True, state=True)
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            cmds.loadPlugin(path, quiet=True)
        finally:
            cmds.undoInfo(stateWithoutFlush=enabled)
    token = uuid.uuid4().hex
    _PENDING[token] = payload
    try:
        getattr(cmds, COMMAND)(token)
    finally:
        _PENDING.pop(token, None)
