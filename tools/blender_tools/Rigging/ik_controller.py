"""Group independent, non-stretch two-link IK targets under one empty."""
import hashlib


def _resolve(armature, controller, count, attached=False):
    import bpy
    bpy.context.view_layer.update()
    rig,ctrl=(bpy.context.scene.objects[n] for n in (armature,controller))
    if rig.type!='ARMATURE' or ctrl.type!='EMPTY' or not 2<=count<=32:
        raise ValueError('Choose an armature and an independent empty')
    if ctrl.parent or ctrl.constraints or ctrl.animation_data or ctrl.matrix_world.to_scale().length_squared<1e-10:
        raise ValueError('Use an independent unanimated controller')
    targets=[]
    bones=set()
    state=[bpy.context.scene.frame_current]
    def snapshot(obj):
        return (obj.name,obj.as_pointer(),tuple(tuple(row) for row in obj.matrix_world))
    state.extend([snapshot(rig),snapshot(ctrl)])
    for bone in rig.pose.bones:
        for ik in bone.constraints:
            if ik.type!='IK' or ik.mute or not ik.influence:
                continue
            target=ik.target
            if (not bone.parent or ik.chain_count!=2 or ik.use_stretch or ik.influence!=1 or
                    not target or target.type!='EMPTY' or target==ctrl or target in targets or
                    target.parent!=(ctrl if attached else None) or target.constraints or target.animation_data or
                    target.library or target.override_library or target.children or ik.subtarget or not ik.use_tail):
                raise ValueError('Use separate editable empty targets with full non-stretch two-bone IK')
            if bones.intersection((bone.name,bone.parent.name)):
                raise ValueError('IK chains overlap')
            bones.update((bone.name,bone.parent.name))
            if (rig.matrix_world @ bone.tail-target.matrix_world.translation).length>0.001:
                raise ValueError('Resolve detached IK tips before grouping')
            state.append((snapshot(target),bone.name,bone.parent.name,tuple(bone.parent.head),tuple(bone.tail)))
            targets.append(target)
    if len(targets)!=count or any((a.matrix_world.translation-b.matrix_world.translation).length<1e-6
                                   for i,a in enumerate(targets) for b in targets[:i]):
        raise ValueError('Expected distinct sockets for every requested leg')
    return ctrl,targets,hashlib.sha256(repr(state).encode()).hexdigest()


def preview_ik_controller(armature,controller,count):
    _,targets,stamp=_resolve(armature,controller,count)
    return dict(ok=True,read_only=True,targets=[o.name for o in targets],context_fingerprint=stamp)


def inspect_ik_controller(armature,controller,count):
    _,targets,_=_resolve(armature,controller,count,True)
    return dict(ok=True,targets=[o.name for o in targets])


def apply_ik_controller(armature,controller,count,expected_context_fingerprint):
    import bpy
    ctrl,targets,stamp=_resolve(armature,controller,count)
    if stamp!=expected_context_fingerprint:
        raise ValueError('IK context changed. Preview again.')
    inverse=ctrl.matrix_world.inverted()
    old=[(o,o.matrix_parent_inverse.copy(),o.matrix_world.copy()) for o in targets]
    try:
        for obj in targets:
            obj.parent=ctrl
            obj.matrix_parent_inverse=inverse
        result=inspect_ik_controller(armature,controller,count)
        if any(abs(a-b)>1e-5 for obj,_,world in old for u,v in zip(obj.matrix_world,world) for a,b in zip(u,v)):
            raise RuntimeError('Socket transform changed')
        return result
    except Exception:
        for obj,previous,_ in old:
            obj.parent=None
            obj.matrix_parent_inverse=previous
        bpy.context.view_layer.update()
        raise
