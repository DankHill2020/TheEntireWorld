"""Connect an existing Maya FK/IK switch without relying on target-list order."""

import hashlib
import json
import math
import re


def _maya():
    import maya.cmds as cmds
    import maya.api.OpenMaya as om
    return cmds, om


def _one(cmds,name):
    if not isinstance(name,str) or not name or any(ch in name for ch in "*?[]"):
        raise ValueError("Use exact Maya node names, without patterns.")
    matches=cmds.ls(name,long=True) or []
    if len(matches)!=1:
        raise ValueError("A Maya node is missing or ambiguous: "+name)
    return matches[0]


def _source(om, plug):
    selected=om.MSelectionList()
    selected.add(plug)
    return selected.getPlug(0).source()


def _destination_weights(cmds,om,constraint):
    """Resolve each weight plug through the actual DAG input of its logical slot."""
    mapped={}
    selected=om.MSelectionList()
    selected.add(constraint)
    node=selected.getDependNode(0)
    aliases=set(cmds.parentConstraint(constraint,query=True,weightAliasList=True) or [])
    indices=cmds.getAttr(constraint+".target",multiIndices=True) or []
    for logical in indices:
        source=_source(om,f"{constraint}.target[{logical}].targetParentMatrix")
        if source.isNull or not source.node().hasFn(om.MFn.kDagNode):
            raise ValueError("Constraint target does not have a direct DAG parent-matrix input.")
        paths=om.MDagPath.getAllPathsTo(source.node())
        if len(paths)!=1:
            raise ValueError("Instanced constraint targets need a different workflow.")
        key=paths[0].fullPathName()
        if key in mapped:
            raise ValueError("A constraint target occupies more than one logical slot.")
        weight=_source(om,f"{constraint}.target[{logical}].targetWeight")
        if weight.isNull or weight.node()!=node or weight.name().partition(".")[2] not in aliases:
            raise ValueError("A target does not use an exact native alias on its own constraint.")
        mapped[key]={"plug":constraint+"."+weight.name().partition(".")[2],"logical_index":logical}
    if len(mapped)!=len(aliases):
        raise ValueError("Unexpected constraint weight aliases.")
    return mapped


def _capture(switch,bindings,helper,direct_target,require_free=True):
    cmds,om=_maya()
    if direct_target not in ("fk","ik"):
        raise ValueError("Choose whether the switch directly drives FK or IK.")
    if not isinstance(switch,str) or not re.fullmatch(r"[^.]+\.[A-Za-z][A-Za-z0-9_]*",switch):
        raise ValueError("Use an exact switch node and scalar channel.")
    node,attribute=switch.split(".")
    node=_one(cmds,node)
    switch=node+"."+attribute
    if (not cmds.attributeQuery(attribute,node=node,exists=True)
            or attribute not in (cmds.listAttr(node,userDefined=True) or [])
            or cmds.getAttr(switch,type=True) not in {"double","float"}
            or not cmds.attributeQuery(attribute,node=node,minExists=True)
            or not cmds.attributeQuery(attribute,node=node,maxExists=True)
            or cmds.attributeQuery(attribute,node=node,minimum=True)!=[0.0]
            or cmds.attributeQuery(attribute,node=node,maximum=True)!=[1.0]):
        raise ValueError("Choose a user-defined scalar switch with declared limits of 0 and 1.")
    value=cmds.getAttr(switch)
    if not math.isfinite(value) or not 0<=value<=1:
        raise ValueError("The switch's evaluated value is outside its supported range.")
    incoming=_source(om,switch)
    if not incoming.isNull and not om.MFnDependencyNode(incoming.node()).typeName.startswith("animCurve"):
        raise ValueError("The switch must be authored directly or driven by an animation curve.")
    if not isinstance(helper,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}",helper):
        raise ValueError("Choose a simple unused reverse-node name.")
    if require_free and cmds.objExists(helper):
        raise ValueError("The reverse-node name is already in use.")
    if not isinstance(bindings,list) or not 1<=len(bindings)<=12:
        raise ValueError("Provide one to twelve explicit parent-constraint bindings.")
    rows=[]
    for spec in bindings:
        if not isinstance(spec,dict) or set(spec)!={"constraint","fk","ik"}:
            raise ValueError("Each binding needs exact constraint, FK target and IK target names.")
        c,fk,ik=(_one(cmds,spec[k]) for k in ("constraint","fk","ik"))
        if cmds.nodeType(c)!="parentConstraint" or cmds.referenceQuery(c,isNodeReferenced=True):
            raise ValueError("Only editable local parent constraints are supported.")
        mapped=_destination_weights(cmds,om,c)
        if fk==ik or set(mapped)!={fk,ik}:
            raise ValueError("The constraint does not have exactly the reviewed FK and IK targets.")
        for row in mapped.values():
            plug=row["plug"]
            if require_free and (not cmds.getAttr(plug,settable=True) or not _source(om,plug).isNull):
                raise ValueError("A constraint weight already has a driver or lock: "+plug)
            row["value"]=cmds.getAttr(plug)
            if not math.isfinite(row["value"]):
                raise ValueError("A constraint weight is not finite: "+plug)
        rows.append({"constraint":c,"id":cmds.ls(c,uuid=True)[0],
                     "fk":dict(mapped[fk],path=fk,uuid=cmds.ls(fk,uuid=True)[0]),
                     "ik":dict(mapped[ik],path=ik,uuid=cmds.ls(ik,uuid=True)[0])})
    if len({row["id"] for row in rows})!=len(rows):
        raise ValueError("Do not list the same constraint twice.")
    return {"switch":switch,"switch_id":cmds.ls(node,uuid=True)[0],"value":value,
            "time":cmds.currentTime(query=True),"source":incoming.name() if not incoming.isNull else None,
            "helper":helper,"direct_target":direct_target,"bindings":rows}


def _fingerprint(state):
    return hashlib.sha256(json.dumps(state,sort_keys=True,allow_nan=False).encode()).hexdigest()


def preview_parent_constraint_switch(switch,bindings,helper,direct_target):
    state=_capture(switch,bindings,helper,direct_target)
    return {"ok":True,"read_only":True,"context_fingerprint":_fingerprint(state),**state}


def wire_parent_constraint_switch(switch,bindings,helper,direct_target,expected_context_fingerprint):
    cmds,om=_maya()
    state=_capture(switch,bindings,helper,direct_target)
    if _fingerprint(state)!=expected_context_fingerprint:
        raise ValueError("The switch, scene time or constraint targets changed after review.")
    created=None
    connected=[]
    undo=bool(cmds.undoInfo(query=True,state=True))
    if undo:
        cmds.undoInfo(openChunk=True,chunkName="Wire Parent Constraint FK Switch")
    try:
        created=cmds.createNode("reverse",name=helper,skipSelect=True)
        if created!=helper:
            raise RuntimeError("Maya did not create the exact reviewed helper.")
        cmds.connectAttr(state["switch"],created+".inputX")
        for row in state["bindings"]:
            for key in ("fk","ik"):
                source=state["switch"] if key==direct_target else created+".outputX"
                dest=row[key]["plug"]
                cmds.connectAttr(source,dest)
                connected.append((source,dest,row[key]["value"]))
        audit={"switch":switch,"bindings":bindings,"helper":helper,"direct_target":direct_target,"switch_id":state["switch_id"],
               "helper_id":cmds.ls(created,uuid=True)[0],"constraint_ids":[r["id"] for r in state["bindings"]]}
        if not inspect_parent_constraint_switch(audit)["ok"]:
            raise RuntimeError("The native wiring did not pass the post-edit check.")
        return {"ok":True,"audit":audit}
    except Exception:
        for source,dest,old in reversed(connected):
            if cmds.isConnected(source,dest):
                cmds.disconnectAttr(source,dest)
                cmds.setAttr(dest,old)
        if created and cmds.objExists(created):
            cmds.delete(created)
        raise
    finally:
        if undo:
            cmds.undoInfo(closeChunk=True)


def inspect_parent_constraint_switch(audit):
    cmds,om=_maya()
    direct=audit["direct_target"]
    s=_capture(audit["switch"],audit["bindings"],audit["helper"],direct,require_free=False)
    node=_one(cmds,audit["helper"])
    def connected(source,dest):
        return cmds.isConnected(source,dest,ignoreUnitConversion=True)
    other="ik" if direct=="fk" else "fk"
    rows=[{"constraint":r["constraint"],
           "fk":r["fk"]["plug"],"ik":r["ik"]["plug"],"fk_value":r["fk"]["value"],"ik_value":r["ik"]["value"],
           "bound":connected(s["switch"],r[direct]["plug"]) and connected(node+".outputX",r[other]["plug"])}
          for r in s["bindings"]]
    valid=(s["switch_id"]==audit["switch_id"] and cmds.nodeType(node)=="reverse"
           and cmds.ls(node,uuid=True)==[audit["helper_id"]]
           and [r["id"] for r in s["bindings"]]==audit["constraint_ids"]
           and connected(s["switch"],node+".inputX")
           and all(r["bound"] and abs(r[direct+"_value"]-s["value"])<1e-6
                   and abs(r[other+"_value"]-(1-s["value"]))<1e-6 for r in rows))
    return {"ok":valid,"weights":rows,"switch_value":s["value"]}
