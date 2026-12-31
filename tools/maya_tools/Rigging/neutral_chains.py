"""Non-destructive joint-only chains with neutral rotation channels."""
import hashlib
import math
import re


def _snapshot(joints):
    import maya.cmds as c
    import maya.api.OpenMaya as om
    if not 2 <= len(joints) <= 64 or any(not re.fullmatch(r'[a-zA-Z_]\w*', n) for n in joints):
        raise ValueError('Supply 2-64 unique unqualified joint names')
    paths = []
    matrices = []
    for name in joints:
        found = c.ls(name, long=True, type='joint') or []
        if len(found)!=1 or (paths and found[0].rsplit('|',1)[0]!=paths[-1]):
            raise ValueError('Select an unambiguous direct joint chain in parent-first order')
        paths.append(found[0])
        m = c.xform(found[0],q=True,ws=True,matrix=True)
        axes = [om.MVector(*m[i:i+3]) for i in (0,4,8)]
        if (not all(map(math.isfinite,m)) or any(abs(v.length()-1)>1e-7 for v in axes)
                or abs((axes[0]^axes[1])*axes[2]-1)>1e-10):
            raise ValueError('Resolve scale, shear or reflection before copying joints')
        matrices.append(m)
    return paths, matrices


def preview_neutral_chains(joints):
    import maya.cmds as c
    paths, matrices = _snapshot(joints)
    if set(c.ls(sl=True,long=True) or [])!=set(paths):
        raise ValueError('Select precisely the requested joints')
    if any(c.objExists(prefix+n) for prefix in ('IK_','FK_') for n in joints):
        raise ValueError('Destination names already exist')
    state = (paths, matrices, c.ls(paths,uuid=True), c.currentTime(q=True),c.currentUnit(q=True,linear=True))
    return dict(ok=True,read_only=True,context_fingerprint=hashlib.sha256(repr(state).encode()).hexdigest())


def inspect_neutral_chains(joints):
    import maya.cmds as c
    paths, original = _snapshot(joints)
    for prefix in ('IK_', 'FK_'):
        copies, matrices = _snapshot([prefix+n for n in joints])
        if copies[0].count('|')!=1:
            raise ValueError('Expected independent chain roots')
        for n, a, b in zip(copies,original,matrices):
            if (max(abs(x-y) for x,y in zip(a,b))>1e-6
                    or any(abs(x)>1e-7 for attr in ('.rotate','.rotateAxis') for x in c.getAttr(n+attr)[0])
                    or any(abs(x-int(i%5==0))>1e-7 for i,x in enumerate(c.getAttr(n+'.offsetParentMatrix')))):
                raise ValueError('Joint verification failed: '+n)
    return dict(ok=True,joints_created=2*len(paths))


def apply_neutral_chains(joints,expected_context_fingerprint):
    import maya.cmds as c
    if not c.undoInfo(q=True,state=True) or preview_neutral_chains(joints)['context_fingerprint']!=expected_context_fingerprint:
        raise ValueError('Enable undo and refresh the selected joint preview')
    paths, matrices = _snapshot(joints)
    roots=[]
    c.undoInfo(openChunk=True,chunkName='Create neutral chains')
    try:
        for prefix in ('IK_','FK_'):
            parent=None
            for name,m in zip(joints,matrices):
                node=c.createNode('joint',name=':'+prefix+name,skipSelect=True,**({'parent':parent} if parent else {}))
                if not parent:
                    roots.append(node)
                c.xform(node,ws=True,matrix=m)
                c.makeIdentity(node,apply=True,rotate=True)
                parent=node
        return inspect_neutral_chains(joints)
    except Exception:
        for root in roots:
            if c.objExists(root):
                c.delete(root)
        raise
    finally:
        c.undoInfo(closeChunk=True)
