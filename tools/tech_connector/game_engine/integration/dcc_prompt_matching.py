"""Recognize request wording and match a single stage against the supplied operation registry."""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Any


def is_ring_weight_request(text):
    if re.search(r'\b(?:transfer|copy|mirror|export|import)\b',text,re.I):
        return False
    return bool(re.search(r'\b(?:eyelids?|eye lids?|lip|lips|mouth|concentric)\b',text,re.I)
                and re.search(r'\b(?:weights?|weighting|skin|skinning)\b',text,re.I)
                and re.search(r'\b(?:rings?|loops?|radial|falloff)\b',text,re.I))


def is_painter_multi_operation_prompt(prompt: str) -> bool:
    """
        Recognize an ordered Painter authoring request before single-op routing.
    :param prompt: prompt
    :return: result
    """
    lower = str(prompt or "").lower()
    if not re.search(r"\b(?:substance\s+painter|substance_painter)\b", lower):
        return False
    material = bool(re.search(r"\b(?:apply|add|assign|use)\b.{0,32}\b(?:smart\s+)?material\b", lower))
    project = bool(re.search(r"\b(?:create|new|start)\b.{0,20}\bproject\b", lower))
    export = bool(re.search(r"\bexport\b.{0,24}\b(?:textures?|maps?)\b", lower))
    return material and (project or export)


def is_blender_process_export_prompt(prompt: str) -> bool:
    """
        Recognize a scene-preparation plus FBX-export request in Blender.
    :param prompt: prompt
    :return: result
    """
    lower = str(prompt or "").lower()
    return bool(
        re.search(r"\bblender\b", lower)
        and re.search(r"\b(?:clean|rename|apply\s+transforms?|freeze\s+transforms?|lods?|collision|material\s+slots?)\b", lower)
        and re.search(r"\bexport\b.{0,80}(?:\bfbx\b|\.fbx\b)", lower)
        and not re.search(r"\b(?:implement|write|code|script|function)\b", lower)
    )


_PRESERVATION_VERB = re.compile(r'\b(?:preserve|keep|restore|leave)\b', re.I)
_PRESERVATION_NOUN = re.compile(
    r'\b(?:import|export|render|rig|skin)\s+(?:settings|options|configuration|state|history)\b(?=\s*(?:[,;.!?]|$))',
    re.I,
)


def protect_dcc_preservation_nouns(text):
    """Keep option labels inside preservation prose from becoming new verbs.

    Only terminal noun phrases under an explicit preserve/keep/restore/leave
    clause are protected. "Import settings from a preset" remains an action.
    Callers restore these exact spans; the full request never loses a clause.
    """
    text = str(text or '')
    if not _PRESERVATION_VERB.search(text) or not _PRESERVATION_NOUN.search(text):
        return text, []
    spans = []
    import uuid
    prefix = 'TCPRESERVATIONNOUN' + uuid.uuid4().hex
    def sentence(match):
        value = match.group(0)
        head = _PRESERVATION_VERB.search(value)
        if head is None:
            return value
        def noun(found):
            token = prefix + str(len(spans)) + 'TOKEN'
            spans.append((token,found.group(0)))
            return token
        return value[:head.start()] + _PRESERVATION_NOUN.sub(noun, value[head.start():])
    # A decimal or extension is not a sentence boundary without whitespace.
    return re.sub(r'.+?(?:(?<=[.!?])(?=\s)|$)', sentence, text, flags=re.S), spans


# New objects do not require an implicit viewport selection. Add/assign
# and other edits may depend on one, even if they introduce new data.
DCC_NEW_OBJECT_VERBS = frozenset({"create", "build", "make", "generate", "model"})

DCC_CHANGE_REQUEST_VERBS = DCC_NEW_OBJECT_VERBS | frozenset({
    'fix', 'repair', 'save', 'reload', 'retarget', 'publish', 'rebuild', 'modify',
    'add', 'apply', 'change', 'update', 'remove', 'delete', 'bake', 'export', 'import',
    'merge', 'transfer', 'copy', 'swap', 'insert', 'rename', 'move', 'rotate', 'set', 'bind', 'skin',
    'duplicate', 'mirror', 'connect', 'disconnect', 'attach', 'detach', 'assign', 'enable', 'disable',
    'extrude', 'subdivide', 'bevel', 'unwrap', 'parent', 'unparent', 'animate',
    'compile', 'assemble', 'instantiate', 'construct', 'characterize',
})


def dcc_request_primary_verb(text: str) -> str:
    """Read a leading request verb, without treating temporal nouns as commands."""
    q = str(text or '').strip()
    host = r'(?:unreal(?:\s+engine)?|blender|maya|houdini|tech\s+connector|motion\s*builder|substance(?:\s+painter)?|3ds\s*max|unity|godot|gimp|photoshop)'
    prefix = rf'^(?:(?:in|using)\s+{host}\b[\s,:]*|{host}\b[\s,:]+|please[\s,:]+|(?:can|could|would)\s+you\s+|i\s+(?:need|want)\s+(?:you\s+)?to\s+)'
    for _ in range(4):
        stripped = re.sub(prefix, '', q, count=1, flags=re.I)
        if stripped == q: break
        q = stripped
    match = re.match(r'([a-z]+)\b', q, re.I)
    return match.group(1).casefold() if match else ''


def dcc_request_requires_change(text: str) -> bool:
    return dcc_request_primary_verb(text) in DCC_CHANGE_REQUEST_VERBS


def is_blender_bone_name_flip_request(text: str) -> bool:
    q = str(text or '').casefold()
    return bool(re.search(r'\b(?:swap|flip|reverse|correct|fix)\b',q)
        and re.search(r'\b(?:bones?|rig|armature)\b',q) and re.search(r'\b(?:names?|naming)\b',q)
        and re.search(r'\b(?:left|right)\b',q))


def dcc_observation_candidate(key: str) -> bool:
    """A non-project mutation may still export files, change UI or launch jobs."""
    return not re.search(
        r"^(?:navigation\.|.*\.(?:open|export|save|write|launch|run|execute|compile|record|load|import|submit)(?:_|$)|.*_ui$)",
        key)


def dcc_request_is_diagnostic(text: str) -> bool:
    """Identify diagnosis-only requests without authorizing an implicit fix."""
    q=str(text or '').strip()
    q=re.sub(r'^(?:in|using)\s+(?:unreal(?:\s+engine)?|blender|maya|houdini|tech\s+connector|motion\s*builder|substance(?:\s+painter)?|3ds\s*max|unity|godot|gimp|photoshop)\b[\s,:]*','',q,flags=re.I)
    q = re.sub(r'^(?:in|using)\s+(?:the\s+)?garden\b[\s,:]*', '', q, flags=re.I)
    q = re.sub(r'^(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?', '', q, flags=re.I)
    if not re.match(r'^(?:diagnose|inspect|audit|analy[sz]e|check|validate|profile|compare|trace|count|explain|why|'
                    r'(?:give|show)\s+me\s+(?:an?\s+)?(?:[\w-]+\s+){0,5}(?:analysis|check|audit|summary|report|overview|breakdown)|'
                    r'find\s+(?:out|why|which|what))\b', q, re.I):
        return False
    # "Explain what to replace" is a question. "Then replace it" is a
    # second instruction. Check sentence boundaries as well as conjunctions.
    q = re.sub(r"\bmake\s+no\s+(?:edits?|changes?)\b", "", q, flags=re.I)
    changes = DCC_CHANGE_REQUEST_VERBS | {"replace", "edit", "write", "generate", "run", "execute", "reorder"}
    return not re.search(r'(?:\b(?:and|then|also|but|next)\s+|[.?!,;:]\s+)(?:then\s+)?(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:'
                         + '|'.join(sorted(changes)) + r')\b', q, re.I)


@lru_cache(maxsize=4096)
def _normalized_operation_surface(surface: str) -> str:
    return re.sub(r'[^a-z0-9]+',' ',surface.lower()).strip()


def _dcc_prompt_to_operation_candidate(
    host: str,
    text: str,
    *,
    registry: dict[str, Any],
    decision: dict[str, Any] | None = None,
    problem_formulation: dict[str, Any] | None = None,
) -> str | None:
    """Resolve an explicit DCC operation only after problem formulation.

    Source-code questions such as "what file creates rig" must never become a
    live rig-creation operation merely because they contain the words
    "create rig".
    :param host: host
    :param text: text
    :param decision: decision
    :param problem_formulation: problem formulation
    :return: result
    """
    q = (text or "").lower()
    decision = dict(decision or {})
    formulation = dict(
        problem_formulation
        or decision.get("problem_formulation")
        or {}
    )
    action_mode = str(formulation.get("action_mode") or "")
    deliverables = set(str(item) for item in formulation.get("deliverables") or [])

    if not formulation:
        try:
            from tech_connector.services.reasoning.problem_formulation_service import build_problem_formulation
            formulation = build_problem_formulation(
                text,
                decision,
                context={
                    "host": host,
                    "active_file": decision.get("active_file") or "",
                    "conversation_entities": decision.get("conversation_entities") or {},
                    "context_momentum": decision.get("context_momentum") or {},
                },
            ).to_dict()
            action_mode = str(formulation.get("action_mode") or "")
            deliverables = set(str(item) for item in formulation.get("deliverables") or [])
        except Exception:
            formulation = {}

    source_question = bool(
        re.match(r"^\s*(what|which|where|find|show|list|identify|explain)\b", q)
        and re.search(r"\b(file|files|function|functions|method|methods|class|classes|code|source|implementation)\b", q)
    )
    guidance_question = bool(
        re.match(r"^\s*(?:explain|describe|teach|tell\s+me|how\s+(?:do|can|would|should))\b", q)
    )
    # Read-only host queries still resolve to registered DCC operations. Only
    # source-code questions and non-executable design/understanding requests
    # are excluded here.
    if action_mode == "design" or source_question or guidance_question:
        return None
    if deliverables.intersection({"files", "functions", "methods", "classes", "explanation", "function_design"}):
        return None
    if re.match(r"^\s*(?:do\s+not|don't|dont|never)\b", q):
        return None

    if host == "maya" and ("template" in q or "quadruped" in q or "biped" in q
                           or "legged" in q):
        from .dcc_operation_arguments import maya_template_request

        try:
            template = maya_template_request(text)
        except ValueError:
            return None
        if template:
            return template[0]

    # Every registered operation has a scene-independent, deterministic prompt
    # surface.  This is intentionally checked only after source/design questions
    # are excluded: an exact label or key is an explicit execution request, not
    # permission to turn a question about implementation into a host mutation.
    # Host-specific conversational rules below remain the preferred path for
    # casual wording and parameter extraction.
    compact_query = re.sub(r"[^a-z0-9]+", " ", q).strip()
    padded_query=' '+compact_query+' '
    full_description_matches: list[tuple[int, str]] = []
    for operation_key, operation in registry.items():
        description = _normalized_operation_surface(str(operation.description or ''))
        if description and ' '+description+' ' in padded_query:
            full_description_matches.append((len(description), operation_key))
    if full_description_matches:
        longest = max(length for length, _key in full_description_matches)
        winners = {key for length, key in full_description_matches if length == longest}
        if len(winners) == 1:
            return next(iter(winners))
    exact_key_matches = [
        operation_key for operation_key in registry
        if str(operation_key).lower() in q and re.search(
            rf"(?<![a-z0-9_]){re.escape(str(operation_key).lower())}(?![a-z0-9_])",
            q,
        )
    ]
    if len(exact_key_matches) == 1:
        return exact_key_matches[0]
    explicit_matches: list[str] = []
    for operation_key, operation in registry.items():
        key_text = _normalized_operation_surface(str(operation_key))
        label_text = _normalized_operation_surface(str(operation.label or ''))
        if (
            (label_text and ' '+label_text+' ' in padded_query)
            or (key_text and ' '+key_text+' ' in padded_query)
        ):
            explicit_matches.append(operation_key)
    if len(set(explicit_matches)) == 1:
        return explicit_matches[0]
    if host == "maya":
        if re.search(r"\b(?:run|execute|call)\b", q) and re.search(r"```(?:python|py)\s*\n", text or "", re.IGNORECASE):
            return "script.run"
        if re.search(r"\b(?:create|build|make)\b", q) and re.search(r"\brigged\s+(?:transfer\s+)?proxy\b", q):
            return "pipeline.create_rigged_proxy"
        if (re.search(r'\b(?:merge|update|apply|import)\b',q) and re.search(r'\bFBX\b',q,re.I)
                and re.search(r'\banimation\b|\bmotion\b',q) and re.search(r'\breferenced?\b|\bnamespace\b',q)
                and (re.search(r'\b(?:merge|update|apply)\b',q) or re.search(r'\breferenced?\b',q))
                and not re.search(r'\b(?:new|fresh|separate)\s+namespace\b',q)
                and not re.search(r'\bretarget\b|\bcontrol\s+rig\b',q)):
            return 'animation.merge_reference_fbx'
        if (re.search(r"\b(report|show|list|inspect|find|what|which|get|check|determine)\b", q)
                and re.search(r"\b(animation|keyframe|clip)\b", q)
                and (re.search(r"\b(frame|range|timing)\b", q)
                     or re.search(r"\bfirst\b.*\blast\b", q))):
            return "animation.inspect_range"
        if (re.search(r"\b(scan|inspect|audit)\b", q)
                and re.search(r"\b(facial|face)\b", q)
                and re.search(r"\b(rig|controls?|ctrls?)\b", q)):
            return "maya.scan_facial_rig"
        if re.search(
            r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\s+(?:for\s+)?"
            r"[A-Za-z_][A-Za-z0-9_:|.-]*\s+"
            r"(?:translate|location|rotation|rotate|scale)\s+[xyz]\s+(?:to|=)\s*"
            r"-?\d+(?:\.\d+)?\s+(?:at|on)\s+(?:(?:the\s+)?(?:first|last)\s+frame|frame\s+\d+)\b", q
        ):
            return "animation.set_key"
        if (re.search(r"\b(frame selected|frame selection|zoom selected|focus selected|frame\s+[A-Za-z_:|][A-Za-z0-9_:|.-]*)\b", q)
                and not re.search(r"\bexport\s+anim(?:ation)?\b|\banim_export\b", q)):
            return "navigation.frame_selection"
        if re.search(r"\b(what|which|list|show|get|report)\b", q) and re.search(r"\b(selection|selected|currently selected)\b", q):
            return "scene.ls"
        if re.search(r"\b(what|which|list|show|find|get|report)\b", q) and re.search(
            r"\b(mesh|meshes|camera|cameras|light|lights|constraint|constraints|control|controls|ctrl|ctrls|locator|locators|curve|curves|node|nodes|transform|transforms|material|materials|shader|shaders)\b",
            q,
        ):
            return "scene.ls"
        if re.search(r"\b(what|which|list|show|find|get|first)\b", q) and re.search(r"\b(bone|bones|joint|joints|skeleton)\b", q):
            return "scene.list_joints"
        if re.search(r"\b(open|show)\s+(outliner|node editor|graph editor|hypershade|script editor|connection editor|attribute editor|channel box)\b", q):
            return "navigation.open_panel"
        if re.search(r"\b(create|make|new|add)\s+(?:a\s+|an\s+)?locator\b", q):
            return "scene.create_locator"
        if re.search(r"\b(create|make|new|add)\b", q) and re.search(r"\b(control|ctrl|nurbs\s+circle|circle\s+control)\b", q):
            return "scene.create_control"
        if re.search(r"\b(select|highlight)\s+([A-Za-z0-9_:|.,\s-]+)\b", q) and "selection" not in q:
            return "scene.select"
        if re.search(r"\b(connect|wire|link)\b", q) and re.search(r"[A-Za-z_][A-Za-z0-9_:|.-]*\.[A-Za-z_][A-Za-z0-9_]*", text or ""):
            return "node.connect_attr"
        if re.search(r"\b(disconnect|unwire|unlink)\b", q) and re.search(r"[A-Za-z_][A-Za-z0-9_:|.-]*\.[A-Za-z_][A-Za-z0-9_]*", text or ""):
            return "node.disconnect_attr"
        if re.search(r"\b(parent|orient|point|scale|aim)\s+(constraint|constrain|constrian|consrain)\b", q):
            return "constraints.create"
        if re.search(r"\b(move|translate|offset|nudge)\b", q) and re.search(r"\b[A-Za-z_][A-Za-z0-9_:|.-]*\b", text or ""):
            return "scene.move"
        if re.search(r"\b(create|make|new)\s+(?:a\s+|an\s+)?(?:[a-z]+\s+){0,2}(material|shader)\b", q):
            return "material.create"
        if re.search(r"\b(assign|apply|set)\s+(material|shader)\b", q):
            return "material.assign"
        if re.search(r"\b(set|change|edit)\s+.*\b(material|shader)\s+.*\b(color|colour)\b", q):
            return "material.set_color"
        if re.search(r"\b(bind skin|skin bind|smooth bind|bind)\b", q) and re.search(r"\b(skin|mesh|joint|joints|influence|influences)\b", q):
            return "skin.bind"
        if re.search(r"\b(add influence|add joint influence)\b", q):
            return "skin.add_influence"
        if re.search(r"\b(remove influence|remove joint influence)\b", q):
            return "skin.remove_influence"
        if re.search(r"\b(set|paint|edit|change)\s+.*\b(weight|weights|skinPercent|skin percent)\b", q):
            return "skin.set_weights"
        if re.search(r"\b(openmaya|open maya|maya\.api\.openmaya|maya\.openmaya|om\.|om2\.)\b", q):
            return "api.call"
        if re.search(r"\b(maya python|python script|run script|execute script|script editor)\b", q):
            return "script.run"
        if re.search(r"\b(maya\.cmds|cmds\.|api call|call api|python api)\b", q):
            return "api.call"
        if re.search(r"\b(maya_tools\.|tool call|call tool|run tool)\b", q):
            return "tool.call"
        if (
            (
                "create_rig" in q
                or re.search(r"\b(?:create|make|build)\s+(?:a\s+)?rig\b", q)
                or re.search(r"\b(?:create|make|build)\s+(?:a\s+)?(?:full\s+)?(?:biped\s+)?control\s+rig\b", q)
                or re.search(r"\b(?:rig|rigging)\s+(?:the\s+)?(?:current|open|selected|biped|template|skeleton)\b", q)
                or "create control rig" in q
                or "build control rig" in q
            )
            and re.search(r"\b(run|execute|call|create|build|make)\b", q)
            and not re.search(r"^\s*(what|which|where|find|show|list|identify|explain)\b", q)
        ):
            return "rigging.create_rig"
        if is_ring_weight_request(q):
            return 'rigging.preview_ring_weights'
        if re.search(r'\b(?:transfer|copy)\b',q) and re.search(r'\b(?:skin|weights|skinning)\b',q):
            if re.search(r'\b(?:selected|unselected)\s+(?:[\w-]+\s+){0,4}(?:vertices|verts|components)\b|\bvertex_indices\b',q):
                return 'rigging.preview_selected_skin_transfer' if re.search(r'\bpreview\b',q) else 'rigging.transfer_selected_skin_weights'
            return 'rigging.preview_skin_transfer' if re.search(r'\bpreview\b',q) else 'rigging.transfer_skin_weights'
        if re.search(r'\b(?:repair|fix|correct)\b',q) and re.search(r'\b(?:skin|skinning|weights|deformations?)\b',q):
            return 'rigging.preview_skin_repair' if re.search(r'\bpreview\b',q) else 'rigging.repair_skin_from_poses'
        if re.search(r'\b(?:pose tests?|test (?:skin|deformation|poses?))\b',q):
            return 'rigging.test_skin_poses'
        if re.search(r'\b(?:inspect|audit|check)\b',q) and re.search(r'\b(?:skin|weights|skinning)\b',q):
            if re.search(r'\b(?:topology|deletecomponent\w*|component (?:mapping|indices|history))\b',q):
                return 'rigging.inspect_skin_topology'
            return 'rigging.inspect_skin'
        if re.search(r'\bpreview\b',q) and re.search(r'\b(?:skin|weights|skinning)\b',q):
            return 'rigging.preview_skin'
        if "auto_skinner" in q or "auto skin" in q or "skin weights" in q or "skinning" in q or "smooth skin" in q:
            return "rigging.auto_skinner"
        if (
            re.search(r"\b(?:transfer|retarget|retargeting|bake|bring)\b", q)
            and re.search(r"\b(?:fbx|mocap|animation)\b", q)
            and re.search(r"\b(?:control\s*rig|(?:maya|animator|rig)\s+controls?)\b", q)
            and re.search(r"\bexport\b.{0,40}\b(?:engine|baked|skeleton)\s+fbx\b", q)
        ):
            return "animation.fbx_to_engine"
        if (
            re.search(r"\b(?:transfer|retarget|retargeting|bake|bring)\b", q)
            and re.search(r"\b(?:fbx|mocap|animation)\b", q)
            and re.search(r"\b(?:control\s*rig|(?:maya|animator|rig)\s+controls?)\b", q)
        ):
            return "animation.fbx_to_control_rig"
        if re.search(r"\b(retarget|retargeting)\b", q) and re.search(r"\b(hik|human\s*ik|fbx|animation)\b", q):
            return "animation.hik_retarget"
        if (re.search(r"\b(import|load|merge)\b", q)
                and re.search(r"\bfbx\b", q)
                and not re.search(r"\bexport\b", q)):
            return "io.import_fbx"
        if "export anim" in q or "anim_export" in q or "export animation" in q:
            return "animation.export"
        if any(term in q for term in ("cube", "sphere", "cylinder", "cone", "plane", "torus", "primitive")):
            return "modeling.create_primitive"
    elif host == "blender":
        if is_blender_bone_name_flip_request(q):
            return 'rigging.rename_bones' if dcc_request_requires_change(text) else 'rigging.preview_bone_rename'
        if re.search(r'\bbake\b',q):
            # Baking a material/normal/lightmap is a different API and workflow.
            # Ambiguous bare "bake" goes through discovery instead of guessing.
            if (re.search(r'\b(?:animation|motion|keyframes?|rig|armature|ik|constraints?|pose|action)\b',q)
                    and not re.search(r'\b(?:textures?|materials?|normal\s+(?:maps?|detail)|lightmaps?|light\s+maps?|roughness|base\s+colou?r|high[- ]poly)\b',q)):
                return 'animation.bake'
            return None
        if re.search(r"\b(?:build|create|make|remake|update)\b", q) and re.search(
            r"\bprocedural\s+wall\b|\bwall\b.{0,80}\b(?:height|thickness|style|shape|curve|geometry nodes?)\b",
            q,
        ):
            return "modeling.create_procedural_wall"
        if re.search(r"\b(bpy\.|blender python|python script|run script|execute script)\b", q):
            if re.search(r"\bbpy\.[A-Za-z_][A-Za-z0-9_.]*\b", text or "") and not re.search(r"\b(code|script)\s*[:=]", q):
                return "api.call"
            return "script.run"
        if re.search(r"\b(?:build|create|make|remake)\b", q) and re.search(
            r"\b(?:control\s+rig|rig\s+controls?|controls?\s+for\s+(?:the\s+)?(?:imported\s+)?(?:rig|character|armature))\b", q
        ):
            return "rigging.build_control_rig_from_import"
        if re.search(r"\b(?:keyframes?|(?:insert|add)\s+(?:a\s+)?keys?|(?:set|change|edit|update)\s+[^.!?]{0,60}\bkey)\b", q):
            return "animation.set_key"
        if re.search(r"\b(frame selected|frame selection|zoom selected|focus selected|frame\s+[A-Za-z_][A-Za-z0-9_.-]*)\b", q):
            return "navigation.frame_selection"
        if re.search(r"\b(select|highlight)\s+([A-Za-z0-9_. ,'-]+)\b", q) and "selection" not in q:
            return "scene.select"
        if re.search(r"\b(create|make|new)\s+(?:a\s+|an\s+)?(?:[a-z]+\s+){0,2}(material|shader)\b", q):
            return "material.create"
        if re.search(r"\b(assign|apply|set)\s+(material|shader)\b", q):
            return "material.assign"
        if re.search(r"\b(set|change|edit)\s+.*\b(color|colour)\b", q):
            return "material.set_color"
        if re.search(r"\bexport\b.{0,120}\bfbx\b|\bsave\s+as\s+fbx\b", q):
            return "io.export_fbx"
        if any(re.search(rf"\b{term}\b", q) for term in ("cube", "sphere", "cylinder", "cone", "plane", "torus", "primitive")):
            return "modeling.create_primitive"
        if "render" in q or "screenshot" in q or "capture viewport" in q:
            return "render.render_scene"
        if "import fbx" in q or "load fbx" in q or "open fbx" in q:
            return "io.import_fbx"
    elif host == "substance_painter":
        if "create_project" in q or "create project" in q or "new project" in q:
            return "project.create"
        if "export texture" in q or "export textures" in q or "export maps" in q:
            return "textures.export"
        if "apply material" in q or "apply smart material" in q or "set material" in q:
            return "material.apply"
    elif host == "motionbuilder":
        if "create_character" in q or "create character" in q or "characterize" in q:
            return "character.create_character"
        if "plot anim" in q or "plot animation" in q or "bake anim" in q or "bake animation" in q:
            return "character.plot_animation"
        if "import fbx" in q or "load fbx" in q or "open fbx" in q or "merge fbx" in q:
            return "io.import_fbx"
        if "export fbx" in q or "save fbx" in q or "save scene as fbx" in q:
            return "io.export_fbx"
    elif host == "unity":
        if "import fbx" in q or "load fbx" in q or "bring in fbx" in q:
            return "assets.import_fbx"
        if "create prefab" in q or "make prefab" in q:
            return "prefab.create"
        if "create material" in q or "make material" in q:
            return "material.create"
        if "add prefab" in q or "instantiate prefab" in q or "spawn prefab" in q:
            return "scene.add_prefab"
    elif host == "houdini":
        if re.search(r"\b(hou\.|houdini python|python script|run script|execute script)\b", q):
            return "script.run"
        if re.search(r"\b(hou\.node|node\.parm|createNode|set_parm|setparm)\b", q):
            return "api.call"
        if re.search(r"\b(select|highlight)\s+([A-Za-z0-9_./]+)\b", q) and "selection" not in q:
            return "scene.select"
        if re.search(r"\b(list|show|display|scan)\s+(nodes?|objects?|networks?|scene)\b", q):
            return "scene.list"
        if re.search(r"\b(create|make|new|add)\s+(?:a\s+|an\s+)?(?:node|geo|sop|dop|rop|cop|vop|lop|material|mat|light|camera|rig|object)\b", q):
            return "node.create"
        if re.search(r"\b(set|change|edit|modify)\s+(param|parameter|parm)\b", q) or re.search(r"\bset parm\b", q):
            return "node.set_parm"
        if re.search(r"\b(connect|wire|link)\s+(nodes?|sops?|networks?)\b", q):
            return "node.connect"
        if "import geo" in q or "import obj" in q or "import fbx" in q or "load geo" in q or "load file" in q:
            return "geometry.import"
        if "export geo" in q or "save geo" in q or "write geo" in q:
            return "geometry.export"
        if "render" in q or "submit render" in q or "cook rop" in q:
            return "render.submit"
        if "simulation" in q or "sim" in q or "dop" in q or "flip" in q or "pyro" in q or "vellum" in q:
            return "simulation.run"
        if re.search(r"\b(create|make|new)\s+(material|shader|principled)\b", q):
            return "material.create"
        if re.search(r"\b(assign|apply|set)\s+(material|shader)\b", q):
            return "material.assign"
        if "export usd" in q or "save usd" in q or "usd" in q:
            return "usd.export"
    return None
