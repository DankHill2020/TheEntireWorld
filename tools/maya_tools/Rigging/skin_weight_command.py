"""Maya-native, undoable bulk weight writes; payloads live only during dispatch."""
import os
import uuid

import maya.cmds as cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

COMMAND='techConnectorSetSkinWeightsV1'
PLUGIN_VERSION='1.2'
_PENDING={}


def maya_useNewAPI():
    pass


def _take_pending(token):
    return _PENDING.pop(token)


class SkinWeightCommand(om.MPxCommand):
    def doIt(self, args):
        # Maya loads this file under a plugin-specific module name. Only
        # the canonical Python module owns the single-use pending token.
        from maya_tools.Rigging.skin_weight_command import _take_pending
        self.trial, self.vertices, self.previous, self.values, self.guard = _take_pending(args.asString(0))
        self.applied = False
        self._change(forward=True, first=True)

    def _change(self, *, forward, first=False):
        if self.guard.get('rolled_back'):
            return
        if self.applied == forward:
            raise RuntimeError('Skin command is already in the requested undo state')
        before, after = (self.previous, self.values) if forward else (self.values, self.previous)
        if not first:
            # Undo may occur on a later frame. Keep the original binding and
            # row identities, and require a stable frame during this call.
            self.trial.frame = cmds.currentTime(q=True)
        self.trial.watch(self.vertices, before)
        self._write(after)
        self.applied = forward

    def _validated_skin(self):
        """Resolve the original cluster, including the mesh and topology checks."""
        return self.trial.binding()[1]

    def _write(self, values):
        try:
            # Use the native setter directly, never enqueue another command.
            self.trial.write(values)
        except BaseException:
            # If only some rows were written, restore those exact rows.
            # Preserve any conflicting row and refuse to advance undo state.
            self.trial.restore()
            raise

    def redoIt(self):
        self._change(forward=True)

    def undoIt(self):
        self._change(forward=False)

    def isUndoable(self):
        return True


def initializePlugin(plugin):
    om.MFnPlugin(plugin,'Tech Connector',PLUGIN_VERSION,'Any').registerCommand(COMMAND,lambda:SkinWeightCommand())


def uninitializePlugin(plugin):
    om.MFnPlugin(plugin).deregisterCommand(COMMAND)


def _ordered_rows(vertices, values):
    """Keep row identity when Maya canonicalizes a sparse vertex component."""
    import operator
    from itertools import islice
    ids = [operator.index(v) for v in vertices]
    if not ids or min(ids) < 0 or len(values) == 0 or len(values) % len(ids):
        raise ValueError('Expected nonnegative vertex IDs and equally sized influence rows')
    if all(a < b for a, b in zip(ids, islice(ids, 1, None))):
        return ids, values
    order = sorted(range(len(ids)), key=ids.__getitem__)
    ordered = [ids[i] for i in order]
    if any(a == b for a, b in zip(ordered, islice(ordered, 1, None))):
        raise ValueError('Duplicate vertex IDs cannot be assigned distinct weight rows')
    width = len(values) // len(ids)
    return ordered, [values[i * width + j] for i in order for j in range(width)]


def apply_weights(skin,mesh,vertices,values,*,guard=None):
    from array import array
    from maya_tools.Rigging import skin_quality as quality
    from maya_tools.Rigging.skin_repair import _WeightTrial

    vertices, values = _ordered_rows(vertices, values)
    vertices = tuple(vertices)
    target = array('d', values)
    if guard is None:
        guard = {}
    if guard.get('rolled_back'):
        raise ValueError('Cannot reuse a retired skin weight command')

    # Capture the original binding and weights before plugin loading can
    # trigger callbacks. The command rechecks both just before writing.
    context = quality.mesh_context(mesh)
    _, dag, mesh_fn, bound_skin, cluster = context
    if skin != bound_skin and quality.unique_node(skin, 'skinCluster') != bound_skin:
        raise ValueError('The requested skinCluster is not bound to this mesh')
    if vertices[-1] >= mesh_fn.numVertices:
        raise ValueError('Requested vertex is outside the skin mesh')
    trial = _WeightTrial(*context)
    previous, width = cluster.getWeights(dag, quality.component(vertices))
    if (not width or width != len(trial.influences)
            or len(previous) != len(vertices) * width or len(target) != len(previous)):
        raise ValueError('Expected one full influence row per vertex')
    original = array('d', previous)
    trial.watch(vertices, original)

    path = os.path.abspath(__file__)
    if not cmds.pluginInfo(path, q=True, loaded=True):
        cmds.loadPlugin(path, quiet=True)
    # An older plugin can own entries in the artist's undo queue. Do not
    # unload it, or send the new payload to its unguarded implementation.
    if cmds.pluginInfo(path, q=True, version=True) != PLUGIN_VERSION:
        raise RuntimeError('Maya has a different skin weight plugin loaded. Save your work and restart Maya before editing weights.')
    token = uuid.uuid4().hex
    _PENDING[token] = (trial, vertices, original, target, guard)
    try:
        getattr(cmds, COMMAND)(token)
        # A silent command failure must not look like a completed edit.
        # Only a successful native readback advances this exact trial.
        if trial.expected is not target:
            raise RuntimeError('The native skin weight command did not apply its target')
        trial.verify()
    except BaseException:
        if trial.expected is target:
            # A callback interrupted dispatch after the command committed.
            # Its history entry must not replay a compensated write.
            guard['rolled_back'] = True
            trial.restore()
        raise
    finally:
        _PENDING.pop(token, None)
