"""Non-mutating Maya connection inspection."""


def inspect_connection(source_attr: str, destination_attr: str) -> dict:
    import maya.cmds as cmds

    for plug in (source_attr, destination_attr):
        node, dot, attribute = plug.partition(".")
        if (not dot or not attribute or any(c in plug for c in "*?")
                or len(cmds.ls(node, long=True) or []) != 1 or not cmds.objExists(plug)):
            raise ValueError("Both connection endpoints must exist and resolve uniquely")
    connected = cmds.isConnected(source_attr, destination_attr, ignoreUnitConversion=True)
    if type(connected) not in (int, bool) or connected not in (0, 1):
        raise ValueError("Connection state unavailable")
    return {"connected": bool(connected)}

