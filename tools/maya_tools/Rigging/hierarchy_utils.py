"""Small Maya hierarchy operations that remain safe when repeated."""

from __future__ import annotations


def parent_if_needed(cmds_module, child: str, parent: str, *, absolute: bool = True) -> bool:
    """Parent ``child`` only when it is not already beneath ``parent``.

    Maya raises a command error after warning that an object was skipped when
    ``cmds.parent`` is asked to apply the hierarchy it already has. Rig builds
    are intentionally repeatable, so that no-op must be treated as success.
    """
    current = set(
        cmds_module.listRelatives(child, parent=True, fullPath=True) or []
    )
    desired = set(cmds_module.ls(parent, long=True) or [str(parent)])
    if current.intersection(desired):
        return False

    # Some lightweight hosts and older Maya wrappers return short names even
    # when fullPath/long was requested. Compare unique leaf names as a fallback.
    current_leaves = {str(value).rsplit("|", 1)[-1] for value in current}
    desired_leaves = {str(value).rsplit("|", 1)[-1] for value in desired}
    if current_leaves.intersection(desired_leaves):
        return False

    cmds_module.parent(child, parent, absolute=bool(absolute))
    return True
