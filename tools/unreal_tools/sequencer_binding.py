"""Repair a single broken classic Sequencer actor reference by exact name."""

from hashlib import sha256
import json
import re

import unreal


def _resolve(sequence_path, binding_name, actor_name):
    if not isinstance(sequence_path, str) or not re.fullmatch(
        r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?", sequence_path
    ):
        raise ValueError("Use an exact /Game level sequence asset path.")
    if any(not isinstance(name,str) or not 0<len(name)<=100 or any(c in name for c in "\r\n*?")
           for name in (binding_name,actor_name)):
        raise ValueError("Use exact binding and actor names; patterns are not supported.")
    lib=getattr(unreal,"AIStudioBridgeSequencerLibrary",None)
    if lib is None:
        raise RuntimeError("The loaded Tech Connector Unreal plugin does not yet contain the targeted Sequencer repair.")
    if not unreal.EditorAssetLibrary.does_asset_exist(sequence_path):
        raise ValueError("The named level sequence asset does not exist.")
    sequence=unreal.EditorAssetLibrary.load_asset(sequence_path)
    if not isinstance(sequence,unreal.LevelSequence) or sequence.get_path_name().split(".")[0]!=sequence_path.split(".")[0]:
        raise ValueError("The named asset is not the exact level sequence.")
    matches=[b for b in sequence.get_possessables() if str(b.get_display_name())==binding_name or str(b.get_name())==binding_name]
    if len(matches)!=1:
        raise ValueError("The exact binding name is missing or not unique.")
    actors=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    candidates=[a for a in actors.get_all_level_actors() if actor_name in (a.get_actor_label(),a.get_name(),a.get_path_name())]
    if len(candidates)!=1:
        raise ValueError("The replacement actor name is missing or ambiguous in the current editor world.")
    binding=matches[0]
    return lib,sequence,binding.get_id().export_text(),candidates[0]


def _inspect(lib,sequence,binding_id,actor):
    result=json.loads(lib.inspect_actor_possessable(sequence,binding_id,actor))
    if result.get("ok") is not True:
        raise ValueError(result.get("reason") or "Unable to inspect the exact actor binding.")
    return result


def _fingerprint(sequence_path,binding_name,actor_name,result):
    return sha256(json.dumps([sequence_path,binding_name,actor_name,result],sort_keys=True,separators=(",",":")).encode()).hexdigest()


def preview_actor_binding_repair(sequence_path,binding_name,actor_name):
    """Read-only preview for exactly one unresolved compatible binding and actor."""
    resolved=_resolve(sequence_path,binding_name,actor_name)
    result=_inspect(*resolved)
    if not result.get("repairable"):
        raise ValueError("The binding is already live or the actor is used by a different binding.")
    return {**result,"read_only":True,"context_fingerprint":_fingerprint(sequence_path,binding_name,actor_name,result)}


def repair_actor_binding(sequence_path,binding_name,actor_name,expected_context_fingerprint):
    """Restore the reference of an existing binding. Never save the level or asset."""
    resolved=_resolve(sequence_path,binding_name,actor_name)
    result=_inspect(*resolved)
    if not result.get("repairable") or _fingerprint(sequence_path,binding_name,actor_name,result)!=expected_context_fingerprint:
        raise ValueError("The actor or binding is no longer the exact broken target verified during planning.")
    lib,seq,bid,actor=resolved
    after=json.loads(lib.restore_broken_actor_possessable(seq,bid,actor,result["fingerprint"]))
    if after.get("ok") is not True:
        raise RuntimeError(after.get("reason") or "The actor reference was not restored.")
    return {"ok":True,"audit":{"sequence_path":sequence_path,"binding_name":binding_name,"actor_name":actor_name,
                                "binding_id":result["binding_id"],"actor_path":result["actor_path"]},
            "matched":after.get("matched") is True,"saved":False}


def inspect_actor_binding_repair(audit):
    """Independently resolve the original binding ID and its single native actor reference."""
    result=_inspect(*_resolve(audit["sequence_path"],audit["binding_name"],audit["actor_name"]))
    return {**result,"ok":(result.get("matched") is True and result["binding_id"]==audit["binding_id"]
                           and result["actor_path"]==audit["actor_path"])}
