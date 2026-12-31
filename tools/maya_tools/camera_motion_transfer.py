"""Bake rigid object motion onto an animated camera at integer frames."""
import hashlib
import math
import re


def _sample(subject, camera, start, end, guard=None, parent=None):
    import maya.cmds as c
    import maya.api.OpenMaya as om
    def exact(name):
        if not re.fullmatch(r'[\w:|]+', name):
            raise ValueError('Expected an exact transform name')
        nodes=c.ls(name,long=True,type='transform') or []
        if len(nodes)!=1:
            raise ValueError('Resolve transform '+name)
        return nodes[0]
    if type(start)!=int or type(end)!=int or not 0<=end-start<500:
        raise ValueError('Specify at most 500 consecutive frames')
    obj,cam=exact(subject),exact(camera)
    if obj.count('|')!=1 or cam.startswith(obj+'|') or obj==cam or set(c.ls(sl=True,long=True))!={obj,cam}:
        raise ValueError('Select the world-root mesh and an independent camera')
    if parent and exact(parent)!=cam.rsplit('|',1)[0]:
        raise ValueError('Camera parent changed')
    if guard and exact(guard) in (obj,cam):
        raise ValueError('Protected object overlaps edit targets')
    channels=['translate'+a for a in 'XYZ']+['rotate'+a for a in 'XYZ']
    state=[c.ls([obj,cam],uuid=True),obj,cam,start,end,c.currentUnit(q=True,linear=True),c.currentUnit(q=True,angle=True)]
    for node,kind in ((obj,'mesh'),(cam,'camera')):
        shapes=c.listRelatives(node,shapes=True,noIntermediate=True,fullPath=True) or []
        if len(shapes)!=1 or c.nodeType(shapes[0])!=kind or c.referenceQuery(node,isNodeReferenced=True):
            raise ValueError('Expected one editable '+kind)
        for attr in ('rotatePivot','scalePivot','rotateAxis','rotatePivotTranslate','scalePivotTranslate','shear','scale'):
            if any(abs(x-int(attr=='scale'))>1e-8 for x in c.getAttr(node+'.'+attr)[0]) or c.listConnections(node+'.'+attr,s=True,d=False):
                raise ValueError('Requires rigid transforms with default pivots and unit scales')
        if c.getAttr(node+'.rotateOrder') or not c.getAttr(node+'.inheritsTransform') or c.listConnections(node+'.offsetParentMatrix',s=True,d=False) or not om.MMatrix(c.getAttr(node+'.offsetParentMatrix')).isEquivalent(om.MMatrix(),1e-8):
            raise ValueError('Requires standard XYZ transforms')
        for attr in channels:
            plug=node+'.'+attr
            drivers=c.listConnections(plug,s=True,d=False) or []
            if not c.getAttr(plug,settable=True) or any(c.nodeType(d) not in ('animCurveTA','animCurveTL') or len(c.listConnections(d+'.output',s=False,d=True,plugs=True) or [])!=1 for d in drivers):
                raise ValueError('Resolve locked, driven or shared channel '+plug)
            state.append((drivers,c.keyframe(plug,q=True,tc=True),c.keyframe(plug,q=True,vc=True)))
    def matrix(node,attr,t):
        return om.MMatrix(c.getAttr(node+'.'+attr+'[0]',time=t))
    samples=[]
    for t in range(start,end+1):
        plane=matrix(obj,'worldMatrix',t)
        view=matrix(cam,'worldMatrix',t)
        inverse=matrix(cam,'parentInverseMatrix',t)
        local=view*plane.inverse()*inverse
        if not inverse.isEquivalent(om.MMatrix(),1e-8):
            axes=[om.MVector(*list(local)[i:i+3]) for i in (0,4,8)]
            if any(abs(v.length()-1)>1e-7 for v in axes) or abs(local.det3x3()-1)>1e-8:
                raise ValueError('Camera parent must be rigid')
        state.append((list(plane),list(view),list(inverse)))
        samples.append((t,local,plane*view.inverse()))
    return obj,cam,channels,samples,hashlib.sha256(repr(state).encode()).hexdigest()


def preview_transfer(subject,camera,start,end,guard=None,parent=None):
    *_,stamp=_sample(subject,camera,start,end,guard,parent)
    return dict(ok=True,read_only=True,context_fingerprint=stamp)


def apply_transfer(subject,camera,start,end,expected_context_fingerprint,guard=None,parent=None):
    import maya.cmds as c
    import maya.api.OpenMaya as om
    obj,cam,attrs,samples,stamp=_sample(subject,camera,start,end,guard,parent)
    if stamp!=expected_context_fingerprint or not c.undoInfo(q=True,state=True):
        raise ValueError('Refresh camera preview and enable undo')
    changed=False
    previous=None
    c.undoInfo(openChunk=True,chunkName='Bake rigid motion into camera')
    try:
        try:
            for t,local,relative in samples:
                angles=om.MTransformationMatrix(local).rotation()
                if previous is not None:
                    angles=angles.closestSolution(previous)
                previous=angles
                values=[om.MDistance(x).asUnits(om.MDistance.uiUnit()) for x in list(local)[12:15]]
                values.extend(om.MAngle(a).asUnits(om.MAngle.uiUnit()) for a in (angles.x,angles.y,angles.z))
                for node,row in ((obj,[0]*6),(cam,values)):
                    for attr,value in zip(attrs,row):
                        if not math.isfinite(value) or not c.setKeyframe(node,attribute=attr,time=t,value=value):
                            raise RuntimeError('Could not key '+attr)
                        changed=True
            for t,_,relative in samples:
                a=om.MMatrix(c.getAttr(obj+'.worldMatrix[0]',time=t))
                b=om.MMatrix(c.getAttr(cam+'.worldMatrix[0]',time=t))
                if not a.isEquivalent(om.MMatrix(),1e-6) or not b.inverse().isEquivalent(relative,1e-6):
                    raise RuntimeError('Camera-space verification failed at frame '+str(t))
        finally:
            c.undoInfo(closeChunk=True)
    except Exception:
        if changed and c.undoInfo(q=True,undoName=True)=='Bake rigid motion into camera':
            c.undo()
        raise
    return dict(ok=True,frames=len(samples))

def inspect_transfer(subject,camera,start,end,guard=None,parent=None):
    import maya.cmds as c
    import maya.api.OpenMaya as om
    obj,cam,_,samples,_=_sample(subject,camera,start,end,guard,parent)
    return dict(ok=all(om.MMatrix(c.getAttr(obj+'.worldMatrix[0]',time=t)).isEquivalent(om.MMatrix(),1e-6)
                       for t,_,_ in samples),frames=len(samples))
