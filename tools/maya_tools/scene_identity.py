"""Read native Maya scene ownership without changing editor state."""
from __future__ import annotations

import re


_UUID = re.compile(r'[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\Z')


def scene_uuids(max_nodes=None):
    """Return actual dependency-node IDs, with an optional pre-edit budget.

    Maya 2023's argumentless ``ls(uuid=True)`` returns names, and its explicit
    list-argument lookup retains Python strings during repeated scans. Walk
    the native dependency graph instead. Exclude only its internal world root;
    names, namespace and selection never determine ownership.
    Referenced instances may share file UUIDs. Use ``snapshot_scene_nodes`` for
    exact live-node ownership rather than treating this set as instance IDs.
    """
    if max_nodes is not None and (type(max_nodes) is not int or max_nodes < 1):
        raise ValueError('The scene identity budget must be a positive integer')
    import maya.api.OpenMaya as om

    identities = set()
    count = 0
    iterator = om.MItDependencyNodes()
    while not iterator.isDone():
        node = iterator.thisNode()
        if not node.hasFn(om.MFn.kWorld):
            count += 1
            if max_nodes is not None and count > max_nodes:
                raise ValueError('Narrow the scene below {} nodes for a bounded identity snapshot'.format(max_nodes))
            identity = om.MFnDependencyNode(node).uuid().asString()
            if not isinstance(identity, str) or not _UUID.fullmatch(identity):
                raise RuntimeError('Maya returned an invalid native UUID; no name-based ownership fallback is allowed')
            identities.add(identity)
        iterator.next()
    return identities


class SceneNodeSnapshot:
    """Session-local native ownership; handles are never saved or sent to models.

    File UUIDs can repeat across referenced character instances. Handle hashes
    only index this snapshot: native object equality and validity establish
    identity, and a hash collision is rejected rather than trusted.
    """

    def __init__(self, handles):
        self._handles = handles

    @staticmethod
    def _same(first, second):
        return first.isValid() and second.isValid() and first.object() == second.object()

    def created_names_since(self, previous):
        import maya.api.OpenMaya as om

        names = []
        for key, handle in self._handles.items():
            old = previous._handles.get(key)
            if old is not None and self._same(old, handle):
                continue
            if not handle.isValid():
                raise RuntimeError('Scene ownership changed during native-node resolution')
            node = handle.object()
            names.append(om.MFnDagNode(node).getPath().fullPathName()
                         if node.hasFn(om.MFn.kDagNode) else om.MFnDependencyNode(node).absoluteName())
        return names

    def require_same_nodes(self, previous):
        if (self._handles.keys() != previous._handles.keys()
                or any(not self._same(previous._handles[key], handle)
                       for key, handle in self._handles.items())):
            raise RuntimeError('The original native scene-node identities were not restored')


def snapshot_scene_nodes(max_nodes=None):
    """Capture exact live nodes for one synchronous staging/recovery operation."""
    if max_nodes is not None and (type(max_nodes) is not int or max_nodes < 1):
        raise ValueError('The scene identity budget must be a positive integer')
    import maya.api.OpenMaya as om

    handles = {}
    iterator = om.MItDependencyNodes()
    count = 0
    while not iterator.isDone():
        node = iterator.thisNode()
        if not node.hasFn(om.MFn.kWorld):
            count += 1
            if max_nodes is not None and count > max_nodes:
                raise ValueError('Narrow the scene below {} nodes for a bounded identity snapshot'.format(max_nodes))
            handle = om.MObjectHandle(node)
            key = handle.hashCode()
            if not handle.isValid() or (key in handles and not SceneNodeSnapshot._same(handles[key], handle)):
                raise RuntimeError('Native scene identity is invalid or has a handle hash collision')
            handles[key] = handle
        iterator.next()
    return SceneNodeSnapshot(handles)
