"""Complete literal requests compiled into the existing reviewed action system.

Only registry-owned parsers participate. A lexical tool match is not a proof
that a request is covered; unconsumed text always returns to the model planner.
"""
from __future__ import annotations

import importlib
import json
import math
import re


def live_sculpt_bindings(text):
    """Extract explicit ordered mesh/percentage pairs and counted signed driver ranges."""
    if not re.search(r'\b(?:sculpts?|sculpting|blend[ -]?shapes?)\b',text,re.I):
        return []
    if re.search(r"\b(?:not|never|except|instead|avoid|without|don't|exclude|excluding|unless|explain|describe|if|why|how|could|would)\b",text,re.I):
        return []
    if not re.search(r'\b(?:set up|setup|build|create|propagate|apply|connect|drive)\b',text,re.I):
        return []
    name=r'[a-z_][a-z0-9_:]{0,95}'
    pct=r'\d{1,3}(?:\.\d{1,5})?\s*%'
    sep=r'(?:\s*,\s*(?:and\s+)?|\s+and\s+)'
    rows={}
    for match in re.finditer(
            rf'\bfrom\s+({name})\s+to\s+({name}(?:{sep}{name}){{0,31}})\s+'
            rf'(?:at|with)\s+({pct}(?:{sep}{pct}){{0,31}})(?:\s+of (?:future )?edits)?'
            rf'(\s+respectively)?(?=\s*(?:[.;]|$))',text,re.I):
        source,targets,amounts,ordered=match.groups()
        targets=re.split(sep,targets,flags=re.I)
        amounts=[float(v.strip()[:-1])/100 for v in re.split(sep,amounts,flags=re.I)]
        if len(targets)!=len(amounts) or (len(targets)>1 and not ordered):
            return []
        for dest,w in zip(targets,amounts):
            if not 0<w<=1 or source==dest or dest in rows:return []
            rows[dest]={source:w}
    for match in re.finditer(
            rf'\b(?:making|make)\s+({name})\s+(?:automatically\s+)?(subtract|add)\s+'
            r'(?:future\s+)?edits\s+(?:to|from)\s+all\s+(\d{1,2})\s+(?:primary\s+)?sculpts?\s+'
            r'([a-z_][a-z0-9_:]{0,80}?)(\d{1,6})\s+through\s+([a-z_][a-z0-9_:]{0,80}?)(\d{1,6})'
            r'\s+at full strength(?=\s*(?:[.;]|$))',text,re.I):
        dest,sign,count,prefix,start,end_prefix,end=match.groups()
        width=len(start) if start.startswith('0') else 1
        if (prefix!=end_prefix or int(end)-int(start)+1!=int(count) or not 1<=int(count)<=64
                or str(int(end)).zfill(width)!=end or dest in rows):return []
        rows[dest]={prefix+str(i).zfill(width):(-1.0 if sign.lower()=='subtract' else 1.0)
                    for i in range(int(start),int(end)+1)}
    if any(set(weights).intersection(rows) for weights in rows.values()):return []
    return [dict(destination=dest,sources=weights) for dest,weights in rows.items()]


def registered_number_list_bindings(text, operation):
    """Read explicit lists only after registry-declared phrases; never infer ranges."""
    markers = (getattr(operation, 'invocation_contract', {}) or {}).get('literal_number_lists') or {}
    number = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
    sequence = number + r'(?:\s*(?:,\s*(?:and\s+)?|and\s+)' + number + r'){1,31}'
    output = {}
    for field, names in markers.items():
        if field not in (*operation.required, *operation.optional) or not isinstance(names, list):
            continue
        found = []
        for name in names:
            if not isinstance(name, str) or not name.strip():
                continue
            phrase = r'\s+'.join(re.escape(part) for part in name.split())
            pattern = r'\b' + phrase + r'\b\s*[:=]?\s*(\[\s*' + number + r'(?:\s*,\s*' + number + r'){0,31}\s*\]|' + sequence + r')(?![\w.%])'
            for match in re.finditer(pattern, str(text or ''), re.I):
                remainder = str(text or '')[match.end():]
                if (re.match(r'\s*,|\s+and\s+' + number, remainder, re.I) or
                        re.match(r'\s*(?:%|(?:cm|mm|m|deg|degrees?|radians?|px|frames?|seconds?|s)\b)', remainder, re.I)):
                    continue  # Never bind a valid prefix of a longer/qualified list.
                values = [float(value) for value in re.findall(number, match[1])]
                if all(math.isfinite(value) for value in values):
                    found.append({'values':values, 'request_fragment':match[0]})
        if found and all(item['values'] == found[0]['values'] for item in found):
            output[field] = found[0]
    return output


def blender_bone_rename_literals(text, candidates=()):
    """Bind a side-name operation to literal scope and observed armature identity."""
    from tech_connector.game_engine.integration.dcc_operation_service import is_blender_bone_name_flip_request
    if not is_blender_bone_name_flip_request(text):
        return {}
    params={'mode':'flip_sides','name_map':None,'bone_names':None,'strip_digits':False,
            'selected_only':bool(re.search(r'\bselected\s+(?:[\w-]+\s+){0,3}bones?\b',text,re.I))}
    strip=re.search(r'\bstrip_digits\s*[:=]\s*(true|false)\b',text,re.I)
    if strip:params['strip_digits']=strip.group(1).lower()=='true'
    targets=set()
    for row in candidates:
        value=row.get('value') or {}
        if (row.get('kind')=='dcc_development_context' and row.get('source')=='live_dcc_development_context'
                and isinstance(value,dict) and value.get('host')=='blender' and value.get('ok') and value.get('safe_to_bind')):
            targets.update(obj['identity']['name'] for obj in value.get('objects') or []
                           if obj.get('type')=='ARMATURE' and obj.get('identity',{}).get('name'))
    if len(targets)==1:params['armature_name']=next(iter(targets))
    return params


def skin_literal_parameters(text):
    """Bind explicit skin/pose literals; never infer scene joint names or poses."""
    params={}
    mesh=re.search(r'\b(?:existing\s+)?mesh\s+[\"\x27`]?([A-Za-z_|:][\w|:]*)',text,re.I)
    if mesh:params['mesh_name']=mesh.group(1)
    influences=re.search(r'\binfluence_joints\s*[:=]?\s*\[([^\]]+)\]',text)
    if influences:
        names=[n.strip().strip('\"\x27') for n in influences.group(1).split(',')]
        if names and all(re.fullmatch(r'[A-Za-z_|:][\w|:]*',n) for n in names):params['influence_joints']=names
    root=re.search(r'\broot_joint\s*[:=]?\s*[\"\x27]?([A-Za-z_|:][\w|:]*)',text)
    if root:params['root_joint']=root.group(1)
    for name in ('max_influences','smooth_iterations','falloff','max_edge_stretch','max_collapsed_fraction','min_movement','max_distance_cm'):
        matches=list(re.finditer(r'\b'+name+r'\s*[:=]?\s*(-?\d+(?:\.\d+)?)\b',text,re.I))
        values={float(m.group(1)) for m in matches}
        if len(values)==1:
            value=values.pop()
            if name in {'max_influences','smooth_iterations'}:
                if value.is_integer():params[name]=int(value)
            else:params[name]=value
    pose=re.search(r'\bpose\s+test\s+named\s+([A-Za-z_]\w*)\s+with\s+([A-Za-z_|:][\w|:]*)\s+rotation\s*(\[[^\]]+\])',text,re.I)
    if pose:
        try:
            values=json.loads(pose.group(3))
            if len(values)==3 and all(type(v) in (int,float) and math.isfinite(v) for v in values):
                params['poses']=[{'name':pose.group(1),'rotations':{pose.group(2):values}}]
        except (ValueError,TypeError):pass
    for field in ('poses','vertex_indices','source_meshes'):
        explicit=re.search(r'\b'+field+r'\s*[:=]\s*(\[)',text)
        if explicit:
            try:
                values,_=json.JSONDecoder().raw_decode(text[explicit.start(1):])
                if isinstance(values,list):params[field]=values
            except (ValueError,TypeError):pass
    target=re.search(r'\btarget_mesh\s*[:=]\s*["\x27`]?([A-Za-z_|:][\w|:]*)',text,re.I)
    if target:params['target_mesh']=target.group(1)
    selected_target=re.search(r'\b(?:to|onto)\s+(?:only\s+)?(?:the\s+)?selected\s+(?:[A-Za-z_-]+\s+){0,3}(?:vertices|verts|components)\s+(?:of|on)\s+(?P<quote>["\x27`]?)([A-Za-z_|:][\w|:]*)(?P=quote)(?=\s*(?:$|[;!?]|\.(?:\s|$)))',text,re.I)
    if selected_target and selected_target.group(2).lower() not in {'the','my','a','our','this','that','current','selected','active','mesh'}:
        params.setdefault('target_mesh',selected_target.group(2))
    transfer=re.search(r'\b(?:transfer|copy)\s+(?:the\s+)?(?:skin\s+)?weights\s+from\s+([A-Za-z_|:][\w|:]*)\s+(?:to|onto)\s+([A-Za-z_|:][\w|:]*)',text,re.I)
    if transfer:
        params.setdefault('source_meshes',[transfer.group(1)])
        target = transfer.group(2)
        if target.casefold() not in {
                'only','the','a','an','selected','unselected','current','active','these','those',
                'this','that','mesh','vertices','faces','edges','components','verts','my','our','all'}:
            params.setdefault('target_mesh',target)
    explicit_partial=re.search(r'\brequire_all_poses_pass\s*[:=]\s*(true|false)\b',text,re.I)
    if explicit_partial:params['require_all_poses_pass']=explicit_partial.group(1).lower()=='true'
    return params


def unreal_build_literals(operation, text, brief=''):
    """Explicit native asset identities and simple declared values, not guesses."""
    domains={'blueprint.create_from_template':r'\b(?:create|build|make|generate|author|scaffold|add)\s+(?:(?:a|an|new|the)\s+){0,3}(?:Actor|Character)\s+Blueprint\b',
        'blueprint.create_spline_sweep':r'\bsplines?\b',
        'blueprint.inspect_spline_sweep':r'\bsplines?\b',
        'material.create_parameterized_pbr':r'\b(?:PBR|material|shader)\b','input.create_action':r'\binput\s+action\b',
        'blueprint.add_component':r'\b(?:StaticMeshComponent|SkeletalMeshComponent|SceneComponent|ActorComponent)\b',
        'blueprint.create_variable':r'\bBoolean\s+(?:preview\s+)?(?:variable|switch|flag)\b','blueprint.add_function':r'\bno-argument\s+function\b',
        'blueprint.set_boolean_expression':r'\bMake\s+[A-Za-z_]\w*\s+return\s+not\b'}
    if operation not in domains or not re.search(domains[operation],text,re.I):return {}
    params={};paths=re.findall(r'/(?:Game|Engine)/[A-Za-z0-9_/]+',text)
    blueprint_paths=list(dict.fromkeys(re.findall(r'/Game/[A-Za-z0-9_/]*(?:BP_|BPC_|ABP_)[A-Za-z0-9_]+',brief or text)))
    if len(blueprint_paths)==1 and operation.startswith('blueprint.') and operation not in {
        'blueprint.create_from_template','blueprint.create_spline_sweep','blueprint.inspect_spline_sweep'}:params['blueprint_path']=blueprint_paths[0]
    if operation in {'blueprint.create_from_template','blueprint.create_spline_sweep','blueprint.inspect_spline_sweep','material.create_parameterized_pbr','input.create_action'} and len(paths)==1:
        params['asset_path']=paths[0]
    if operation=='blueprint.create_from_template':
        m=re.search(r'\b(Actor|Character)\s+Blueprint\b',text,re.I)
        if m:
            params['template']=m.group(1).lower()
            if not re.search(r'\bparent\b',text,re.I):params.update(parent_class='',parameters={})
    if operation=='blueprint.add_component':
        m=re.search(r'\b(StaticMeshComponent|SkeletalMeshComponent|SceneComponent|ActorComponent)\s+(?:named|called)\s+([A-Za-z_]\w*)',text)
        if m:params.update(component_class=m.group(1),component_name=m.group(2))
        if len(paths)==1:params['asset_path']=paths[0]
    if operation=='material.create_parameterized_pbr':
        m=re.search(r'\bbase\s+color\s*(\[[^\]]+\])',text,re.I)
        if m:
            try:
                values=json.loads(m.group(1))
                if len(values) in (3,4) and all(type(v) in (int,float) and math.isfinite(v) for v in values):params['base_color']=values
            except (ValueError,TypeError):pass
        for field in ('metallic','roughness'):
            m=re.search(r'\b'+field+r'\s*[:=]?\s*(\d+(?:\.\d+)?)',text,re.I)
            if m:params[field]=float(m.group(1))
    if operation=='input.create_action' and re.search(r'\bBoolean\s+input\s+action\b',text,re.I):params['value_type']='boolean'
    if operation=='blueprint.create_variable':
        m=re.search(r'\bBoolean\s+(?:preview\s+)?(?:variable|switch|flag)\s+(?:(?:named|called)\s+)?'
                    r'[`\"]?([A-Za-z_]\w*)[`\"]?\s*,?\s*(?:with\s+(?:a\s+)?)?default(?:\s+of)?\s+(true|false)\b',text,re.I)
        if m:params.update(variable_name=m.group(1),variable_type='bool',default_value=m.group(2).lower()=='true')
        elif m:=re.search(r'\b(?:add|create|declare|introduce)\s+(?:an?\s+)?(?P<default>off|on)[ -]by[ -]default\s+'
                          r'Boolean\s+(?:preview\s+)?(?:variable|switch|flag)\s+(?:named|called)\s+[`\"]?(?P<name>[A-Za-z_]\w*)',text,re.I):
            params.update(variable_name=m['name'],variable_type='bool',default_value=m['default'].casefold()=='on')
        if 'variable_name' in params:
            from tech_connector.services.unreal.unreal_development_context_service import explicit_blueprint_write_scope
            scope=explicit_blueprint_write_scope(text)
            if len(scope)==1:params['blueprint_path']=scope[0]
        if re.search(r'\binstance\s+editable\b',text,re.I):params['instance_editable']=True
    if operation=='blueprint.add_function':
        m=re.search(r'\bno-argument\s+function\s+([A-Za-z_]\w*)\s+with\s+Boolean\s+ReturnValue\b',text,re.I)
        if m:params.update(function_name=m.group(1),inputs=[],outputs=[{'name':'ReturnValue','type':'bool'}])
    if operation=='blueprint.set_boolean_expression':
        m=re.search(r'\bMake\s+([A-Za-z_]\w*)\s+return\s+(not\s+[A-Za-z_]\w*)\s+(?:and\s+verify|[.;]|$)',text,re.I)
        if m:
            params.update(graph_name=m.group(1),expression=m.group(2),variables=[])
            if re.search(r'\bno-argument\s+function\s+'+re.escape(m.group(1))+r'\b',brief,re.I):params['preserve_existing']=False
    return params


def blender_animation_literals(text):
    """Expand explicit named bone/shape-key frame values using the registered RNA API."""
    starts=list(re.finditer(r'\bon\s+([A-Za-z_]\w*)\s*,?\s+(?:set|animate|key)\b',text,re.I))
    required=[]
    for i,start in enumerate(starts):
        clause=text[start.end():starts[i+1].start() if i+1<len(starts) else len(text)]
        bone=re.search(r'\b([A-Za-z_][\w.:-]*)\s+pose\s+bone\b',clause,re.I)
        shape=re.search(r'\b([A-Za-z_][\w.:-]*)\s+shape\s+key\b',clause,re.I)
        if bool(bone)==bool(shape):continue
        if bone and not re.search(r'\bEuler\s+rotation\b',clause,re.I):continue
        path=('pose.bones['+json.dumps(bone.group(1))+'].rotation_euler' if bone else
              'data.shape_keys.key_blocks['+json.dumps(shape.group(1))+'].value')
        for match in re.finditer(r'(\[[^\]]+\]|-?\d+(?:\.\d+)?)\s+at\s+frame\s+(-?\d+)\b',clause,re.I):
            try:value=json.loads(match.group(1))
            except ValueError:continue
            if bone and (not isinstance(value,list) or len(value)!=3):continue
            numbers=value if isinstance(value,list) else [value]
            if any(type(v) not in (int,float) or not math.isfinite(v) for v in numbers):continue
            required.append({'object_name':start.group(1),'data_path':path,'frame':int(match.group(2)),'value':value,'index':-1})
    return required


def static_mesh_lod_requirements(text):
    """Bind an explicit shared profile for omission checks only, never approval."""
    path = r'/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+'
    number = r'(?:\d+(?:\.\d+)?|\.\d+)'
    sep = r'(?:,\s*(?:and\s+)?|\s+and\s+)'
    match = re.match(
        rf"^\s*(?:please\s+)?(?:in unreal,?\s+)?(?:apply|assign|set)\s+(?:the\s+)?(?:same\s+)?"
        rf"(?:(one|two|three|four|five|six|seven|eight|[1-8])\s+)?(?:autogenerated\s+)?static[- ]mesh lods?\s+(?:to|on)\s+"
        rf"({path}(?:{sep}{path}){{0,7}})[.,]\s+(?:use|with)\s+triangle percentages\s+"
        rf"({number}%(?:{sep}{number}%){{0,7}})\s+and\s+(?:manual\s+)?screen sizes\s+"
        rf"({number}(?:{sep}{number}){{0,7}})(?:\s+respectively)?(?:\.(?=\s|$)|$)", text, re.I)
    if not match:
        return {}
    count, targets, triangles, screens = match.groups()
    paths = re.findall(path, targets)
    ratios = [float(x)/100 for x in re.findall(number, triangles)]
    sizes = [float(x) for x in re.findall(number, screens)]
    words = 'one two three four five six seven eight'.split()
    if (not paths or len(set(paths)) != len(paths) or len(paths) != text.count('/Game/')
            or len(ratios) != len(sizes) or ratios[0] != 1
            or (count and count.lower() not in (str(len(ratios)), words[len(ratios)-1]))
            or any(not 0 < x <= 1 for xs in (ratios, sizes) for x in xs)
            or any(a <= b for xs in (ratios, sizes) for a,b in zip(xs,xs[1:]))
            or re.search(r'\b(?:instead|except|cancel|ignore|actually|change to|rather than)\b|%|/game/', text[match.end():], re.I)):
        return {}
    return dict(asset_paths=paths, triangle_ratios=ratios, screen_sizes=sizes)


def unreal_lod_literals(text):
    params={};paths=list(dict.fromkeys(re.findall(r'/Game/[A-Za-z0-9_/]+',text)))
    if len(paths)==1:params['skeletal_mesh_path']=paths[0]
    for field in ('triangle_ratios','screen_sizes'):
        match=re.search(r'\b'+field+r'\s*[:=]?\s*(\[[^\]]+\])',text,re.I)
        if match:
            try:values=json.loads(match.group(1))
            except ValueError:continue
            if isinstance(values,list) and 1<=len(values)<=8 and all(type(v) in (int,float) and math.isfinite(v) and 0<v<=1 for v in values):params[field]=values
    if 'triangle_ratios' in params:params['lod_count']=len(params['triangle_ratios'])
    if re.search(r'\breuse\b',text,re.I) and not re.search(r'\b(?:force|regenerate|rebuild)\b',text,re.I):params['force_rebuild']=False
    return params


def wall_literal_prompt_evidence(text):
    params, evidence = {}, []

    def negated(match):
        prefix = text[max(0, match.start()-40):match.start()]
        return bool(re.search(r"\b(?:not|never|avoid|instead\s+of|rather\s+than)\b.{0,24}$|\bnon[-\s]$", prefix, re.I))

    def accept(key, value, matches):
        params[key] = value
        evidence.extend({"parameter": key, "start": m[0] if isinstance(m,tuple) else m.start(), "end": m[1] if isinstance(m,tuple) else m.end()} for m in matches)

    names = list(re.finditer(r"\b(?:named|called)\s+(?P<quote>['\"]?)(?P<name>[A-Za-z_][A-Za-z0-9_.-]*)", text, re.I))
    values = {m.group("name") if m.group("quote") else m.group("name").rstrip(".") for m in names}
    if len(values) == 1 and not any(negated(m) for m in names):
        accept("name", values.pop(), names)
    for label, key in (("height", "height"), ("thickness", "thickness"), ("corner radius", "corner_radius")):
        matches = list(re.finditer(r"\b" + label + r"\s*(?:of|is|=|:)?\s*([0-9]+(?:\.[0-9]+)?)\s*(cm|mm|meters?|metres?|m)?\b", text, re.I))
        if key in {"height", "thickness"}:
            adjective = r"(?:high|tall)" if key == "height" else "thick"
            matches.extend(re.finditer(r"(?<![-+\d.])\b([0-9]+(?:\.[0-9]+)?)\s*(cm|mm|meters?|metres?|m)?\s+" + adjective + r"\b", text, re.I))
        values = {float(m.group(1)) * (.01 if str(m.group(2) or "").lower() == "cm" else
            .001 if str(m.group(2) or "").lower() == "mm" else 1) for m in matches}
        if len(values) == 1 and not any(negated(m) for m in matches):
            accept(key, values.pop(), matches)
    paths = list(re.finditer(r"\b(?:following|along)\s+(?:the\s+)?path\s*((?:\([^()]+\)\s*,?\s*)+)", text, re.I))
    if len(paths) == 1 and not negated(paths[0]):
        try:
            points = [[float(value.strip()) for value in triple.split(",")]
                      for triple in re.findall(r"\(([^()]+)\)", paths[0].group(1))]
            if 2 <= len(points) <= 32 and all(len(point) == 3 for point in points) and all(
                math.isfinite(value) for point in points for value in point):
                accept("path_points", points, paths)
        except ValueError:
            pass
    arrays=[]
    for match in re.finditer(r'\b(?:with\s+)?(?:path_points|path\s+points|(?:following|along)\s+(?:the\s+)?path)\s*[:=]?\s*(\[)',text,re.I):
        if negated(match):continue
        try:
            points,length=json.JSONDecoder().raw_decode(text[match.start(1):])
            if (isinstance(points,list) and 2<=len(points)<=32 and all(isinstance(p,list) and len(p)==3 for p in points)
                    and all(type(v) in (int,float) and math.isfinite(v) for p in points for v in p)):
                arrays.append((points,(match.start(),match.start(1)+length)))
        except (ValueError,TypeError):pass
    if arrays:
        if len({json.dumps(p) for p,span in arrays})==1 and ('path_points' not in params or params['path_points']==arrays[0][0]):
            accept('path_points',arrays[0][0],[span for p,span in arrays])
        else:
            params.pop('path_points',None)
    styles = [(m, style) for style, pattern in ((1, r"\b(?:metal|metallic)\s+(?:procedural\s+)?(?:wall|style)|\bstyle\s+(?:metal|metallic)\b"),
        (0, r"\bstone\s+(?:procedural\s+)?(?:wall|style)|\bstyle\s+stone\b")) for m in re.finditer(pattern, text, re.I)]
    if styles and len({value for _, value in styles}) == 1 and not any(negated(m) for m, _ in styles):
        accept("style", styles[0][1], [m for m, _ in styles])
    return {"params": params, "evidence": evidence}


def parse_complete_wall_request(prompt):
    """A deliberately closed language for one existing, inspected builder."""
    parsed = wall_literal_prompt_evidence(prompt)
    required = {"name", "height", "thickness", "style", "path_points"}
    head = re.match(r"\s*(?:in\s+blender\s*[,;:]?\s*)?(?:please\s+)?(?:create|build|make)\s+(?:an?\s+)?"
        r"(?:editable\s+)?(?:(?:metal|metallic|stone)\s+)?(?:procedural\s+)?wall\b", prompt, re.I)
    if not head or not required <= parsed["params"].keys():
        return {**parsed, "complete": False}
    spans = [(head.start(), head.end()), *[(e["start"], e["end"]) for e in parsed["evidence"]]]
    # These are declared outcomes of this builder and its registered inspector,
    # not a bag of words that can silently swallow an unrelated requirement.
    clauses = [
        r"keep\s+(?:its|the)\s+geometry\s+nodes\s+controls\s+and\s+curve\s+path\s+editable",
        r"independently\s+inspect\s+the\s+resulting\s+controls\s+and\s+evaluated\s+geometry",
        r"use\s+the\s+existing\s+(?:internal\s+)?procedural[- ]wall\s+builder",
        r"(?:keep\s+(?:the\s+)?changes\s+unsaved|do\s+not\s+save)",
    ]
    for clause in clauses:
        spans.extend((m.start(), m.end()) for m in re.finditer(r"\b" + clause + r"\b", prompt, re.I))
    remaining = list(prompt)
    for start, end in spans:
        remaining[start:end] = " " * (end-start)
    remainder = re.sub(r"\b(?:and|with|a|an|the|of)\b|[\s,.;:'\"]", " ", "".join(remaining), flags=re.I).strip()
    return {**parsed, "complete": not remainder, "unconsumed": remainder}


def _unique_json_fields(items, message):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(message)
        result[key] = value
    return result


def _pose_reader_preview(body):
    """Bind a complete read-only rotation request to an explicitly supplied graph."""
    if len(body)>24000:
        return None
    match=re.fullmatch(
        r"(?:please )?preview (?:a |an )?(?:game engine )?pose reader (?:named |called )?([\w.-]+) "
        r"(?:for|on) (?:the )?([\w.:-]+)(?: transform| joint| control)?[.,] "
        r"(?:return (?:the )?(?:editable )?graph and a scalar driven by |using )?"
        r"(?:signed )?(local|world) ([+-]?[xyz]) (twist|euler|rotation),? "
        r"(?:mapping |from )?([+-]?\d+(?:\.\d+)?) to 0 and ([+-]?\d+(?:\.\d+)?) to 1"
        r"(?: without history or helper objects)?[.] (?:use (?:this |the )?)?(?:neutral )?rig graph:? "
        r"(\{.*\})(?:\. leave the project unchanged)?\.?",body.strip(),re.I|re.S|re.ASCII)
    if not match:
        return None
    name,driver,space,axis,kind,low,high,raw=match.groups()
    mode={('local','twist'):'local_twist',('world','euler'):'world_euler'}.get((space.lower(),kind.lower()))
    if not mode or not math.isfinite(float(high)-float(low)) or abs(float(high)-float(low))<=1e-12:
        return None

    try:
        graph = json.loads(raw, object_pairs_hook=lambda items: _unique_json_fields(items, "Duplicate graph keys"))
        nodes=graph.get('nodes')
        if not isinstance(nodes,list) or not 1<=len(nodes)<=128 or any(not isinstance(n,dict) for n in nodes):
            return None
        ids=[n.get('id') for n in nodes]
        if ids.count(driver)!=1 or name in ids:
            return None
        json.dumps(graph,allow_nan=False)
    except (ValueError,RecursionError):
        return None
    return dict(name=name,driver=driver,axis=axis.lower(),rotation_mode=mode,
                angle_range=[float(low),float(high)],rig_graph=graph)


def _maya_target_mask_query(body):
    """Require explicit logical indices and preserve case-sensitive Maya namespaces."""
    match = re.fullmatch(
        r"(?:please )?(?:use (?:the )?openmaya(?: api)? to )?(?:read|inspect|get|show|list) (?:the )?"
        r"(?P<dense>full |dense )?(?:per[- ]vertex )?blendshape (?:target ?weights|target mask) (?:on|for|from) "
        r"(?P<node>:?(?:[a-z_]\w*:)*[a-z_]\w*) (?:at|with|for) "
        r"(?:logical )?(?:geometry|base) (?:index )?(?P<geometry>\d{1,9})(?:,? and |, )"
        r"(?:logical )?target (?:index )?(?P<target>\d{1,9})"
        r"(?P<expand>(?:\. return the full per-vertex mask|,? include|,? including)(?: including)? (?:unstored |missing )?default weights)?"
        r"(?:\. do not prime the array with getattr/setattr, change masks or confuse physical array positions with logical vertex ids)?[.!?]?",
        " ".join(body.split()),re.I|re.ASCII)
    if match:
        return dict(blendshape=match['node'], geometry_index=int(match['geometry']),
                    target_index=int(match['target']), include_dense=bool(match['dense'] or match['expand']))


def _active_animation_edit(prompt):
    mask = _mask_visibility_arguments(prompt)
    if mask and "object_name" not in mask:
        return 'animation.set_mask_visibility_driver', mask
    if _selected_channel_insert(prompt):
        return 'animation.insert_selected_channels', {}
    text = " ".join(prompt.casefold().split())
    match = re.fullmatch(
        r"(?:in blender,? |blender: )?(?:please )?(?:duplicate|copy and paste) (?:only )?(?:the )?selected (?:animation )?(?:keys|keyframes)"
        r"(?: on (?:the )?active object)?"
        r"(?: so the earliest pasted key starts)? (?:at|to|starting at) (?:the )?(?:current frame|frame (?P<frame>-?\d{1,7}))"
        r"(?:(?:\. then |,? (?:and |then ))mirror (?:only )?(?:those pasted values|the copies|the duplicated values|the pasted keys)"
        r"(?: and their bezier handles)? (?:around|about) (?:value )?(?P<center>-?\d{1,9}(?:\.\d{1,9})?))?"
        r"(?:\. preserve (?:all )?original keys, their handles and (?:the )?unselected channels)?"
        r"(?:\. avoid context-dependent (?:bpy\.ops|operators)(?: and keep the current frame)?)?[.!]?", text)
    if not match:
        return None
    frame, center = match.groups()
    return 'animation.duplicate_selected_keys', dict(destination_frame=int(frame) if frame else None,
                                                      mirror_value=float(center) if center else None)


def _selected_channel_insert(prompt):
    return re.fullmatch(
        r"(?:in blender,?\s+|blender:\s*)?(?:please\s+)?(?:insert|add|set) (?:keys|keyframes)"
        r"(?: at (?:the )?current frame)? (?:for|on) (?:only )?(?:the )?selected (?:animation |f-curve )?channels"
        r"(?: on (?:the )?active object)?(?: at (?:the )?current frame)?"
        r"(?:[.,] (?:leave|keep) unselected channels and current values unchanged)?"
        r"(?:,? and avoid context-dependent operators)?[.!]?",
        " ".join(prompt.lower().split()))


def _hair_profile(prompt):
    if len(prompt) > 4096:
        return
    name = r'"([^"\r\n]{1,63})"'
    clauses = re.split(r'\.\s+', prompt.strip().rstrip('.'))
    head = re.fullmatch(r'(?:in blender,? )?(?:please )?(?:add|create|build) (?:an? )?(?:editable )?geometry nodes hair[- ]profile(?: setup)? (?:to|for|on) (?:the )?selected (?:hair )?'+name, clauses[0], re.I)
    if not head:
        return
    args = dict(hair=head[1])
    seen = set()
    rules = {
        'resolution': r'(?:control longitudinal spans by curve length using a spacing input,? and spans around each strand with a profile resolution input|expose spacing by curve length and profile resolution)',
        'width': r'(?:drive|control) width (?:from|using) vertex group '+name+r' on '+name+r'(?: and expose a width input)?',
        'profile': r'use '+name+r' as (?:the |an )?(?:editable )?cross[- ]section(?: so changing that curve changes the generated hair mesh)?',
        'keep': r'keep the stored hair curves, surface geometry and weights, profile geometry, unrelated objects, selection and time unchanged',
        'verify': r'verify (?:the actual generated geometry under changes to )?all four controls',
    }
    for clause in clauses[1:]:
        for key, pattern in rules.items():
            match = re.fullmatch(pattern, clause, re.I)
            if match and key not in seen:
                seen.add(key)
                if key == 'width':
                    args.update(vertex_group=match[1], surface=match[2])
                elif key == 'profile':
                    args.update(profile=match[1])
                break
        else:
            return
    if {'width','profile'} <= seen and len({args[k] for k in ('hair','surface','profile')}) == 3:
        return args


def _metric_panels(prompt):
    name = r'[A-Za-z_][\w.-]*\w|[A-Za-z_]'
    text = ' '.join(prompt.split())
    if len(text) > 4096:
        return
    targets = rf'(?:{name})(?:, (?:{name})){{0,30}},? and (?:{name})'
    distance = r'(\d+(?:\.\d+)?|\.\d+) ?(mm|cm|m|millimeters?|centimeters?|meters?)'
    prefix = r'(?:in blender,? )?(?:please )?'
    suffix = (r'[.;] (?:adjust|update) (?:their|the) uvs and (?:the )?existing point mapping scale'
              r'(?:\. keep the material shared, the panels unchanged in size and placement, and the same scene units)?\.?')
    layouts = (
        rf'(?:make|set) the ({name}) (?:image|texture) on the shared ({name}) material '
        rf'(?:to )?(?:repeat|tile) every {distance} (?:horizontally and vertically|in both directions|on both axes) on ({targets})',
        rf'(?:tile|repeat) (?:the )?(?:image|texture) ({name}) (?:on|using) (?:the )?shared material ({name}) '
        rf'every {distance} (?:in both directions|on both axes|horizontally and vertically) (?:on|across) ({targets})',
    )
    for layout in layouts:
        match = re.fullmatch(prefix + layout + suffix, text, re.I)
        if match:
            break
    else:
        return
    image, material, size, unit, names_text = match.groups()
    names = re.split(r',? and |, ', names_text, flags=re.I)
    unit = unit.lower().rstrip('s')
    size = float(size) * {'mm': .1, 'millimeter': .1, 'cm': 1, 'centimeter': 1, 'm': 100, 'meter': 100}[unit]
    if math.isfinite(size) and size>0 and len(set(names))==len(names)<=32:
        return dict(names=names,width_cm=size,height_cm=size,image_name=image,material_name=material)


def parent_constraint_switch_request(prompt):
    match=re.fullmatch(
        r'\s*(?:in maya,?\s+)?wire FK switch ([A-Za-z_|:][\w|:]*\.[A-Za-z][\w]*) to these parent constraints '
        r'(\[.{1,4000}\]) using reverse node ([A-Za-z][\w]{0,39})\. '
        r'Use target identity instead of list position, drive (FK|IK) directly and (FK|IK) with the complement, and preserve other constraints\.?\s*',
        prompt,re.I|re.ASCII)
    if not match:
        return {}
    switch,rows,helper,direct,complement=match.groups()
    if direct.casefold()==complement.casefold():
        return {}
    try:
        bindings=json.loads(rows,object_pairs_hook=_unique_rigid_binding)
    except (ValueError,RecursionError):
        return {}
    if not isinstance(bindings,list) or not 1<=len(bindings)<=12 or any(
        not isinstance(r,dict) or set(r)!={"constraint","fk","ik"}
        or any(not isinstance(v,str) or not re.fullmatch(r"[A-Za-z_|:][\w|:]*",v,re.ASCII) for v in r.values())
        or r["fk"]==r["ik"] for r in bindings):
        return {}
    if len({r["constraint"] for r in bindings})!=len(bindings):
        return {}
    return dict(complete=True,params=dict(switch=switch,bindings=bindings,helper=helper,direct_target=direct.lower()),
                evidence=["Exact source switch, per-constraint FK/IK identities, forward and complementary weights"])


def modular_strip_request(prompt):
    match = re.fullmatch(
        r"\s*(?:in\s+blender\s*,?\s*)?pack random modules from collection ([A-Za-z_][\w.-]{0,43}) "
        r"along (?:the )?local X bounds of plane ([A-Za-z_][\w.-]{0,43}) with Geometry Nodes, "
        r"seed (\d{1,10}), and at most (\d{1,3}) picks\. Place modules edge to edge using their actual lengths, "
        r"keep a running total, and stop at the first module that would exceed the plane without placing it\.?\s*",
        prompt, re.IGNORECASE | re.ASCII,
    )
    if not match:
        return {}
    modules, target, seed, cap = match.groups()
    return {"complete": True, "params": {"target": target, "modules": modules, "seed": int(seed), "max_picks": int(cap)},
            "evidence": ["Exact plane and collection, seeded picks, measured spacing and first-overflow stop"]}


def rigid_proxy_frame_request(prompt):
    """Recognize the complete proxy transfer contract; leave extra requests to planning."""
    match = re.fullmatch(
        r"\s*(?:in\s+maya\s*,?\s*)?transfer the simulated proxy mesh "
        r"([A-Za-z_|:][\w|:]*) to rigid render targets with these vertex bindings "
        r"(\[.{1,3000}\]) using helper prefix ([A-Za-z][\w]{0,39}); "
        r"preserve bind offsets without expressions\.?\s*",
        prompt, re.IGNORECASE | re.ASCII,
    )
    if not match:
        return {}
    proxy, bindings, prefix = match.groups()
    try:
        bindings = json.loads(bindings, object_pairs_hook=_unique_rigid_binding)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(bindings, list) or not 1 <= len(bindings) <= 16:
        return {}
    if any(not isinstance(row, dict) or set(row) != {"target", "vertex_ids"}
           or not isinstance(row["target"], str) or not re.fullmatch(r"[A-Za-z_|:][\w|:]*", row["target"], re.ASCII)
           or not isinstance(row["vertex_ids"], list) or len(row["vertex_ids"]) != 3
           or any(type(v) is not int or v < 0 for v in row["vertex_ids"])
           or len(set(row["vertex_ids"])) != 3 for row in bindings):
        return {}
    if len({row["target"] for row in bindings}) != len(bindings):
        return {}
    return {"complete": True, "params": {"proxy_mesh": proxy, "bindings": bindings, "prefix": prefix,
                                         "maintain_offset": True},
            "evidence": ["Exact proxy, shell vertices, rigid destinations and bind offset policy"]}


def _unique_rigid_binding(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate binding keys")
    return result


def _complete_live_sculpt(prompt):
    name=r'[a-z_][a-z0-9_:]{0,95}'
    pct=r'\d{1,3}(?:\.\d{1,5})?%'
    sep=r'(?:\s*,\s*(?:and\s+)?|\s+and\s+)'
    if re.fullmatch(
            rf'\s*(?:in maya[,]?\s+)?(?:please\s+)?propagate live sculpt (?:changes|edits) '
            rf'from {name} to {name}(?:{sep}{name}){{0,6}} at {pct}(?:{sep}{pct}){{0,6}}'
            rf'(?:\s+respectively)?\.?\s*',prompt,re.I):
        return live_sculpt_bindings(prompt)
    parts=re.split(r'\.\s+',prompt.strip().rstrip('.'))
    if not 3<=len(parts)<=4:
        return []
    if not re.fullmatch(
            rf'(?:in maya,? )?(?:please )?(?:set up|build|create) live sculpt propagation from {name} to '
            rf'{name}(?:{sep}{name}){{0,6}} at {pct}(?:{sep}{pct}){{0,6}}(?: of future edits)? respectively',parts[0],re.I):
        return []
    compensation=re.fullmatch(
        rf'(?:also )?freeze (?:the )?(?:existing )?({name}) expression by making ({name}) '
        rf'(?:automatically )?subtract future edits to all \d{{1,2}} (?:primary )?sculpts {name} through {name} at full strength',parts[1],re.I)
    preserve=re.fullmatch(rf'keep ({name}) and its primary connections editable(?: so i can disconnect and reconnect targets normally)?',parts[2],re.I)
    if not compensation or not preserve:
        return []
    if len(parts)==4 and not re.fullmatch(
            r'use one new blendshape per driven mesh, leave the current poses unchanged and let me recover the original driven shapes by turning the new envelopes off',parts[3],re.I):
        return []
    rows=live_sculpt_bindings(prompt)
    if len(rows)<2 or rows[-1]['destination']!=compensation[2] or set(rows[-1]['sources'].values())!={-1.0}:
        return []
    inputs=[compensation[2],*rows[-1]['sources']]
    if set(inputs+[compensation[1]]).intersection({r['destination'] for r in rows[:-1]}):
        return []
    rows[-1]['mix_guard']=dict(mix=preserve[1],output=compensation[1],inputs=inputs)
    return rows


def _unreal_handoff_request(prompt):
    """Parse exact authoring requests; never absorb unknown gameplay clauses."""
    if len(prompt) > 8000:
        return {}
    match = re.fullmatch(
        r'(?:in unreal(?: engine)?,? )?configure the character handoff for binding "([^"\n]{1,120})" '
        r'in (?:the )?sequence "(/Game/[A-Za-z0-9_/]+(?:\.[A-Za-z0-9_]+)?)"\. (.+?)'
        r'\. Verify the authored settings without saving\.?',prompt.strip(),re.I)
    if not match:
        return {}
    sections=[]
    for row in re.split(r'\. +(?=from frame )',match[3],flags=re.I):
        parts=re.fullmatch(
            r'from frame (-?\d{1,8}) to (-?\d{1,8}),? (?:send|assign) root motion to '
            r'(actor|component|none) with start offset (\[[0-9. ,\-]+\]) and (keep|restore) state',
            row.strip(),re.I)
        if not parts:
            return {}
        try:
            offset=json.loads(parts[4])
        except ValueError:
            return {}
        left,right=map(int,parts.group(1,2))
        if left>=right or len(offset)!=3 or any(type(x) not in (int,float) or abs(x)>1000000 for x in offset):
            return {}
        sections.append(dict(start=left,end=right,root=parts[3].lower(),
                             completion=parts[5].lower(),start_offset=offset))
    if not 1<=len(sections)<=24 or any(a['end']>b['start'] for a,b in zip(sections,sections[1:])):
        return {}
    return dict(sequence_path=match[2],binding_name=match[1],sections=sections)


def _unreal_actor_binding_repair(prompt):
    match = re.fullmatch(
        r'(?:in unreal(?: engine)?,? )?(?:repair|restore) (?:the )?broken (?:sequencer )?actor binding "([^"\r\n*?]{1,100})" '
        r'in (?:the )?sequence "(/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?)" '
        r'to (?:the )?(?:level )?actor named "([^"\r\n*?]{1,100})"\. '
        r'Keep (?:its|the) binding ID, tracks and other bindings unchanged\. Verify without saving\.?',
        prompt.strip(),re.I)
    if not match or not match[2].startswith("/Game/"):
        return {}
    return dict(sequence_path=match[2],binding_name=match[1],actor_name=match[3])


def _unreal_procedural_mesh_save(prompt):
    match = re.fullmatch(
        r'(?:in Unreal(?: Engine)?,?\s+)?save the entire open level (/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+) '
        r'with the generated procedural mesh component ([A-Za-z0-9_-]+) on actor ([A-Za-z0-9_-]+)'
        r'\. Preserve its authored sections so the level can load them without regenerating the mesh\.?', prompt.strip(), re.I)
    if not match or not match[1].startswith("/Game/"):
        return {}
    return dict(level_path=match[1],component_name=match[2],actor_name=match[3])


def _unreal_lod_batch(prompt):
    text = re.sub(r"^in unreal(?: engine)?,?\s+", "", prompt.strip(), flags=re.I)
    clauses = re.split(r"(?<=\w)\.\s+", text.rstrip("."))
    first = re.fullmatch(
        r"(?:apply|generate|configure) (?:the same )?(?:(?P<count>[1-8]|one|two|three|four|five|six|seven|eight) )?"
        r"(?:auto(?:generated|matic) )?static[ -]mesh LODs (?:to|for|on) (?P<paths>.+)",
        clauses[0], re.I)
    if not first:
        return {}
    paths = [part.strip().strip('"') for part in re.split(r"\s*(?:,|\band\b)\s*", first["paths"], flags=re.I) if part.strip()]
    path_keys = {path.split(".", 1)[0].casefold() for path in paths}
    if (not 1 <= len(paths) <= 8 or len(path_keys) != len(paths)
            or any(not re.fullmatch(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?", path)
                   for path in paths)):
        return {}
    values = None
    ratio = r"\d+(?:\.\d+)?"
    list_pct = rf"{ratio}%(?:\s*(?:,|and)\s*{ratio}%)*"
    list_num = rf"{ratio}(?:\s*(?:,|and)\s*{ratio})*"
    for clause in clauses[1:]:
        untouched = re.search(r"\bleave ([A-Za-z0-9_]+) unchanged", clause, re.I)
        if untouched and any(path.rsplit("/", 1)[-1] == untouched[1].casefold() for path in path_keys):
            return {}
        profile = re.fullmatch(rf"use triangle (?:percentages|ratios) ({list_pct}) and (?:manual )?screen sizes ({list_num})(?: respectively)?",
                               clause, re.I)
        if profile and values is None:
            values = ([float(n)/100 for n in re.findall(ratio, profile[1])],
                      [float(n) for n in re.findall(ratio, profile[2])])
        elif not re.fullmatch(
            r"(?:verify (?:actual )?(?:generated )?geometry reduction and screen thresholds|"
            r"preserve LOD0 geometry and materials(?:, leave [A-Za-z0-9_]+ unchanged)?"
            r"(?:, and do not save unrelated assets or change the level)?|"
            r"leave unrelated assets and the level unchanged)", clause, re.I):
            return {}
    if values is None:
        return {}
    triangles, screens = values
    words = ("one","two","three","four","five","six","seven","eight")
    count = first["count"]
    expected = (int(count) if count.isdecimal() else words.index(count.lower())+1) if count else len(triangles)
    if (not 1 <= len(triangles) == len(screens) == expected <= 8 or triangles[0] != 1
            or any(not 0 < v <= 1 for numbers in values for v in numbers)
            or any(x <= y for numbers in values for x,y in zip(numbers,numbers[1:]))):
        return {}
    return {"asset_paths":paths, "triangle_ratios":triangles, "screen_sizes":screens}


def _unreal_missing_root_plan(prompt, facts, candidates):
    request = re.fullmatch(
        r'(?:in unreal(?: engine)?,?\s+)?(?:diagnose|check) the missing retarget root on (?:the )?IK Rig '
        r'"(/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?)"'
        r'(?:,? and)? (?:set|assign) it to "([A-Za-z_]\w*)" if (?:it is |it.s )?unset'
        r'(?:,? keeping (?:its|the) preview mesh and chains unchanged)?'
        r'(?:,? and verify (?:the )?root without saving)?\.?',
        prompt.strip(), re.I)
    if not request:
        return {}
    from tech_connector.services.prompt.prompt_context_request_service import read_registered_inspection_context

    asset, bone = request.groups()
    def inspect(op, params, existing):
        rows = read_registered_inspection_context(
            [dict(kind="dcc_registered_inspection",host="unreal",target=op,params=params)],
            facts=facts,host_hint="unreal",candidates=existing)
        receipt = next(iter(rows.values()), {})
        return receipt, dict(kind="dcc_registered_inspection", source="live_registered_inspection", value=receipt)

    rig, observed = inspect("retarget.inspect_ik_rig", {"asset_path":asset}, candidates)
    evidence = [observed]
    value = rig.get("result") or {}
    mesh = value.get("skeletal_mesh")
    if not rig.get("read_completed") or not isinstance(mesh,str) or not mesh or not value.get("chains"):
        return {"blocked":True,"inspections":evidence,
                "error":"The IK Rig inspection did not establish a preview mesh and existing chains."}
    previous = value.get("retarget_root")
    if previous != "":
        if not rig.get("ok") or not isinstance(previous, str) or not previous.strip():
            return {"blocked":True,"inspections":evidence,"error":"Could not establish the current retarget root."}
        explanation = f"The rig already has {previous} as its retarget root. The requested assignment applies only when it is unset."
        return {"conditional_readback":True,"inspections":evidence,"plan":dict(
            interpreted_request=prompt,host="unreal",primary_route="action_graph",
            intent_category="dcc_query",goal_type="execute",deliverable="action_result",scope="host",
            diagnosis=explanation,mutation_requested=False,execution_requested=True,confidence=1.0,context_requests=[],
            literal_coverage=["The live rig has a retarget root and the edit condition is false"],
            steps=[dict(step_id="confirm",action="query",objective=f"Confirm the existing {previous} retarget root",
                        depends_on=[],success_condition="The root, chains and preview skeleton remain unchanged")],
            function_calls=[dict(action_type="query_dcc",
                arguments=dict(host="unreal",operation="retarget.inspect_ik_rig",params={"asset_path":asset}),
                reason=explanation,
                expected_outcomes=[dict(path="result.retarget_root",name="Existing retarget root",equals=previous)])])}
    skeleton, observed = inspect("skeletal.inspect_bones", {"skeletal_mesh_path":mesh,"include_hierarchy":False},
                                 [*candidates,*evidence])
    evidence.append(observed)
    if (not skeleton.get("read_completed") or not skeleton.get("ok")
            or not rig.get("session_port") or skeleton.get("session_port") != rig.get("session_port")
            or bone not in (skeleton.get("result") or {}).get("bone_names", [])):
        return {"blocked":True,"inspections":evidence,
                "error":f"Could not verify {bone} on the IK Rig's preview skeleton. No edit is proposed."}
    explanation = f"The rig has mapped chains but no retarget root. {bone} exists in its preview skeleton."
    return {"inspections":evidence,"plan":dict(interpreted_request=prompt,host="unreal",primary_route="action_graph",
        intent_category="dcc_execution",goal_type="execute",deliverable="action_result",scope="host",
        diagnosis=explanation,mutation_requested=True,execution_requested=True,confidence=1.0,context_requests=[],
        literal_coverage=["Exact rig path, verified unset root, and requested bone confirmed in its preview skeleton"],
        steps=[
            dict(step_id="inspect",action="query",objective="Inspect the rig and confirm the requested bone",
                 depends_on=[],success_condition="Existing chains and preview skeleton remain identified"),
            dict(step_id="repair",action="execute",objective="Assign only the missing retarget root",
                 depends_on=["inspect"],success_condition=f"The rig reports {bone} as its root and stays unsaved")],
        function_calls=[dict(action_type="execute_dcc",arguments=dict(host="unreal",operation="retarget.assign_missing_root",
                            params={"asset_path":asset,"retarget_root":bone}),reason=explanation)])}


def _unreal_spline_visibility_plan(prompt, facts, candidates):
    match = re.fullmatch(
        r'(?:in unreal(?: engine)?,?\s+)?(?:diagnose|check) why editor(?:-time|[- ]world) visibility traces miss '
        r'the (?:procedurally generated )?spline mesh on (?:the )?actor (?:named|called) "?([A-Za-z_]\w*)"?'
        r',? and (?:fix|repair) its collision response\. '
        r'(?:keep|preserve) its (?:generated )?shape and unrelated actors unchanged\. '
        r'(?:verify|test|check) with (?:an? )?(?:actual )?editor[- ]world trace(?:, not Play in Editor)?\.?',
        prompt.strip(), re.I)
    if not match:
        return {}
    from tech_connector.services.prompt.prompt_context_request_service import read_registered_inspection_context

    actor = match[1]
    requests = [
        dict(kind="dcc_registered_inspection", host="unreal", target="level.inspect_actor", params={"query":actor}),
        dict(kind="dcc_registered_inspection", host="unreal", target="physics.probe_collision_trace",
             params={"actor_query":actor, "trace_channel":"ECC_VISIBILITY"}),
    ]
    reads = read_registered_inspection_context(requests, facts=facts, host_hint="unreal", candidates=candidates)
    evidence = [dict(kind="dcc_registered_inspection",source="live_registered_inspection",value=row) for row in reads.values()]
    inspected = {row["operation"]:row for row in reads.values() if row.get("read_completed") and row.get("ok")}
    actor_receipt = inspected.get("level.inspect_actor") or {}
    trace_receipt = inspected.get("physics.probe_collision_trace") or {}
    state, trace = actor_receipt.get("result") or {}, trace_receipt.get("result") or {}
    matches = state.get("matches") or []
    target = matches[0] if len(matches)==1 else {}
    components = [row for row in target.get("components") or []
                  if "QUERY" in str((row.get("collision") or {}).get("enabled") or "").upper()]
    component = components[0] if len(components)==1 else {}
    collision = component.get("collision") or {}
    resolved = (
        target.get("path") and component.get("path") and target.get("components_complete")
        and component.get("class") == "SplineMeshComponent"
        and "QUERY" in str(collision.get("enabled") or "").upper()
        and re.search(r"\b(?:ECR_)?IGNORE\b", str(collision.get("visibility_response") or ""), re.I)
        and collision.get("blocks_visibility_trace") is False
        and not any(row.get("collision_inspection_error") for row in target.get("components") or [])
        and actor_receipt.get("session_port") and actor_receipt["session_port"] == trace_receipt.get("session_port")
        and trace.get("world") and trace["world"] == (state.get("world_identity") or {}).get("path")
        and trace.get("expected_actor_hit") is False and trace.get("blocking_hit") is False
        and trace.get("start") and trace.get("end"))
    if not resolved:
        return {"blocked":True,"inspections":evidence,
                "error":"Could not confirm a unique query-enabled spline component that ignores Visibility and misses the editor trace. No edit is proposed."}
    diagnosis = "The spline component ignores Visibility and the editor-world probe missed. Set only its Visibility response to Block and repeat the same probe."
    edit = dict(actor_query=target["path"],component_name=component["path"],responses={"Visibility":"Block"})
    verify = dict(actor_query=target["path"],start=trace["start"],end=trace["end"],trace_channel="ECC_VISIBILITY",expect_hit=True)
    return {"inspections":evidence,"plan":dict(
        interpreted_request=prompt, host="unreal", primary_route="action_graph",
        intent_category="dcc_execution",goal_type="execute",deliverable="action_result",scope="host",
        diagnosis=diagnosis,mutation_requested=True,execution_requested=True,confidence=1.0,context_requests=[],
        literal_coverage=["Exact actor and component, observed collision response, and a real editor-world baseline probe"],
        steps=[
            dict(step_id="observe",action="query",objective="Inspect the spline and run an editor-world Visibility probe",
                 depends_on=[],success_condition="Prove the selected component ignores Visibility and the probe misses"),
            dict(step_id="repair",action="execute",objective="Change the spline's Visibility response to Block",
                 depends_on=["observe"],success_condition="Only the specified response changes"),
            dict(step_id="verify",action="query",objective="Repeat the same editor-world Visibility probe",
                 depends_on=["repair"],success_condition="The trace hits the resolved actor")],
        function_calls=[
            dict(action_type="execute_dcc",arguments=dict(host="unreal",operation="physics.set_collision_responses",params=edit),reason=diagnosis),
            dict(action_type="query_dcc",arguments=dict(host="unreal",operation="physics.probe_collision_trace",params=verify),
                 reason="Repeat the actual editor-world ray with the original endpoints",
                 expected_outcomes=[dict(name="Expected actor hit",path="result.expected_actor_hit",equals=True)])])}


def _digit_pool_request(body):
    match = re.fullmatch(
        r'(?:create|build) an editable Geometry Nodes digit pool named ([A-Za-z][A-Za-z0-9_-]{0,37}) '
        r'from digits ([0-9]{1,10}) on a ([0-9]{1,2}) by ([0-9]{1,2}) grid with seed ([0-9]{1,10})'
        r'\. Use Pick Instance to choose one glyph per grid point'
        r'\. Keep the pool in sync when the digit string changes and use Join Geometry without realizing the instances\.?', body, re.I)
    if match:
        name, digits, columns, rows, seed = match.groups()
        if len(set(digits)) == len(digits) and all(2 <= int(n) <= 32 for n in (columns, rows)) and int(seed) <= 2147483647:
            return dict(name=name, digits=digits, columns=int(columns), rows=int(rows), seed=int(seed))
    return {}


def _explicit_blueprint_boolean_member(prompt):
    """Compile an unambiguous Boolean declaration, never a whole mixed workflow."""
    match = re.fullmatch(
        r"\s*(?:in\s+(?:unreal(?:\s+engine)?|UE[45])\s*,?\s*)?(?:please\s+)?"
        r"(?:add|create)\s+(?:a\s+)?Boolean\s+(?:member\s+)?variable\s+(?:(?:named|called)\s+)?"
        r"[`\"]?([A-Za-z_]\w*)[`\"]?\s*(?:,\s*|\s+)(?:with\s+)?(?:a\s+)?default(?:\s+of)?\s+(true|false)"
        r"\s+(?:on|in|to)\s+[`\"]?(/Game/(?:[A-Za-z0-9_]+/)*(?:ABP|BP|BPC|BPI|WBP)_[A-Za-z0-9_]+)[`\"]?"
        r"(?:\s+without\s+saving)?\s*[.!]?\s*", prompt, re.I,
    )
    if not match:
        return {}
    return {"blueprint_path":match[3], "variable_name":match[1], "variable_type":"bool",
            "default_value":match[2].casefold() == "true", "save":not bool(re.search(r"\bwithout\s+saving\b", prompt, re.I))}


def needs_contextual_planning(facts):
    """A literal call covers only its own text, never a separate set of obligations."""
    context = facts.get("development_context") or {}
    return any(context.get(field) for field in (
        "requirements", "constraints", "acceptance_criteria", "prior_attempt_to_inspect",
    ))


def _new_gameplay_rule(prompt, host):
    """Compile only a fully specified new owner and a single, closed Boolean function.

    Free prose, edits to existing assets, external requirements and additional
    effects stay with contextual planning. Never infer arbitrary names or paths.
    """
    from tech_connector.services.boolean_expression_service import parse_boolean_expression

    if host not in {"unreal", "tech_connector"} or len(prompt) > 2800:
        return None
    owner = (r"(?:Unreal\s+)?(?P<kind>actor|character)\s+blueprint\s+(?:at|in)\s+"
             r"(?P<target>/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z][A-Za-z0-9_]*)" if host == "unreal" else
             r"(?:Garden\s+)?gameplay\s+class\s+(?:(?:called|named)\s+)?(?P<target>[A-Za-z][A-Za-z0-9_]*)")
    match = re.fullmatch(
        r"\s*(?:create|build|make)\s+(?:an?\s+)?(?:new\s+)?" + owner +
        r"\s+with\s+(?:an?\s+)?(?:(?:gameplay|game|bool|boolean|no-argument)\s+)*"
        r"(?:function|predicate)\s+(?:(?:named|called)\s+)?(?P<name>[A-Za-z][A-Za-z0-9_]*)"
        r"\s+(?:that\s+)?(?:returns?|returning)\s+(?:true\s+(?:when|if)\s+)?"
        r"(?P<expression>[A-Za-z0-9_() \t!=&|]+?)\s*[.]?\s*", prompt, re.I | re.ASCII)
    if not match or (host == "unreal" and not match["target"].startswith("/Game/")):
        return None
    name, target = match["name"], match["target"]
    raw = match["expression"].replace("&&", " and ").replace("||", " or ")
    raw = re.sub(r"!(?!=)", " not ", raw).strip()
    keywords = {"true": "True", "false": "False", "and": "and", "or": "or", "not": "not"}
    expression = re.sub(r"\b[A-Za-z_]\w*\b", lambda m: keywords.get(m[0].lower(), m[0]), raw)
    try:
        _, members, cases = parse_boolean_expression(expression)
    except (ValueError, SyntaxError, RecursionError):
        return None
    # Undelimited ordinary prose can be syntactically valid Python (for
    # example an extra imperative after "and"). Require identifier-like
    # spelling for implicit declarations, or defer to contextual planning.
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
    if any(member.casefold() in DCC_CHANGE_REQUEST_VERBS or not (re.search(r"[A-Z]", member) or "_" in member)
           for member in members):
        return None
    # Case-distinct variables alias each other in some native reflection systems.
    identifiers = [name, *members, "ReturnValue"]
    if (not members or len(set(s.casefold() for s in identifiers)) != len(identifiers)
            or any(len(s) > 100 for s in identifiers)):
        return None
    variables = [dict(name=member, default_value=False, instance_editable=True) for member in members]
    if host == "unreal":
        calls = [
            ("blueprint.create_from_template", dict(template=match["kind"].lower(), asset_path=target,
                                                     require_new=True, save=True)),
            ("blueprint.add_function", dict(blueprint_path=target, function_name=name, inputs=[],
                                             outputs=[{"name": "ReturnValue", "type": "bool"}], save=True)),
            ("blueprint.set_boolean_expression", dict(blueprint_path=target, graph_name=name, expression=expression,
                                                      variables=variables, preserve_existing=False, save=True)),
            ("blueprint.evaluate_boolean_gate", dict(blueprint_path=target, function_name=name, cases=cases)),
        ]
    else:
        asset = {"from_action": "planned_1", "result_path": "asset_id"}
        calls = [
            ("editor.create_gameplay_class", dict(name=target, folder="Assets/Gameplay/Classes")),
            ("editor.set_gameplay_boolean_expression", dict(asset_id=asset, node_id=name, expression=expression,
                                                             variables=variables, preserve_existing=False)),
            ("editor.evaluate_gameplay_boolean_gate", dict(asset_id=asset, output_path=name, cases=cases)),
        ]
    return target, calls


def _gameplay_rule_plan(prompt, host, selection):
    from tech_connector.game_engine.integration.dcc_operation_service import (
        dcc_operation_registry, validate_dcc_operation_arguments,
    )

    parsed = _new_gameplay_rule(prompt, host)
    if not parsed or (selection.get("application") or selection.get("host") or host) != host:
        return {}
    target, operations = parsed
    registry = dcc_operation_registry(host)
    steps, calls = [], []
    for index, (key, params) in enumerate(operations):
        op = registry.get(key)
        if not op:
            return {}
        # The ordinary graph validator checks the actual dependency and the
        # executor binds the created asset ID. Check every literal here too.
        literals = params
        if host == "tech_connector" and index:
            literals = {**params, "asset_id": target}
        issues = validate_dcc_operation_arguments(host, key, literals, explicit_target=True)
        if issues:
            return {"blocked": True, "error": f"{key} contract rejected the inputs: {issues}"}
        steps.append(dict(step_id=f"step_{index+1}", action="execute" if op.mutates_project else "query",
                          objective=op.label, depends_on=[f"step_{index}"] if index else [],
                          success_condition="Read back the created asset and compare every Boolean input combination."))
        calls.append(dict(action_type="execute_dcc" if op.mutates_project else "query_dcc",
                          arguments=dict(host=host, operation=key, params=params), reason=op.label))
    return {"plan": dict(interpreted_request=prompt, host=host, target=target,
                         primary_route="action_graph", intent_category="dcc_execution",
                         goal_type="execute", deliverable="action_result", scope="host",
                         mutation_requested=True, execution_requested=True, confidence=1.0,
                         assumptions=["New Boolean flags are instance editable and default to false."],
                         literal_coverage=[{"start": 0, "end": len(prompt)}],
                         steps=steps, function_calls=calls, context_requests=[])}


def compile_registered_literal_request(prompt, understanding, semantic_contract, formulation, candidates, facts):
    """Prepare a reviewed graph candidate; never execute or grant approval."""
    if needs_contextual_planning(facts) or any(
            isinstance(row.get("value"), dict) and row["value"].get("reference_only")
            for row in candidates):
        return {}
    from tech_connector.game_engine.integration.dcc_operation_service import (
        dcc_operation_registry, validate_dcc_operation_arguments,
    )
    from tech_connector.services.dcc_development_context_service import read_development_context
    selection = facts.get("application_selection") or {}
    local_context_only = (
        (facts.get("settings") or {}).get("dcc_literal_planning_enabled") is not False
        and not any(facts.get(key) for key in ("attached_files", "attached_images", "attachments", "jira_task_context",
                    "jira_task_requirements", "task_context", "development_part"))
        and not any(str(row.get("kind") or "").startswith(("jira_", "development_part", "task_context")) for row in candidates))
    if (local_context_only and understanding.get("mutation_requested")
            and not understanding.get("read_only_requested") and not semantic_contract.get("read_only")):
        direct = _gameplay_rule_plan(prompt, understanding.get("host"), selection)
        if direct:
            return direct
    if (local_context_only and understanding.get("host")=="maya" and not
            (understanding.get("read_only_requested") or semantic_contract.get("read_only"))
            and (parsed:=parent_constraint_switch_request(prompt))):
        op=dcc_operation_registry("maya").get("rigging.wire_parent_constraint_switch")
        params=parsed["params"]
        if (op and op.preview.get("require_plan_binding") and op.inspection and not
                validate_dcc_operation_arguments("maya",op.preview["operation"],params,explicit_target=True)):
            direct=params["direct_target"].upper()
            complement="IK" if direct=="FK" else "FK"
            return {"plan":dict(interpreted_request=f"Drive the exact {direct} targets directly and the {complement} targets with the complementary weight.",
                host="maya",target=params["switch"],primary_route="action_graph",intent_category="dcc_execution",
                goal_type="execute",deliverable="action_result",scope="host",mutation_requested=True,execution_requested=True,
                confidence=1.0,context_requests=[],literal_coverage=parsed["evidence"],
                assumptions=["The existing switch is a normalized user scalar. Reviewed weights must not have drivers or locks.",
                             "The built-in inspector checks the current weights and wiring, not a range of poses."],
                steps=[
                    dict(step_id="resolve",action="query",objective="Resolve the named FK and IK targets to each constraint's native weight inputs",
                         depends_on=[],success_condition="Confirm exact target identity even when order is reversed or sparse"),
                    dict(step_id="wire",action="execute",objective=f"Drive {direct} directly and {complement} through the shared reverse node",
                         depends_on=["resolve"],success_condition="Connect only free weights without editing the targets or unrelated constraints"),
                    dict(step_id="check",action="query",objective="Read the actual connections and evaluated weight values",
                         depends_on=["wire"],success_condition=f"For every constraint, {direct} equals the switch and {complement} equals one minus it"),
                ],
                function_calls=[dict(action_type="execute_dcc",arguments=dict(host="maya",operation=op.key,params=params),
                                     reason=op.label)])}
    if (local_context_only and understanding.get("host") == "blender" and "digit pool" in prompt.lower() and
            not understanding.get("read_only_requested") and not semantic_contract.get("read_only")):
        digit_request = recognize_registered_literal_request(prompt, "blender")
        if digit_request and digit_request["operation"].key == "modeling.create_digit_instance_pool":
            params = digit_request["parsed"]["params"]
            op = digit_request["operation"]
            selection_host = selection.get("application") or selection.get("host") or "blender"
            port = selection.get("port") if selection_host == "blender" else None
            observed = read_development_context("blender", targets=[params["name"]], session_port=port, allow_missing=True)
            evidence = {"kind":"dcc_development_context","source":"live_dcc_development_context","value":observed}
            if not observed.get("ok") or not observed.get("safe_to_bind"):
                return {"blocked":True,"context":evidence,"error":"Bind the intended Blender scene before planning the glyph grid."}
            if params["name"] not in observed.get("missing_targets", []):
                return {"blocked":True,"context":evidence,"error":"A Blender object already uses the requested grid name. Choose an unused name."}
            details = (
                ("pool", "Generate separate native curve instances from the editable digit string", "The pool contains the requested glyphs."),
                ("grid", "Build the grid with the requested dimensions", "There is one point per requested cell."),
                ("sample", "Choose one glyph at each cell using Pick Instance and the supplied seed", "The output holds individual glyph instances."),
                ("update", "Drive the sampling range from the live instance count", "Changing the digit string cannot leave a stale selection range."),
                ("join", "Pass the pool through Join Geometry without realizing its instances", "Read back the controls and join-to-picker wiring."),
            )
            return {"context":evidence,"plan":dict(
                interpreted_request=f"Build {params['name']} as a {params['columns']} by {params['rows']} grid of digit curve instances.",
                primary_route="action_graph", host="blender", target=params["name"], scope="host",
                intent_category="dcc_execution", goal_type="execute", deliverable="action_result",
                mutation_requested=True,execution_requested=True,confidence=1.0,context_requests=[],
                literal_coverage=["Full request bound to registered digit pool builder and an absent object in the selected scene"],
                steps=[dict(step_id=key,action="query" if key=="join" else "execute",objective=objective,
                    depends_on={"pool":[],"grid":[],"sample":["pool","grid"],"update":["sample"],"join":["update"]}[key],
                    success_condition=success) for key,objective,success in details],
                function_calls=[dict(action_type="execute_dcc",arguments=dict(host="blender",operation=op.key,params=params),
                                     reason=op.label)])}
    if local_context_only and understanding.get("host") == "unreal" and not (
            understanding.get("read_only_requested") or semantic_contract.get("read_only")):
        if params := _explicit_blueprint_boolean_member(prompt):
            target = params["blueprint_path"]
            writer = dcc_operation_registry("unreal").get("blueprint.create_variable")
            if not (writer and writer.inspection and not validate_dcc_operation_arguments(
                    "unreal", writer.key, params, explicit_target=True)):
                return {}
            if not any(row.get("kind") == "unreal_blueprint_context" and isinstance(row.get("value"), dict)
                       and row["value"].get("ok") and row["value"].get("target_asset") == target
                       and row["value"].get("fingerprints", {}).get(target) not in (None, "absent")
                       for row in candidates):
                return {"blocked":True, "error":"Inspect the exact Blueprint in the selected Unreal session before adding the member."}
            return {"plan":dict(interpreted_request=prompt, host="unreal", target=target, primary_route="action_graph",
                intent_category="dcc_execution", goal_type="execute", deliverable="action_result", scope="host",
                mutation_requested=True, execution_requested=True, confidence=1.0, context_requests=[],
                literal_coverage=["Exact Blueprint package, Boolean member name and default; independent member readback."],
                steps=[dict(step_id="declare", action="execute", objective=writer.label, depends_on=[],
                            success_condition="Independent readback verifies the declared native type and generated default")],
                function_calls=[dict(action_type="execute_dcc", arguments=dict(host="unreal", operation=writer.key, params=params),
                                     reason=writer.label)])}
        if params := _unreal_actor_binding_repair(prompt):
            writer = dcc_operation_registry("unreal").get("sequencer.repair_actor_binding")
            if writer and writer.inspection and writer.preview.get("require_plan_binding") and not validate_dcc_operation_arguments(
                    "unreal",writer.preview["operation"],params,explicit_target=True):
                return {"plan":dict(
                    interpreted_request=f"Reconnect {params['binding_name']} to the exact existing level actor {params['actor_name']}.",
                    primary_route="action_graph",host="unreal",target=params["sequence_path"],scope="host",
                    intent_category="dcc_execution",goal_type="execute",deliverable="action_result",
                    mutation_requested=True,execution_requested=True,confidence=1.0,context_requests=[],
                    assumptions=["Only the named unresolved classic root binding is in scope. No packages will be saved.",
                                 "The post-edit inspector resolves the native actor reference, not playback."],
                    literal_coverage=["Exact target asset, unique broken binding, exact level actor, preserve authoring, no save."],
                    steps=[
                        dict(step_id="resolve",action="query",objective="Read the exact broken binding, GUID, authored tracks and replacement actor",
                             depends_on=[],success_condition="Capture the same editor-world actor and one repairable unresolved root binding"),
                        dict(step_id="repair",action="execute",objective="Replace only that binding's stale native actor reference",
                             depends_on=["resolve"],success_condition="Keep the original binding GUID, track data and sibling bindings"),
                        dict(step_id="verify",action="query",objective="Resolve the original binding ID in the native scene",
                             depends_on=["repair"],success_condition="Exactly one reference resolves to the requested actor; no save"),
                    ],
                    function_calls=[dict(action_type="execute_dcc",arguments=dict(host="unreal",operation=writer.key,params=params),
                                         reason=writer.label)])}
        if params := _unreal_procedural_mesh_save(prompt):
            writer = dcc_operation_registry("unreal").get("level.save_procedural_mesh")
            if writer and writer.inspection and writer.preview.get("require_plan_binding") and not validate_dcc_operation_arguments(
                    "unreal", writer.preview["operation"], params, explicit_target=True):
                return {"plan":dict(
                    interpreted_request="Save the named Unreal level package with the generated procedural mesh already in it.",
                    primary_route="action_graph",host="unreal",target=params["level_path"],scope="host",
                    intent_category="dcc_execution",goal_type="execute",deliverable="action_result",
                    mutation_requested=True,execution_requested=True,confidence=1.0,context_requests=[],
                    assumptions=["The entire named level package is in scope. Other levels and assets are not saved.",
                                 "This plan checks the saved file and section fingerprint without reopening the map or starting Play."],
                    literal_coverage=["Exact open level package, actor, and component. Save only; no runtime regeneration."],
                    steps=[
                        dict(step_id="bind",action="query",objective="Read the named level, native actor and generated section buffers",
                             depends_on=[],success_condition="Bind the exact map file and native section fingerprint before approving the save"),
                        dict(step_id="save",action="execute",objective="Save only the named level package with its existing mesh sections",
                             depends_on=["bind"],success_condition="Unreal reports a successful save of that package"),
                        dict(step_id="verify",action="query",objective="Read back the saved file and compare the live geometry",
                             depends_on=["save"],success_condition="The file exists, the level is clean, and the section fingerprint is unchanged"),
                    ],
                    function_calls=[dict(action_type="execute_dcc",arguments=dict(host="unreal",operation=writer.key,params=params),
                                         reason=writer.label)])}
        root_plan = _unreal_missing_root_plan(prompt, facts, candidates)
        if root_plan:
            return root_plan
        collision_plan = _unreal_spline_visibility_plan(prompt, facts, candidates)
        if collision_plan:
            return collision_plan
        if params := _unreal_handoff_request(prompt):
            writer = dcc_operation_registry('unreal').get('sequencer.apply_character_handoff')
            if (writer and writer.inspection and writer.preview.get('require_plan_binding')
                    and not validate_dcc_operation_arguments('unreal',writer.preview['operation'],params,explicit_target=True)):
                return {"plan":dict(interpreted_request=prompt,host='unreal',primary_route='action_graph',
                    intent_category='dcc_execution',goal_type='execute',deliverable='action_result',scope='host',
                    mutation_requested=True,execution_requested=True,confidence=1.0,context_requests=[],
                    literal_coverage=['Exact sequence, character binding, section ranges, root destinations, offsets and completion; no save'],
                    steps=[
                        dict(step_id='preflight',action='query',objective='Check the exact active clips and competing transform tracks',
                             depends_on=[],success_condition='Bind the proposed change to the live authored section revisions'),
                        dict(step_id='configure',action='execute',objective=writer.label,depends_on=['preflight'],
                             success_condition='Apply only the reviewed section settings, without saving'),
                        dict(step_id='verify',action='query',objective='Independently read back the authored settings',depends_on=['configure'],
                             success_condition='Authoring checks pass; gameplay handoff is not considered verified until PIE') ],
                    function_calls=[dict(action_type='execute_dcc',arguments=dict(host='unreal',operation=writer.key,params=params),
                                         reason=writer.label)])}
    lods = _unreal_lod_batch(prompt) if local_context_only and understanding.get("host") == "unreal" else {}
    if lods and not understanding.get("read_only_requested") and not semantic_contract.get("read_only"):
        op = dcc_operation_registry("unreal").get("assets.configure_static_mesh_lods")
        if op and op.preview.get("prepare_in_plan") and op.inspection:
            return {"plan":dict(interpreted_request=prompt, host="unreal", primary_route="action_graph",
                intent_category="dcc_execution", goal_type="execute", deliverable="action_result", scope="host",
                mutation_requested=True, execution_requested=True, confidence=1.0, context_requests=[],
                literal_coverage=["Explicit asset paths, strictly decreasing LOD ratios and manual screen thresholds"],
                steps=[
                    dict(step_id="inspect",action="query",objective="Read the exact static meshes and their current LOD state",
                         depends_on=[],success_condition="Resolve every asset and capture its fingerprint"),
                    dict(step_id="generate",action="execute",objective="Generate LODs with the requested ratios and screen sizes",
                         depends_on=["inspect"],success_condition="The named meshes gain the requested LOD count"),
                    dict(step_id="verify",action="query",objective="Verify native geometry and screen thresholds",
                         depends_on=["generate"],success_condition="LOD0, materials, and unrelated assets stay unchanged")],
                function_calls=[dict(action_type="execute_dcc", arguments=dict(host="unreal", operation=op.key, params=lods),
                                     reason=op.label)])}
    uv_edges = re.fullmatch(
        r'(?:in maya,?\s+)?(?:find|list|inspect) (?:the )?(?:OpenMaya )?(?:UV|texture) border edges '
        r'(?:among|in|within) (?:the |my )?(?:current |selected )?(?:edge selection|selected edges)'
        r'(?: in UV set "([\w:]+)")?(?:,? separating UV seams from open mesh edges)?\.?',
        prompt.strip(), re.I)
    if understanding.get("host") == "maya" and uv_edges and local_context_only:
        port = selection.get("port")
        selected_host = selection.get("application") or selection.get("host")
        if selected_host and selected_host != "maya":
            return {"blocked": True, "error": "Select mesh edges in the intended Maya session."}
        context = read_development_context("maya", targets=[], session_port=port, allow_missing=False)
        evidence = {"kind":"dcc_development_context", "source":"live_dcc_development_context", "value":context}
        selected = context.get("selection") or {}
        entries = selected.get("entries") or []
        shapes = {row.get("shape") for row in entries}
        if (not context.get("ok") or not context.get("safe_to_bind") or not selected.get("complete")
                or not entries or len(shapes) != 1 or None in shapes
                or any(row.get("kind") != "edge" or not row.get("complete") for row in entries)):
            return {"blocked":True, "context":evidence, "error":"Select edges on a single Maya mesh for the UV-border check."}
        operation = dcc_operation_registry("maya").get("geometry.inspect_uv_border_edges")
        params = {"mesh_name":next(iter(shapes)), "edge_ids":sorted({i for row in entries for i in row.get("indices", [])})}
        if uv_edges[1]:
            params["uv_set"] = uv_edges[1]
        if not operation or not params["edge_ids"] or validate_dcc_operation_arguments("maya", operation.key, params, explicit_target=True):
            return {"blocked":True, "context":evidence, "error":"Use a supported set of selected edges for UV-border inspection."}
        return {"context":evidence, "plan":dict(interpreted_request=prompt, host="maya", primary_route="action_graph",
            intent_category="dcc_query", goal_type="execute", deliverable="action_result", scope="selection",
            mutation_requested=False, execution_requested=True, confidence=1.0,
            context_requests=[], literal_coverage=["exact Maya mesh shape and selected edge indices"],
            steps=[dict(step_id="query", action="query", objective="Classify the selected Maya edges by UV continuity",
                        depends_on=[], success_condition="Return UV seams, open mesh edges and continuous edges for this selection")],
            function_calls=[dict(action_type="query_dcc", arguments=dict(host="maya", operation=operation.key, params=params),
                                 reason=operation.label)])}
    for source in (semantic_contract, formulation):
        if any(source.get(key) for key in ("unresolved_fields", "blocking_unknowns", "unknowns", "requires_clarification")):
            return {}
        for key in ("constraints", "relationships", "expected_outputs"):
            for item in source.get(key) or []:
                text = item if isinstance(item, str) else item.get("text", "") if isinstance(item, dict) else ""
                if key == "expected_outputs" and text in {"execution_result", "action_result", "validation_result"}:
                    continue
                if not text or " ".join(text.lower().split()) not in " ".join(prompt.lower().split()):
                    return {}
    # A completely consumed sequence can use the same registered contracts as
    # one literal request. Never execute a prefix if any remaining step needs
    # semantic planning, carries attached context, or targets another host.
    read_hint = recognize_registered_literal_request(prompt, understanding.get("host", ""))
    sequence = _compile_registered_sequence(prompt, understanding, semantic_contract, candidates, facts, read_hint)
    if sequence:
        return sequence
    if (read_hint and not read_hint.get('sequence') and not read_hint["operation"].mutates_project
            and local_context_only):
        operation = read_hint["operation"]
        steps = [{"step_id": "query", "action": "query", "objective": operation.label,
                  "depends_on": [], "success_condition": "Return the registered native query result"}]
        if operation.key == "editor.preview_room_layout":
            from tech_connector.game_engine.assets.procedural_room_layout import ROOM_LAYOUT_STAGES
            steps = [
                {"step_id": key, "action": "query", "objective": objective,
                 "depends_on": [ROOM_LAYOUT_STAGES[i-1][0]] if i else [],
                 "success_condition": condition}
                for i, (key, objective, condition) in enumerate(ROOM_LAYOUT_STAGES)
            ]
        interpretation, assumptions, target = prompt, [], ""
        if operation.key == "editor.preview_continuous_reach":
            spec = read_hint["parsed"]["params"]["spec"]
            target = f"Point unit at {spec['origin']}, movement budget {spec['budget']}"
            interpretation = "Compute the point-unit's shortest unobstructed routes and a conservative polygonal movement overlay."
            assumptions = ["The unit has zero footprint and may follow obstacle boundaries.",
                           "Probe distances are continuous. The overlay is a conservative approximation and can omit narrow reachable slivers."]
            stages = [
                ("arena","Validate arena, obstacle boundaries and start location",[],"Reject malformed or intersecting polygon inputs."),
                ("sight","Connect only obstacle corners that are mutually visible",["arena"],"No graph edge enters an obstacle interior."),
                ("cost","Calculate shortest travel costs through visible corners",["sight"],"Charge each segment of the detour against the total movement budget."),
                ("probes","Check exact point routes and distinguish range from straight-line distance",["cost"],"Reachable and unreachable selections match their unobstructed path lengths."),
                ("overlay","Certify overlay cells under the remaining movement budget",["cost"],"Every included cell is clear along at least one proven affordable route."),
                ("rings","Trace outer contours and obstacle holes",["overlay"],"Keep interior exclusions instead of connecting across blocked geometry."),
                ("scope","Report precision and bounded work",["probes","rings"],"Keep exact probe distances distinct from the sampled overlay and report the sample count."),
            ]
            steps = [dict(step_id=key,action="query",objective=objective,depends_on=deps,success_condition=check)
                     for key,objective,deps,check in stages]
        if operation.key == "editor.preview_streamed_rivers":
            spec = read_hint["parsed"]["params"]["spec"]
            interpretation = "Route the rivers over the shared seeded terrain and sample only the requested fine-resolution chunks."
            target = f"{len(spec['chunks'])} authored terrain chunks, world seed {spec['seed']}"
            assumptions = ["The preview uses one bounded coarse graph and world-coordinate samples.",
                           "This is a read-only grid preview, not live 3D streaming or hydraulic simulation."]
            stages = [
                ("terrain","Generate deterministic terrain in global coordinates",[],"Sampling a shared coordinate reproduces its terrain height."),
                ("heads","Place the requested distinct seeded river sources",["terrain"],"Each head starts on elevated land."),
                ("outlets","Find boundary-connected ocean and route from each source to that global outlet",["terrain","heads"],
                 "Coarse paths reach sea even when the selected chunks do not include the outlet."),
                ("interior","Collect river segments that cross the requested chunk windows",["outlets"],
                 "An interior chunk includes rivers that originate outside its bounds."),
                ("width","Rasterize the continuous curve with one world-space width across resolutions",["interior"],
                 "Overlapping sample coordinates preserve the river mask when resolution changes."),
                ("connected","Check that refined river samples remain connected",["width"],"Refined sampling introduces no gaps between coarse tiles."),
                ("seams","Compare shared edges of neighboring chunks",["terrain","width"],"Terrain, channel bed and river mask agree exactly along the seam."),
                ("order","Make each requested window independent of other loads or request order",["seams","connected"],
                 "An isolated or reordered query reproduces the same patch."),
                ("budget","Account for only the requested fine samples and one bounded coarse world",["order"],
                 "Do not allocate a full high-resolution height field."),
            ]
            steps = [dict(step_id=key,action="query",objective=objective,depends_on=pred,success_condition=check)
                     for key,objective,pred,check in stages]
        if operation.key == "editor.preview_rpg_pacing":
            spec = read_hint["parsed"]["params"]["spec"]
            target = f"Level 1 to {spec['level_cap']} pacing with seed {spec['seed']}"
            interpretation = "Preview a full RPG progression schedule with seeded peaks, exact XP and per-turn reinforcement budgets."
            assumptions = ["Difficulty is an authored intensity target, not proof of game balance or player enjoyment.",
                           "New tiers unlock at the specified level, including the level cap. No combat will run."]
            stages = [
                ("xp", "Compute the required XP for each advance through the cap", [], "The previous-level XP formula and cap are preserved."),
                ("tiers", "Bind authored equipment unlocks to player levels", [], "Every level has the appropriate equipment tier."),
                ("encounters", "Set encounter counts from the first cycle through the last", ["xp"], "The encounter counts follow the authored growth."),
                ("timeline", "Lay out encounter turns and party action capacity", ["encounters"], "The schedule has contiguous turns and the correct action counts."),
                ("shape", "Generate seeded peaks and valleys over the rising baseline", ["encounters"], "A seed changes the shape without changing the underlying progression constraints."),
                ("apportion", "Assign each cycle's exact XP across its encounter curve", ["xp","shape"], "The fights add up to that level's exact required XP."),
                ("reinforcements", "Distribute each fight budget into turn-level reinforcement budgets", ["timeline","tiers","apportion"],
                    "Every turn has the correct tier and the turn budgets sum to the fight total."),
                ("checkpoints", "Report cumulative XP, turn and equipment at each level-up", ["reinforcements"],
                    "Each checkpoint reconciles to the end of its encounter cycle."),
            ]
            steps = [dict(step_id=key,action="query",objective=objective,depends_on=pred,success_condition=check)
                     for key,objective,pred,check in stages]
        if operation.key == "editor.preview_chunk_persistence":
            target = "supplied tile world, animal route, and checkpoint"
            interpretation = ("Keep only the player's 3×3 neighborhood resident, but continue obstacle-aware "
                              "movement and retain sparse world changes outside it.")
            assumptions = ["A tile rehearsal, not a level edit. Flood depths are authored events, not fluid simulation."]
            stages = [
                ("residency", "Resolve the 32×32 chunks and the player's 3×3 loading window", [],
                 "Only the window clipped to world edges is resident on each tick."),
                ("route", "Route the animal through sparse obstacles across chunk boundaries", [],
                 "Check every traveled tile is walkable even when its chunk is not loaded."),
                ("advance", "Advance the animal independently of the loading window", ["residency", "route"],
                 "Record the real path through unloaded chunks and apply only the supplied flood events."),
                ("observe", "Expose live tracks and flood changes when the player returns", ["advance"],
                 "Show only changes in resident chunks and expire tracks at the requested age."),
                ("resume", "Restore the sparse checkpoint and replay the remainder independently", ["advance", "observe"],
                 "The resumed track, flood, and animal state must match uninterrupted simulation."),
            ]
            steps = [dict(step_id=key, action="query", objective=objective, depends_on=deps, success_condition=check)
                     for key, objective, deps, check in stages]
        if operation.key == "editor.preview_cooperative_navigation":
            spec = read_hint["parsed"]["params"]["spec"]
            target = f"{len(spec['agents'])} authored agents and {len(spec['events'])} timed updates"
            interpretation = ("Preview shared-time routes for the player, allied followers and independently wandering units "
                              "while keeping movement continuous at each supplied update.")
            assumptions = ["The supplied events drive input and follower checks. Followers stage near the leader's destination.",
                           "This is a bounded grid rehearsal, not live AI or physics in Play in Editor."]
            steps = [{"step_id":"baseline","action":"query","objective":"Validate eight-way terrain and establish the shared-clock routes",
                      "depends_on":[],"success_condition":"No corner cutting or overlapping route segments."}]
            for index,event in enumerate(spec["events"],1):
                steps.append(dict(step_id=f"update_{index}",action="query",
                    objective=f"Replan on the {event['at_ms']} ms input and follower snapshot",
                    depends_on=[steps[-1]["step_id"]],
                    success_condition="Keep the already traveled path, apply movement updates from the true position, and preserve separation."))
        if operation.key == "editor.preview_portal_navigation":
            spec = read_hint["parsed"]["params"]["spec"]
            interpretation = ("Rehearse NPC and escort routes through the supplied room graph. "
                              "Check each proposed change without moving actors or editing the workspace.")
            target = f"{len(spec['rooms'])} authored rooms, {len(spec['proposals'])} portal proposals"
            assumptions = ["Use the supplied observed-room snapshots. This does not measure visibility in a 3D scene."]
            steps = [{"step_id": "baseline", "action": "query", "objective": "Resolve NPC, escort and squad routes before any rewiring",
                      "depends_on": [], "success_condition": "Record shortest available paths and at least one squad exit."}]
            for i, proposal in enumerate(spec["proposals"], 1):
                links = ", ".join(change["portal"] for change in proposal["changes"])
                observed = ", ".join(proposal["observed"]) or "none"
                steps.append({"step_id": f"proposal_{i}", "action": "query",
                              "objective": f"Evaluate proposal {i} for {links} (observed rooms: {observed})",
                              "depends_on": [steps[-1]["step_id"]],
                              "success_condition": "Reject watched, exterior, or squad-trapping changes without modifying routes. "
                                                   "Otherwise recompute routes and invalidate the previous revision."})
        return {"plan": {"interpreted_request": interpretation, "primary_route": "action_graph", "host": read_hint["host"],
            **({"target": target, "assumptions": assumptions} if target else {}),
            "intent_category": "dcc_query", "goal_type": "execute", "deliverable": "action_result", "scope": "host",
            "mutation_requested": False, "execution_requested": True, "confidence": 1.0,
            "steps": steps,
            "function_calls": [{"action_type": "query_dcc", "arguments": {"host": read_hint["host"],
                "operation": operation.key, "params": read_hint["parsed"]["params"]}, "reason": operation.label}],
            "context_requests": [], "literal_coverage": read_hint["parsed"].get("evidence", [])}}
    if (not understanding.get("mutation_requested") or understanding.get("read_only_requested")
            or semantic_contract.get("read_only") or (facts.get("settings") or {}).get("dcc_literal_planning_enabled") is False):
        return {}
    if any(facts.get(key) for key in ("attached_files", "attached_images", "attachments", "jira_task_context",
            "jira_task_requirements", "task_context", "development_part")):
        return {}
    if any(row.get("kind") in {"development_part", "task_context"} or str(row.get("kind") or "").startswith("jira_") for row in candidates):
        return {}
    if (understanding.get('host') == 'tech_connector' and read_hint.get('inventory_pair')
            and facts.get('project_root')):
        entries = read_hint['sequence']
        return dict(plan=dict(interpreted_request=prompt, host='tech_connector', primary_route='action_graph',
            intent_category='dcc_execution', goal_type='execute', deliverable='action_result', scope='host',
            execution_requested=True, mutation_requested=True, confidence=1.0, context_requests=[],
            literal_coverage={'fully_consumed_stages':len(entries)},
            steps=[dict(step_id='asset_'+str(i), action='execute', objective=e['operation'].label,
                        depends_on=[], success_condition='Read back the created asset and verify its settings')
                   for i,e in enumerate(entries,1)],
            function_calls=[dict(action_type='execute_dcc', arguments=dict(host='tech_connector',
                operation=e['operation'].key, params=e['parsed']['params']), reason=e['operation'].label)
                for e in entries]))
    # Only a completely consumed, explicit existing-mesh edit may skip inference.
    # Do not interpret scene creation rules as permission to overwrite a target.
    if understanding.get('host')=='blender' and (edit:=_active_animation_edit(prompt)):
        selection=facts.get('application_selection') or {}
        if (selection.get('application') or selection.get('host') or 'blender')!='blender':
            return {}
        names=[]
        op=dcc_operation_registry('blender').get(edit[0])
        if not op or not op.inspection or not op.preview.get('require_plan_binding'):
            return {}
        context=read_development_context('blender',targets=names,max_chars=48000,session_port=selection.get('port'),allow_missing=False)
        evidence={'kind':'dcc_development_context','source':'live_dcc_development_context','value':context}
        if not context.get('ok') or not context.get('safe_to_bind') or context.get('missing_targets'):
            return {'blocked':True,'context':evidence,'error':context.get('error') or 'Resolve the active animated object in the selected Blender session.'}
        names=context.get('target_names') or []
        if len(names)!=1:
            message = ('Select one Blender object containing the named Mask modifier.'
                       if op.key=='animation.set_mask_visibility_driver' else
                       'Select one active animated object in Blender.')
            return {'blocked':True,'context':evidence,'error':message}
        params={'object_name':names[0],**edit[1]}
        return dict(context=evidence,plan=dict(interpreted_request=prompt,host='blender',primary_route='action_graph',
            intent_category='dcc_execution',goal_type='execute',deliverable='action_result',scope='host',
            execution_requested=True,mutation_requested=True,confidence=1.0,context_requests=[],
            literal_coverage={'fully_consumed_stages':1},
            steps=[dict(step_id=op.key.split('.')[-1],action='execute',objective=op.label,depends_on=[],
                        success_condition=('Read back the same modifier and confirm the requested polarity'
                            if op.key=='animation.set_mask_visibility_driver' else
                            'Verify selected channel keys and unchanged context'))],
            function_calls=[dict(action_type='execute_dcc',arguments=dict(host='blender',operation=op.key,params=params),reason=op.label)]))
    if understanding.get('host') == 'blender' and (binding := shape_key_driver_request(prompt)):
        selection = facts.get('application_selection') or {}
        if (selection.get('application') or selection.get('host') or 'blender') != 'blender':
            return {}
        params = binding['params']
        names = [params[key] for key in ('source_object', 'target_object')]
        context = read_development_context('blender', targets=names, max_chars=48000,
                                           session_port=selection.get('port'), allow_missing=False)
        evidence = {'kind':'dcc_development_context', 'source':'live_dcc_development_context', 'value':context}
        if not context.get('ok') or not context.get('safe_to_bind') or context.get('missing_targets'):
            return {'blocked':True, 'context':evidence,
                    'error':context.get('error') or 'Resolve both named meshes in the selected Blender session.'}
        source = f"{params['source_object']} / {params['source_key']}"
        target = f"{params['target_object']} / {params['target_key']}"
        stages = [
            ('resolve','query',f'Check {source} and {target} are the intended native Key targets',[],
             'The source slider is manual and the destination does not have an existing driver or active animation.'),
            ('link','execute',f'Link {target} one-to-one to {source}',['resolve'],
             'Add just the destination driver. Do not key or replace other animation.'),
            ('readback','query','Read the native binding and evaluated destination value',['link'],
             'The binding points to the exact source Key and the current evaluated destination matches it.'),
        ]
        return dict(context=evidence, plan=dict(
            interpreted_request=f'Use the editable {source} slider to drive {target} one-to-one.',
            target=target, host='blender', primary_route='action_graph', intent_category='dcc_execution',
            goal_type='execute', deliverable='action_result', scope='host', execution_requested=True,
            mutation_requested=True, confidence=1.0, context_requests=[], literal_coverage=binding['evidence'],
            steps=[dict(step_id=key, action=action, objective=objective, depends_on=deps, success_condition=check)
                   for key, action, objective, deps, check in stages],
            function_calls=[dict(action_type='execute_dcc', arguments=dict(host='blender',
                operation='animation.link_shape_key_driver', params=params), reason=stages[1][2])]))
    if understanding.get('host')=='blender' and (params:=_hair_profile(prompt) or _metric_panels(prompt)):
        selection=facts.get('application_selection') or {}
        if (selection.get('application') or selection.get('host') or 'blender')!='blender':
            return {}
        hair = 'hair' in params
        names=[params[k] for k in ('hair','surface','profile')] if hair else params['names']
        op=dcc_operation_registry('blender').get('geometry.apply_hair_profile' if hair else 'material.apply_metric_panels')
        if not op or not op.inspection or not op.preview.get('require_plan_binding'):
            return {}
        context=read_development_context('blender',targets=names,max_chars=48000,session_port=selection.get('port'),allow_missing=False)
        evidence={'kind':'dcc_development_context','source':'live_dcc_development_context','value':context}
        if not context.get('ok') or not context.get('safe_to_bind') or context.get('missing_targets'):
            return {'blocked':True,'context':evidence,'error':context.get('error') or 'Resolve all target objects in the selected Blender session.'}
        return dict(context=evidence,plan=dict(interpreted_request=prompt,host='blender',primary_route='action_graph',
            intent_category='dcc_execution',goal_type='execute',deliverable='action_result',scope='host',
            execution_requested=True,mutation_requested=True,confidence=1.0,context_requests=[],
            literal_coverage={'fully_consumed_stages':1},
            steps=[dict(step_id='hair_profile' if hair else 'metric_uv',action='execute',objective=op.label,depends_on=[],
                        success_condition='Verify generated mesh and four controls' if hair else 'Verify physical repeat, shared material and panel transforms')],
            function_calls=[dict(action_type='execute_dcc',arguments=dict(host='blender',operation=op.key,params=params),reason=op.label)]))
    if understanding.get('host')=='maya' and (rows:=_complete_live_sculpt(prompt)):
        selection=facts.get('application_selection') or {}
        if (selection.get('application') or selection.get('host') or 'maya')!='maya':
            return {}
        names=[row['destination'] for row in rows]+list(rows[0]['sources'])
        op=dcc_operation_registry('maya').get('rigging.apply_live_deltas')
        if not op or not op.inspection or not op.preview.get('require_plan_binding'):
            return {}
        context=read_development_context('maya',targets=names,session_port=selection.get('port'),allow_missing=False)
        evidence={'kind':'dcc_development_context','source':'live_dcc_development_context','value':context}
        if not context.get('ok') or not context.get('safe_to_bind') or context.get('missing_targets'):
            return {'blocked':True,'context':evidence,'error':context.get('error') or 'Resolve all sculpt meshes in the selected Maya session.'}
        inspections=[]
        if len(rows)>1:
            # Capture every target before the first edit. Reuse the normal
            # inspection snapshots so approval checks later destinations too.
            from tech_connector.services.prompt.prompt_context_request_service import read_registered_inspection_context
            port=context.get('session_port')
            if not port:
                return dict(blocked=True,context=evidence,error='Reconnect the reviewed Maya session.')
            reads=[dict(kind='dcc_registered_inspection',host='maya',session_port=port,
                        target=op.preview['operation'],params=row,max_chars=48000) for row in rows]
            captured=read_registered_inspection_context(reads,facts=facts)
            resolved=set()
            for row in rows:
                receipt=next((r for r in captured.values() if r.get('params')==row and r.get('session_port')==port
                              and r.get('operation')==op.preview['operation']),{})
                result=receipt.get('result') or {}
                path=result.get('destination') if isinstance(result,dict) else None
                if (not receipt.get('read_completed') or not path or path in resolved
                        or not result.get('read_only') or not result.get('context_fingerprint')):
                    return dict(blocked=True,context=evidence,error='Check sculpt topology, mesh history and unique target: '+row['destination'])
                resolved.add(path)
                inspections.append(dict(kind='dcc_registered_inspection',source='live_registered_inspection',value=receipt))
        return {'context':evidence,'inspections':inspections,'plan':dict(interpreted_request=prompt,host='maya',primary_route='action_graph',
            intent_category='dcc_execution',goal_type='execute',deliverable='action_result',scope='host',
            execution_requested=True,mutation_requested=True,confidence=1.0,context_requests=[],
            literal_coverage={'fully_consumed_stages':len(rows)},
            steps=[dict(step_id='sculpt_'+str(i),action='execute',objective=op.label+' '+row['destination'],depends_on=[],
                        success_condition='Verify live source, rest pair and signed weights') for i,row in enumerate(rows,1)],
            function_calls=[dict(action_type='execute_dcc',arguments=dict(host='maya',operation=op.key,params=params),
                                 reason=op.label) for params in rows])}
    if any(stage.get("uncovered_outcomes") for row in candidates if isinstance(row.get("value"), dict)
           for stage in row["value"].get("stages") or []):
        return {}
    host = str(understanding.get("host") or "")
    for operation in dcc_operation_registry(host).values():
        contract = getattr(operation, "literal_planning", {})
        if not contract or not operation.inspection or not operation.mutates_project:
            continue
        module, function = contract["parser"].rsplit(".", 1)
        parsed = getattr(importlib.import_module(module), function)(prompt)
        if not parsed.get("complete"):
            continue
        params = parsed["params"]
        if validate_dcc_operation_arguments(host, operation.preview["operation"] if contract.get("existing_target") else operation.key, params, explicit_target=True):
            return {}
        target = params[contract["target_parameter"]]
        if contract.get("target_mapping_keys") and isinstance(target, dict):
            target = list(target)
        selection = facts.get("application_selection") or {}
        selected_app = str(selection.get("application") or selection.get("host") or "")
        port = selection.get("port") if not selected_app or re.search(r"\b" + re.escape(host) + r"\b", selected_app, re.I) else None
        targets = ([params[name] for name in contract["context_target_parameters"]]
                   if contract.get("context_target_parameters")
                   else target if isinstance(target, list) else [target])
        context = read_development_context(host, targets=targets, session_port=port, allow_missing=True,
                                           max_chars=48000 if contract.get("existing_target") else 14000)
        evidence = {"kind": "dcc_development_context", "source": "live_dcc_development_context", "value": context}
        if not context.get("ok") or not context.get("safe_to_bind"):
            return {"blocked": True, "context": evidence, "error": context.get("error") or "Connect the intended host session before preparing an edit."}
        if contract.get("existing_target"):
            if (context.get("missing_targets") or not operation.preview.get("require_plan_binding")
                    or (selected_app and port is None and selection.get("port"))):
                return {"blocked":True,"context":evidence,"error":"Resolve the existing target in the selected session."}
        elif target not in context.get("missing_targets", []):
            # Creation language does not authorize silently overwriting an
            # existing object. Let the normal context-aware planner resolve it.
            return {"context": evidence}
        plan = {"interpreted_request": prompt, "primary_route": "action_graph", "host": host,
            **({"target": target} if contract.get("context_target_parameters") else {}),
            "intent_category": "dcc_execution", "goal_type": "execute", "deliverable": "action_result", "scope": "host",
            "mutation_requested": True, "execution_requested": True, "confidence": 1.0,
            "steps": contract.get("steps") or [{"step_id": "build", "action": "execute", "objective": operation.label,
                "depends_on": [], "success_condition": "Registered independent inspector verifies the requested values"}],
            "assumptions": list(contract.get("assumptions") or []),
            "function_calls": [{"action_type": "execute_dcc", "arguments": {"host": host, "operation": operation.key, "params": params},
                "reason": operation.label}], "context_requests": [], "literal_coverage": parsed["evidence"]}
        return {"plan": plan, "context": evidence}
    return {}


def _compile_registered_sequence(prompt, understanding, semantic_contract, candidates, facts, single):
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_stages,dcc_operation_registry,validate_dcc_operation_arguments
    from tech_connector.services.dcc_development_context_service import read_development_context
    if ((facts.get('settings') or {}).get('dcc_literal_planning_enabled') is False
            or any(facts.get(key) for key in ('attached_files','attached_images','attachments','jira_task_context','jira_task_requirements','task_context','development_part'))
            or any(str(row.get('kind') or '').startswith(('jira_','development_part','task_context')) for row in candidates)):
        return {}
    host=str(understanding.get('host') or '')
    stages=dcc_request_stages(prompt,host=host)
    if len(stages) == 1:
        # Exact, independently checkable allocations have the same contract
        # singly as in a sequence. Match the original, unstripped request.
        if not facts.get("project_root"):
            return {}
        if not single.get("allocated_target") or single.get("sequence") or single["host"] != host:
            return {}
        stages = [prompt]
    elif not 2 <= len(stages) <= 20:
        return {}
    registry=dcc_operation_registry(host);resolved=[];targets=[]
    allocated = set()
    for stage in stages:
        stage=re.sub(r'^\s*\d+[.)]\s+','',stage)
        read = single if len(stages) == 1 else recognize_registered_literal_request(stage, host, _allow_sequence=False)
        if read and read['host']==host and not read['operation'].mutates_project:
            # File publishing/rendering is not a pure observation even when it
            # leaves the project scene unchanged. Keep those on their normal path.
            if not _inspection_operation(read['operation']):return {}
            resolved.append((read['operation'],read['parsed']['params']));continue
        if not understanding.get('mutation_requested') or understanding.get('read_only_requested') or semantic_contract.get('read_only'):return {}
        if read and read.get("allocated_target") and read["host"] == host:
            if not facts.get("project_root"):
                return {}
            params = read["parsed"]["params"]
            identity = params["name"].casefold()
            if identity in allocated:
                return {}
            allocated.add(identity)
            resolved.append((read["operation"], params))
            continue
        matched=None
        for operation in registry.values():
            contract=getattr(operation,'literal_planning',{})
            if not contract or not operation.mutates_project or not operation.inspection:continue
            module,function=contract['parser'].rsplit('.',1)
            parsed=getattr(importlib.import_module(module),function)(stage)
            if parsed.get('complete') and not validate_dcc_operation_arguments(host,operation.key,parsed['params'],explicit_target=True):
                matched=(operation,parsed['params']);target=parsed['params'][contract['target_parameter']]
                if target in targets:return {}
                targets.append(target);break
        if matched is None:return {}
        resolved.append(matched)
    evidence={}
    if targets:
        selection=facts.get('application_selection') or {}
        selected_host=selection.get('application') or selection.get('host')
        if selected_host and selected_host!=host:return {}
        context=read_development_context(host,targets=targets,session_port=selection.get('port'),allow_missing=True)
        evidence={'kind':'dcc_development_context','source':'live_dcc_development_context','value':context}
        if not context.get('ok') or not context.get('safe_to_bind') or not set(targets)<=set(context.get('missing_targets',[])):
            return {}  # Existing targets or incomplete context need the normal planner.
    calls=[{'action_type':'execute_dcc' if op.mutates_project else 'query_dcc',
        'arguments':{'host':host,'operation':op.key,'params':params},'reason':op.label} for op,params in resolved]
    mutation = any(op.mutates_project for op, _ in resolved)
    return {'plan':{'interpreted_request':prompt,'primary_route':'action_graph','host':host,
        'intent_category':'dcc_execution' if mutation else 'dcc_query','goal_type':'execute','deliverable':'action_result','scope':'host',
        'mutation_requested':mutation,'execution_requested':True,'confidence':1.0,
        'steps':[{'step_id':'step_'+str(i+1),'action':'execute' if op.mutates_project else 'query',
            'objective':op.label,'depends_on':['step_'+str(i)] if i else [],
            'success_condition':'Registered independent readback verifies the requested outcome'} for i,(op,params) in enumerate(resolved)],
        'function_calls':calls,'context_requests':[],'literal_coverage':{
            'fully_consumed_stages':len(resolved),
            # Keep the requested invocations separate from inserted preflight and readback calls.
            'stage_calls': [{"request": stage, "action_type": call["action_type"],
                             "arguments": json.loads(json.dumps(call["arguments"]))}
                            for stage, call in zip(stages, calls, strict=True)]}},'context':evidence}


def path_spacing_request(prompt):
    words=dict(zip('two three four five six seven eight nine ten'.split(),range(2,11)))
    m=re.fullmatch(r'(?:in blender,? )?fix the (\w+) selected (?:rollercoaster |train )?cars on ([\w:.-]+)\. '
        r'(?:their spacing is correct at the keys but they overtake between keys\. )?'
        r'keep them moving in order,? (\d+(?:\.\d+)?) (?:blender )?units apart along the track, preserving the original keyed positions\.',prompt.strip(),re.I)
    if not m or len(prompt)>2048:
        return {}
    try:
        count=int(words.get(m[1].lower(),m[1]))
    except ValueError:
        return {}
    return dict(complete=True,params=dict(track=m[2],count=count,spacing=float(m[3])),
                evidence=[dict(start=0,end=len(prompt))])


def _mask_visibility_arguments(prompt):
    text = re.sub(r'^in blender,?\s+', '', prompt.strip(), flags=re.I)
    match = re.fullmatch(
        r'(?:fix|repair) (?:the )?(?:inverted )?viewport driver (?:on|for) (?:the )?mask modifier "([^"\n]+)" '
        r'on (?:"([^"\n]+)"|this object|the (?:active|selected) object) '
        r'so (?:it|the mask) follows (?:its|the) existing (?:Boolean )?(?:rig )?toggle'
        r'(?: without changing the (?:driver )?source)?(?: and verify both (?:toggle )?states)?\.?',
        text,re.I)
    if not match:
        return {}
    return dict(modifier_name=match[1],inverted=False,
                **({"object_name":match[2]} if match[2] else {}))


def cache_phase_request(prompt):
    text = re.sub(r'^in blender,?\s+', '', prompt.strip(), flags=re.I)
    match = re.fullmatch(
        r'(?:loop|stagger) (?:the )?shared Alembic mesh cache from frames? (-?\d{1,8}) through (-?\d{1,8}) '
        r'with (?:a )?period (?:of )?(\d{1,6}) (?:frames? )?starting at scene frame (-?\d{1,8}) '
        r'with (?:per-object )?(?:phase )?offsets (\{[^{}]+\})'
        r'(?:,? (?:keeping|preserving) the shared Alembic file and untargeted playback unchanged)?'
        r'(?:,? and verify (?:the )?loop(?: boundary)?)?\.?', text, re.I)
    if not match:
        return {}
    start,end,period,scene_start=map(int,match.groups()[:4])
    if end-start!=period or not 2<=period<=100000:
        return {}
    try:
        phases=json.loads(match[5])
    except ValueError:
        return {}
    if (not isinstance(phases,dict) or not 1<=len(phases)<=64 or any(
            not isinstance(name,str) or not name.strip() or type(value) is not int or abs(value)>1000000
            for name,value in phases.items())):
        return {}
    return dict(complete=True,params=dict(phases=phases,cache_start=start,period=period,scene_start=scene_start),
                evidence=[dict(start=0,end=len(prompt))])


def mask_visibility_driver_request(prompt):
    params = _mask_visibility_arguments(prompt)
    if not params or "object_name" not in params:
        return {}
    return dict(complete=True, params=params, evidence=[dict(start=0,end=len(prompt))])


def selected_shape_basis_request(prompt):
    number = r'(?:0(?:\.\d+)?|1(?:\.0+)?|\.\d+)'
    sequence = rf'{number}(?:\s*(?:,\s*(?:and\s+)?|and\s+){number}){{0,4}}'
    match = re.fullmatch(
        r'(?:in Blender,? )?on (?:"([^"\r\n]{1,120})"|([\w:.-]+)),? '
        r'(?:every facial shape key shrinks the newly added tail\. )?'
        r'(?:fix only the currently selected (?:tail )?vertices in all existing shape keys so they keep the Basis(?: tail)?|'
        r'copy Basis coordinates to only the currently selected vertices in all existing shape keys)\. '
        r'Preserve (?:facial )?deformation outside (?:that|the) selection, rig weights, shape[- ]key animation, topology, '
        r'selection and current time\. Verify actual evaluated deformation at values ('+sequence+r')\.?',
        prompt.strip(), re.I)
    if not match:
        return {}
    values = [float(value) for value in re.findall(number, match[3])]
    if not values or 0 not in values or len(values) != len(set(values)):
        return {}
    return dict(complete=True, params={'object_name':match[1] or match[2], 'sample_values':values},
                evidence=[dict(start=0,end=len(prompt))])


def shape_key_driver_request(prompt):
    name = r'"([^"\r\n]{1,120})"'
    match = re.fullmatch(
        r'(?:in Blender,? )?(?:let|make|use) (?:the )?shape key '+name+r' on '+name+
        r' (?:to )?(?:drive|control) (?:the )?shape key '+name+r' on '+name+r' one-to-one\. '
        r'Keep the source slider editable and leave other animation unchanged\. '
        r'Check that the target follows the source\.?', prompt.strip(), re.I)
    if not match or match[2] == match[4]:
        return {}
    params = dict(source_key=match[1], source_object=match[2], target_key=match[3], target_object=match[4])
    return dict(complete=True, params=params, evidence=[dict(start=0, end=len(prompt))])


def strip_request(prompt):
    words=dict(zip('one two three four five six seven eight nine ten'.split(),range(1,11)))
    m=re.fullmatch(r'(?:in blender,? )?on ([\w:.-]+) use an editable geometry nodes modifier with (\w+) successive extrude mesh nodes in edges mode, '
        r'each pulling the previous top edge (\w+(?:\.\d+)?) units? along local \+Z\. keep the original edge editable\. '
        r'save each top edge for later selection using one integer edge attribute named (\w+), numbered 1 through (\d+) in creation order\. '
        r'keep the original and all connecting side edges at zero\.(?: changing the source edge in XY should still work\.)?',prompt.strip(),re.I)
    if not m or len(prompt)>2048:
        return {}
    try:
        count=int(words.get(m[2].lower(),m[2]))
        distance=float(words.get(m[3].lower(),m[3]))
    except ValueError:
        return {}
    if count!=int(m[5]) or not 1<=count<=32 or not .0001<=distance<=10000:
        return {}
    return dict(complete=True,params=dict(mesh=m[1],stages=count,distance=distance,attribute=m[4]),
                evidence=[dict(start=0,end=len(prompt))])


def ik_controller_request(prompt):
    words = dict(zip('two three four five six seven eight nine ten'.split(),range(2,11)))
    number = r'(\d{1,2}|'+'|'.join(words)+r')'
    name = r'([\w:.-]+)'
    m = re.fullmatch(r'(?:in blender,? )?(?:my |the )?(?:robotic |armature )?'+name+
        r' has '+number+r' independent two[- ]bone IK (?:legs|chains)\. make the '+name+
        r' empty control all(?: '+number+r')? together(?: so their tips stay attached at their current separate positions on the plate when I move or tilt it)?\. '
        r'keep the bases planted and preserve link lengths\.?',prompt.strip(),re.I)
    if not m:
        return {}
    def count(s):
        return int(s) if s.isdigit() else words[s.lower()]
    n=count(m[2])
    if m[1]==m[3] or not 2<=n<=32 or (m[4] and count(m[4])!=n):
        return {}
    return dict(complete=True,params=dict(armature=m[1],controller=m[3],count=n),
                evidence=[dict(start=0,end=len(prompt))])


def blender_visibility_schedule_request(prompt):
    """Fully consume an explicit Boolean schedule; never infer the channel."""
    if len(prompt)>6500:
        return {}
    number = r'-?\d{1,7}'
    key = rf'(?:back )?(?:on|off|visible|hidden) at frame {number}'
    series = rf'{key}(?:(?:, ?(?:and )?| and ){key}){{0,63}}'
    name = r'"([^"\n]{1,128})"'
    m = re.fullmatch(r'(?:in blender,? )?(?:animate|keyframe|key) (?:the )?(viewport|render) '
        rf'visibility (?:of|for) {name}[: ]+({series})\.?(?: Verify the visibility keys without changing time\.?)?',
        prompt.strip(),re.I)
    if m:
        channel,object_name,schedule=m.groups()
    else:
        m = re.fullmatch(r'(?:in blender,? )?animate ([\w.:-]{1,128}) so I can scrub the timeline and see it '
            rf'({series})\. Check that it stays hidden between the two changes and that the current timeline frame '
            r'reflects the edit without needing to scrub first\. Only change its viewport visibility, not render visibility, '
            r'its other animation, or the other object\.?',prompt.strip(),re.I)
        if not m:
            return {}
        object_name,schedule=m.groups();channel='viewport'
    items=[dict(frame=int(frame),visible=value.lower() in {'on','visible'})
           for value,frame in re.findall(rf'(on|off|visible|hidden) at frame ({number})',schedule,re.I)]
    if not items or len({row['frame'] for row in items})!=len(items) or any(abs(row['frame'])>1000000 for row in items):
        return {}
    if channel=='viewport' and 'stays hidden between' in prompt.lower() and (
            len(items)!=3 or [item['visible'] for item in items]!=[True,False,True] or
            not items[0]['frame'] < items[1]['frame'] < items[2]['frame']):
        return {}
    return dict(complete=True,params=dict(object_name=object_name,channel=channel.lower(),keys=items),
                evidence=[dict(start=0,end=len(prompt))])


def reference_swap_request(prompt):
    """Consume explicit loaded-reference swaps without inventing asset or sample names."""
    ref = r'"([A-Za-z_][\w:]*)"'
    member = r'"[A-Za-z_]\w*"'
    number = r'-?\d{1,7}(?:\.\d{1,5})?'
    m = re.fullmatch(
        r'(?:in maya,? )?(?:replace|swap) (?:the )?(?:low[- ]resolution )?reference '+ref+
        r' with (?:the )?(?:already )?loaded (?:high[- ]resolution )?reference '+ref+
        r'\. (?:preserve|keep) the existing shot animation and (?:verify|check) (?:the )?'
        rf'(?:sampled )?(?:motion|transforms) (?:of|for) ({member}(?:, {member}){{0,6}}(?:,? and {member})?)'
        rf' at frames? ({number}(?:, {number}){{1,22}},? and {number})'
        r'\. Keep (?:the )?other references, selection and current time unchanged'
        r'(?:, and do not save|\. Do not save)\.?', prompt.strip(), re.I)
    if not m or m[1] == m[2]:
        return {}
    members = re.findall(member, m[3])
    frames = [float(x) if '.' in x else int(x) for x in re.findall(number, m[4])]
    if len(set(members)) != len(members) or len(set(frames)) != len(frames):
        return {}
    return dict(complete=True, params=dict(reference_node=m[1],candidate_reference_node=m[2],
        motion_members=[x[1:-1] for x in members], frames=sorted(frames)),
        evidence=[dict(start=0,end=len(prompt))])


def camera_transfer_request(prompt):
    name = r'"([\w:|]+)"'
    m=re.fullmatch(r'(?:in maya,? )?reset the selected animated '+name+
        r' to zero translation and rotation and unit scale throughout frames (-?\d{1,6}) (?:through|to) (-?\d{1,6})\. '
        r'transfer its motion (?:into|to) the already animated '+name+
        r' so the camera sees the (?:plane|mesh|object) moving exactly as before at every frame\. keep '+name+
        r', the camera lens, original mesh geometry, '+name+
        r', selection and current time unchanged\.(?: verify both the reset (?:plane|mesh|object) and its motion relative to the camera\.)?',prompt.strip(),re.I)
    if not m or not 0<=int(m[3])-int(m[2])<500 or len({m[1],m[4],m[5],m[6]})!=4:
        return {}
    return dict(complete=True,params=dict(subject=m[1],camera=m[4],start=int(m[2]),end=int(m[3]),
                parent=m[5],guard=m[6]),evidence=[dict(start=0,end=len(prompt))])


def neutral_chain_request(prompt):
    name = r'[A-Za-z_][A-Za-z_0-9]*'
    m = re.fullmatch(r'(?:in maya,? )?(?:recreate|copy|duplicate) the selected '
        rf'({name}(?:, {name}){{0,62}},? and {name}) as (?:separate|independent) IK and FK chains\. '
        r'prefix the original names with (IK_) and (FK_)\. '
        r'match world positions and joint axes using joint orientation, with zero rotations and rotate axes and identity offset parent matrices\. '
        r'(?:skip the twist helper and )?keep the original skeleton unchanged\.?',prompt.strip(),re.I)
    if not m or m.groups()[1:]!=('IK_','FK_'):
        return {}
    joints=re.split(r',? and |, ',m[1],flags=re.I)
    if len(set(joints))!=len(joints):
        return {}
    return dict(complete=True,params=dict(joints=joints),evidence=[dict(start=0,end=len(prompt))])


def ring_weight_request(prompt):
    """Parse an explicit concentric band. The named main joint must resolve live."""
    if len(prompt)>48000:
        return {}
    match = re.fullmatch(
        r'(?:in maya,? )?weight (?:the )?([\w:|]+) (?:eyelid|lip) mesh(?: in maya)?\. '
        r'(?:my |the )?(?:central|center) loop has one joint per vertex (\{[^{}]+\})\. '
        r'use (?:the )?first inner ring (\[[0-9, ]+\])(?: to follow the correct branches by topology)?, '
        r'(\d{1,2}) rings? inward and (\d{1,2}) rings? outward\. '
        r'apply linear skin weights from full (?:lid|lip|center) joint at the center to full ([\w:|]+) joint at each boundary'
        r'(?:\. leave everything outside those rings untouched)?\.?',prompt.strip(),re.I)
    if not match:
        return {}
    try:
        raw=match[2]
        if "'" in raw and '"' in raw:
            return {}
        centers=_strict_parameters(raw.replace("'",'"'))
        inner=_strict_parameters('{"vertices":'+match[3]+'}')['vertices']
        inward,outward=int(match[4]),int(match[5])
        if (not isinstance(inner,list) or not 3<=len(inner)==len(centers)
                or len(inner)!=len(set(inner)) or not 1<=inward<=64 or not 1<=outward<=64
                or len(inner)*(1+inward+outward)>2048
                or any(type(v)!=int or str(v) in centers for v in inner)
                or any(not re.fullmatch(r'0|[1-9][0-9]*',k) or not isinstance(v,str)
                       or not re.fullmatch(r'[\w:|]+',v) for k,v in centers.items())
                or len(set(centers.values()))!=len(centers) or match[6] in centers.values()):
            return {}
    except (TypeError,ValueError,KeyError):
        return {}
    return dict(complete=True,params=dict(mesh_name=match[1],center_joints=centers,inner_ring=inner,
                steps=inward,outer_steps=outward,main_joint=match[6]),evidence=[dict(start=0,end=len(prompt))])


def pipe_radius_request(prompt):
    text = re.sub(r'^in maya,?\s+', '', prompt.strip(), flags=re.I)
    match = re.fullmatch(
        r"""(?:set|change) (?:the )?(?:construction )?pipe radius (?:of|on|for) ["']?([\w:|]+)["']? """
        r'to (\d+(?:\.\d+)?)(?: using (?:its )?history node marked with ([A-Za-z_]\w*))?'
        r'(?: regardless of (?:its|the) history node name)?(?: and verify (?:the )?(?:new )?radius)?\.?',
        text, re.I)
    if not match:
        return {}
    radius = float(match[2])
    if not math.isfinite(radius) or radius <= 0:
        return {}
    return dict(complete=True,params=dict(object_name=match[1],radius=radius,marker_attr=match[3] or ''),
                evidence=[dict(start=0,end=len(prompt))])


def selected_skin_transfer_request(prompt):
    name = r'(?:"([A-Za-z_|:][\w|:.-]{0,254})"|([A-Za-z_|:][\w|:.-]{0,254}))'
    text = prompt.strip()
    match = re.fullmatch(
        r'(?:in maya,? )?(?:copy|transfer) (?:the )?skin weights from '+name+
        r' (?:onto|to) only the (?:currently )?selected (?:arm )?vertices (?:of|on) '+name+
        r'\. Keep the (?:jacket torso|unselected target) weights and source weights unchanged, '
        r'preserve the existing rig and influence locks, and restore the selection and current frame\.?', text, re.I)
    if not match:
        return {}
    source, target = match[1] or match[2], match[3] or match[4]
    if source == target:
        return {}
    return dict(complete=True, params={'source_mesh':source, 'target_mesh':target},
                evidence=[dict(start=0,end=len(prompt))])


def index_transfer_request(prompt):
    name = r'([\w:|]+)'
    text = re.sub(r'^in maya,?\s+', '', prompt.strip(), flags=re.I)
    parts = re.split(r'\.\s+',text.rstrip('.'))
    head = re.fullmatch(r'use OpenMaya MFnSkinCluster\.getWeights on '+name+
                        r' and copy the weights by vertex to the existing '+name+r' skin with setWeights',parts[0],re.I)
    if not head:
        head = re.fullmatch(r'(?:copy|transfer) skin weights (?:by vertex(?: index)? |by index )from '+name+r' to '+name,parts[0],re.I)
    if not head or head[1]==head[2]:
        return {}
    rules = (
        r'joints have been added and removed so the influence indices have gaps and the order differs',
        r'match by joint identity, (?:give the extra target joint zero weight|zero extra target influences)(?:, preserve the bindings and source, and leave selection and frame unchanged)?',
    )
    if not any(re.fullmatch(rules[1],c,re.I) for c in parts[1:]) or any(
            not any(re.fullmatch(r,c,re.I) for r in rules) for c in parts[1:]):
        return {}
    return dict(complete=True,params=dict(source_mesh=head[1],target_mesh=head[2]),
                evidence=[dict(start=0,end=len(prompt))])


def skin_row_request(prompt):
    """Explicit joint-column order and sparse JSON vertex rows only."""
    import math
    if len(prompt)>48000:
        return {}
    match=re.fullmatch(r'(?:in maya,? )?(?:please )?(?:set|apply|assign) (?:bulk )?skin weights (?:on|to|for) "?([\w:|]+)"? (?:with|using) (?:influences|joints) (\[[^\]]+\])(?:,? (?:and )?(?:vertex )?rows|:)\s*(\{.*\})\.?',prompt.strip(),re.I|re.S)
    if not match:
        return {}
    try:
        names=_strict_parameters('{"names":'+match[2]+'}')['names']
        data=_strict_parameters(match[3])
        if (not data or not isinstance(names,list) or not names or len(names)*len(data)>1000000
                or any(not isinstance(n,str) or not re.fullmatch(r'[\w:|]+',n) for n in names)
                or len(set(names))!=len(names)):
            return {}
        rows=[]
        for key, weights in data.items():
            if (not re.fullmatch(r'0|[1-9][0-9]{0,8}',key) or not isinstance(weights,list)
                    or len(weights)!=len(names) or any(type(x) not in (int,float) or not 0<=x<=1 for x in weights)
                    or abs(math.fsum(weights)-1)>1e-7):
                return {}
            rows.append(dict(vertex=int(key),weights=weights))
    except (ValueError,TypeError,OverflowError,RecursionError,KeyError):
        return {}
    return dict(complete=True, params=dict(mesh_name=match[1],influences=names,rows=rows),
                evidence=[dict(start=0,end=len(prompt))])


def _inventory_creation(body):
    """Accept only named assets and policies already implemented by the pickup runtime."""
    from tech_connector.services.engine_editor_operation_service import named_creation_requirements, SLOT_NUMBER, slot_count
    clauses = re.split(r'[.;]\s+', body.strip().rstrip('.'))
    head = re.fullmatch(
        r"(?:['\u2019]s engine project,?\s*)?(?:please )?(?:build|create|make) (?:a |an )?"
        rf"({SLOT_NUMBER})[- ]slot (?:pickup )?inventory (?:named|called) (\w+) and "
        r"(?:a |an )?(\w+) item definition (?:named|called) (\w+)", clauses[0], re.I)
    if not head:
        return
    capacity, inventory, kind, item = head.groups()
    capacity = slot_count(capacity)
    if not capacity:
        return
    noun = re.escape(kind)
    policies = (
        rf'when {noun} is picked up,? fill (?:any )?(?:compatible )?existing {noun} stacks? before using an empty slot(?:, even if the first ({SLOT_NUMBER}) slots are empty and {noun} is in slot ({SLOT_NUMBER}))?',
        r'new items should use the first free slot',
        rf'each {noun} stack (?:must|should) hold at most [1-9][0-9]* items',
        r'keep any amount that cannot fit available rather than losing it',
        r'use the native inventory tools and leave unrelated assets alone',
    )
    matched = set()
    for clause in clauses[1:]:
        key = next((i for i, rule in enumerate(policies) if re.fullmatch(rule,clause,re.I)), None)
        if key is None or key in matched:
            return
        if key == 0:
            empty, occupied = re.fullmatch(policies[key], clause, re.I).groups()
            if empty and not 0 < slot_count(empty) < slot_count(occupied) <= capacity:
                return
        matched.add(key)
    rows = named_creation_requirements(body)
    if len(rows) != 2 or [r['operation'] for r in rows] != ['editor.create_inventory_definition','editor.create_item_definition']:
        return
    a,b = (r['params'] for r in rows)
    if (a.get('name') != inventory or b.get('name') != item or a.get('capacity') != capacity
            or (2 in matched and not b.get('max_stack'))):
        return
    return rows


def _inspection_operation(operation):
    if operation.mutates_project or getattr(operation, "execution_mode", "") == "user_delegated":
        return False
    return bool(re.search(r"(?:^|\.)(?:inspect\w*|list\w*|get_\w+|scan\w*|query\w*|properties|ls|info|"
                          r"\w*snapshot|project_context|development_context|path|name|assess_features|read_\w+)$",
                          operation.key))


def _inspection_phrases(operation, host):
    """Use the registry's own verbs and nouns; never dispatch a fuzzy match."""
    label = operation.label.casefold()
    prefixes = {host.replace("_", " "), host, "3ds max" if host == "3dsmax" else "",
                "engine" if host == "tech_connector" else ""}
    for prefix in sorted(prefixes, key=len, reverse=True):
        if prefix and label.startswith(prefix+" "):
            label = label[len(prefix):].strip()
            break
    yield label
    if label.startswith(("inspect ", "list ", "scan ")):
        yield "show " + label.partition(" ")[2]
        if label.startswith("list ") and operation.invocation_contract.get("returns_total"):
            yield "count " + label.partition(" ")[2]
    else:
        yield "inspect " + label
        yield "show " + label
    if label.endswith(" scan"):
        yield "scan " + label[:-5]


def _named_inputs(operation, tail):
    """Consume every named field and literal, rejecting unknowns and trailing prose."""
    if not tail:
        return {}
    if not re.match(r"^(?:with|using)\s+", tail, re.I):
        raise ValueError("Expected named fields")
    text = tail.split(None, 1)[1]
    properties = (getattr(operation, "input_schema", None) or {}).get("properties", {})
    fields = {name.replace("_"," "):name for name in (*operation.required, *operation.optional, *properties)}
    values = {}
    while text:
        key = next((name for name in sorted(fields, key=len, reverse=True)
                    if text[:len(name)].casefold().replace("_"," ") == name
                    and text[len(name):len(name)+1] in {" ", ":", "="}), None)
        if not key or fields[key] in values:
            raise ValueError("Unknown or repeated field")
        text = re.sub(r"^\s*[:=]?\s*", "", text[len(key):])
        value, end = json.JSONDecoder(
            object_pairs_hook=lambda items: _unique_json_fields(items, "Duplicate nested field")
        ).raw_decode(text)
        values[fields[key]] = value
        text = text[end:]
        if not text:
            break
        sep = re.match(r"(?:,\s*(?:and\s+)?|\s+and\s+)", text, re.I)
        if not sep or sep.end() == len(text):
            raise ValueError("Unconsumed text")
        text = text[sep.end():]
    return _strict_parameters(json.dumps(values, allow_nan=False))


def _named_creation(body, host):
    """Only bind creators with allocated result IDs and checks for each supplied setting."""
    from tech_connector.game_engine.integration.dcc_operation_service import (
        dcc_operation_registry, validate_dcc_operation_arguments)
    match = re.fullmatch(r'(?:please\s+)?create\s+(?:an?\s+)?(.+?)\s+(?:named|called)\s+'
                         r'([a-z][a-z0-9_]{0,63})(?:\s+((?:with|using)\s+.+?))?\.?', body.strip(), re.I)
    if not match:
        return {}
    matches = []
    for op in dcc_operation_registry(host).values():
        inspection = getattr(op, "inspection", {}) or {}
        if (not op.mutates_project or not inspection.get("result_params") or not inspection.get("checks")
                or set(op.required) != {"name"} or not op.key.split(".")[-1].startswith("create_")):
            continue
        if match[1].casefold() != op.key.split(".")[-1][7:].replace("_", " "):
            continue
        try:
            fields = _named_inputs(op, match[3] or "")
        except (ValueError, OverflowError, RecursionError):
            continue
        checked = {value if isinstance(value, str) else value.get("parameter")
                   for value in inspection["checks"].values() if isinstance(value, (str, dict))}
        params = {"name":match[2], **fields}
        if fields.keys() - checked or "name" in fields or validate_dcc_operation_arguments(
                host, op.key, params, explicit_target=True, allow_result_references=False):
            continue
        matches.append({"host":host, "operation":op, "allocated_target":True,
                        "parsed":{"complete":True, "params":params, "evidence":[body]}})
    return matches[0] if len(matches) == 1 else {}


def _inspection_inputs(operation, body, name):
    """Normalize bounded list requests and inclusion flags only if declared."""
    from tech_connector.services.engine_editor_operation_service import SLOT_NUMBER, slot_count
    verb, _, noun = name.partition(" ")
    head = re.fullmatch(re.escape(verb) + r"\s+(?:me\s+)?(?:the\s+)?"
                        rf"(?:(?:first|up to)\s+({SLOT_NUMBER})\s+)?(?:(selected)\s+)?"
                        + re.escape(noun) + r"(?:\s+(.+))?", body, re.I)
    if not head:
        return None
    fields = set(operation.optional) | set(operation.required)
    prefix = {}
    if head[1]:
        if "limit" not in fields or verb == "count" or not slot_count(head[1]):
            return None
        prefix["limit"] = slot_count(head[1])
    if head[2]:
        options = fields & {"selected_only", "selected", "selection"}
        if len(options) != 1:
            return None
        prefix[options.pop()] = True
    tail = head[3] or ""
    flag = re.fullmatch(r"(including|excluding|without)\s+([\w ]+)", tail, re.I)
    if flag:
        option = "include_" + flag[2].casefold().replace(" ", "_")
        if option not in fields or type(operation.optional.get(option)) is not bool:
            return None
        values = {option: flag[1].casefold() == "including"}
    else:
        values = _named_inputs(operation, tail)
    if values.keys() & prefix.keys():
        return None
    return {**prefix, **values}


def _recognize_inspection(body, host):
    from tech_connector.game_engine.integration.dcc_operation_service import (
        dcc_operation_registry, validate_dcc_operation_arguments)
    body = re.sub(r"^(?:(?:can|could|would) you\s+)?(?:please\s+)?", "", body.strip(), flags=re.I)
    body = re.sub(r"[.?]$", "", body).strip()
    matches = []
    for operation in dcc_operation_registry(host).values():
        if not _inspection_operation(operation):
            continue
        for name in _inspection_phrases(operation, host):
            if not name or not body.casefold().startswith(name.partition(" ")[0] + " "):
                continue
            try:
                params = _inspection_inputs(operation, body, name)
                if params is None:
                    continue
            except (ValueError, OverflowError, RecursionError):
                continue
            if set(operation.required) <= params.keys() and not validate_dcc_operation_arguments(
                    host, operation.key, params, explicit_target=True, allow_result_references=False):
                matches.append({"host":host, "operation":operation,
                                "parsed":{"complete":True,"params":params,"evidence":[body]}})
                break
    if matches:
        return matches[0] if len(matches) == 1 else {}
    # Native type names come from the same contracts as the host dispatcher.
    # Only exact type nouns are unambiguous. E.g. a shading group isn't a shader.
    match = re.fullmatch(r"(count|list|show) (?:the )?([\w -]+)", body, re.I)
    if match:
        for op in dcc_operation_registry(host).values():
            contract = getattr(op, "invocation_contract", {}) or {}
            field = contract.get("list_filter")
            if not field or not _inspection_operation(op) or not contract.get("returns_total"):
                continue
            for value, aliases in contract["value_aliases"][field].items():
                noun = match[2].casefold()
                if (noun not in aliases or noun.replace(" ", "") not in
                        {value.casefold(), value.casefold()+"s", value.casefold()+"es"}):
                    continue
                params = {field:value}
                if not validate_dcc_operation_arguments(host, op.key, params, explicit_target=True):
                    matches.append({"host":host, "operation":op,
                                    "parsed":{"complete":True, "params":params, "evidence":[body]}})
    return matches[0] if len(matches) == 1 else {}


def inspection_anchors(prompt, host):
    """Extract explicit parameter bindings for independent reads, never a whole-plan verdict."""
    if not host or len(prompt) > 12000 or re.search(r'["`]|(?<!\w)[\x27‘]|\b(?:or|unless|except|instead|if|either)\b', prompt, re.I):
        return {}
    body = re.sub(r"^\s*in\s+[\w ]{1,32},\s*", "", prompt, flags=re.I)
    parts = re.split(r"(?:[.?!;,]\s+|\s+(?:and|then)\s+)(?:then\s+)?", body, flags=re.I)
    if len(parts) > 24:
        return {}
    bindings = {}
    for part in parts:
        if not re.match(r"^(?:list|count|show)\b", part, re.I):
            continue
        hit = _recognize_inspection(part, host)
        if hit:
            bindings.setdefault(hit["operation"].key, []).append(hit["parsed"]["params"])
    return {key:rows[0] for key, rows in bindings.items() if len(rows)==1 and rows[0]}


def recognize_registered_literal_request(prompt, host="", *, _allow_sequence=True):
    """Recognize meaning before semantic models, without reading a host."""
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry, validate_dcc_operation_arguments
    from tech_connector.services.prompt.request_language_contract_service import _HOSTS
    prefixes = [(key, re.match(r"\s*in\s+(?:" + pattern + r")\s*[,;:]?\s*", prompt, re.I))
        for key, pattern in _HOSTS.items()]
    explicit = next(((key, match) for key, match in prefixes if match), None)
    host = explicit[0] if explicit else str(host or "").lower()
    body = prompt[explicit[1].end():] if explicit else prompt
    if host == "unreal" and (params := _unreal_actor_binding_repair(prompt)):
        op=dcc_operation_registry(host).get("sequencer.repair_actor_binding")
        if op and op.mutates_project and not validate_dcc_operation_arguments(
                host,op.preview["operation"],params,explicit_target=True):
            return dict(host=host,operation=op,target=params["sequence_path"],parsed=dict(
                complete=True,params=params,evidence=["Exact classic Unreal binding and level actor names; verify without saving"]))
        return {}
    if host == "unreal" and (params := _unreal_procedural_mesh_save(prompt)):
        op = dcc_operation_registry(host).get("level.save_procedural_mesh")
        if op and op.mutates_project and not validate_dcc_operation_arguments(
                host, op.preview["operation"], params, explicit_target=True):
            return dict(host=host,operation=op,target=params["level_path"],parsed=dict(
                complete=True,params=params,evidence=["Explicit whole-map save and exact native actor and component"]))
        return {}
    if host == 'unreal' and (params := _unreal_handoff_request(prompt)):
        op = dcc_operation_registry(host).get('sequencer.apply_character_handoff')
        if op and op.mutates_project and not validate_dcc_operation_arguments(
                host, op.preview['operation'], params, explicit_target=True):
            return dict(host=host,operation=op,target=params['sequence_path'],
                        parsed=dict(complete=True,params=params,evidence=['Exact existing Unreal handoff sections']))
    if host == "maya" and len(body) <= 50000:
        uv = re.fullmatch(
            r'(?:find|list|inspect) (?:the )?(?:OpenMaya )?(?:UV|texture) border edges (?:on|of) '
            r'"([\w:|]+)"(?: in UV set "([\w:]+)")?(?: for edge IDs (\[[\d, \t]*\]))?'
            r'(?:,? separating (?:the )?UV seams (?:from|and) (?:the )?open mesh edges)?\.?',
            body.strip(), re.I)
        if uv:
            op = dcc_operation_registry(host).get("geometry.inspect_uv_border_edges")
            params = {"mesh_name": uv[1]}
            if uv[2]:
                params["uv_set"] = uv[2]
            if uv[3]:
                try:
                    params["edge_ids"] = json.loads(uv[3])
                except ValueError:
                    return {}
            if op and not validate_dcc_operation_arguments(host, op.key, params, explicit_target=True):
                return dict(host=host, operation=op, target=uv[1],
                            parsed=dict(complete=True, params=params, evidence=["explicit mesh and UV border inspection"]))
            return {}
    if host=='tech_connector' and _allow_sequence and (rows:=_inventory_creation(body)):
        from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
        entries=[]
        for row in rows:
            op=registered_dcc_operation(host,row['operation'])
            if not op or not op.inspection or validate_dcc_operation_arguments(host,op.key,row['params'],explicit_target=True):
                return {}
            entries.append(dict(host=host,operation=op,target=row['params']['name'],
                                parsed=dict(complete=True,params=row['params'],evidence=['named inventory assets'])))
        return {**entries[0],'sequence':entries,'inventory_pair':True}
    if host == "blender" and (params := _digit_pool_request(body)):
        op = dcc_operation_registry(host).get("modeling.create_digit_instance_pool")
        if op and not validate_dcc_operation_arguments(host,op.key,params,explicit_target=True):
            return dict(host=host,operation=op,target=params["name"],parsed=dict(
                complete=True,params=params,evidence=["Editable glyph input, dynamic instance count and exact seeded grid"]))
        return {}
    if host=='tech_connector' and len(body)<20000:
        reach = re.fullmatch(
            r'preview continuous movement reach for (?:this |the )?arena (\{.*\})'
            r'(?:\. Charge route distance around obstacles, check exact point paths, and return a conservative polygonal overlay that preserves holes)?\.?',
            body,re.I|re.S)
        if reach:
            try:
                params={"spec":_strict_parameters(reach[1])}
            except (ValueError,RecursionError):
                return {}
            op=dcc_operation_registry(host).get("editor.preview_continuous_reach")
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target="authored polygon arena and point probes",
                            parsed=dict(complete=True,params=params,evidence=["Exact obstacle arena, path budget, overlay spacing and probe targets"]))
            return {}
        streamed = re.fullmatch(
            r'preview seeded river streaming for (?:this |the )?terrain (\{.*\})'
            r'(?:\. Route through unloaded chunks to the global ocean, preserve river width and seam continuity, '
            r'and generate only the requested fine-resolution patches)?\.?',body,re.I|re.S)
        if streamed:
            try:
                params={"spec":json.loads(streamed[1])}
            except (ValueError,RecursionError):
                return {}
            op=dcc_operation_registry(host).get("editor.preview_streamed_rivers")
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target="authored seed, world and fine sample windows",
                            parsed=dict(complete=True,params=params,evidence=["Bounded coarse world plus exact sampling windows"]))
            return {}
        pacing = re.fullmatch(
            r'preview seeded RPG encounter pacing for (?:this |the )?progression (\{.*\})'
            r'(?:\. Keep the exact level XP and equipment unlocks, vary the peaks and valleys, and report per-turn '
            r'reinforcement budgets and party actions)?\.?',body,re.I|re.S)
        if pacing:
            try:
                params={"spec":json.loads(pacing[1])}
            except (ValueError,RecursionError):
                return {}
            op=dcc_operation_registry(host).get("editor.preview_rpg_pacing")
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target="authored RPG progression parameters",
                            parsed=dict(complete=True,params=params,evidence=["Exact progression, tier thresholds, seed and encounter parameters"]))
            return {}
        persistence = re.fullmatch(
            r'preview offscreen chunk persistence for (?:this |the )?scenario (\{.*\})'
            r'\. Keep a 3x3 player window of 32x32 chunks; route the animal around obstacles even offscreen; '
            r'show tracks and flood changes on return; expire old tracks and verify checkpoint resume\.?', body, re.I|re.S)
        if persistence:
            try:
                params = {"spec": json.loads(persistence[1])}
            except (ValueError, RecursionError):
                return {}
            op = dcc_operation_registry(host).get("editor.preview_chunk_persistence")
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host, op.key, params, explicit_target=True):
                return dict(host=host, operation=op, target="supplied tile world and persistence checkpoint",
                            parsed=dict(complete=True, params=params,
                                        evidence=["Explicit spatial window, sparse navigation and state replay"]))
            return {}
        cooperative = re.fullmatch(
            r'preview real[- ]time cooperative grid navigation for (?:this |the )?scenario (\{.*\})'
            r'(?:\. Use one clock for different speeds and diagonal moves; replan player and follower speed changes '
            r'without snapping; keep wandering units independently directed and avoid collisions)?\.?',body,re.I|re.S)
        if cooperative:
            try:
                params={"spec":json.loads(cooperative[1])}
            except (ValueError,RecursionError):
                return {}
            op=dcc_operation_registry(host).get("editor.preview_cooperative_navigation")
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target="authored shared-time grid and movement events",
                            parsed=dict(complete=True,params=params,evidence=["One shared clock, time-ordered input and follower snapshots, and fixed walkability"]))
            return {}
        projected_grid = re.fullmatch(r'preview projected grid routing for (?:this |the )?tilemap (\{.*\})\.?',
                                      body, re.I|re.S)
        if projected_grid:
            try:
                params = {'spec': json.loads(projected_grid[1])}
            except (ValueError,RecursionError):
                return {}
            op = dcc_operation_registry(host).get('editor.preview_projected_grid_route')
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='tilemap, authored projection and world endpoints',
                            parsed=dict(complete=True,params=params,evidence=[
                                'Exact projection inversion, logical route, world-space waypoints and clamped travel']))
            return {}
        waypoint_progress = re.fullmatch(r'preview tower-defense waypoint progress for (?:this |the )?route '
                                         r'(\{.*\})\.?', body, re.I|re.S)
        if waypoint_progress:
            try:
                params = {'spec': json.loads(waypoint_progress[1])}
            except (ValueError,RecursionError):
                return {}
            op = dcc_operation_registry(host).get('editor.preview_waypoint_progress')
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='authored waypoint route, agent distances and tower range',
                            parsed=dict(complete=True,params=params,evidence=[
                                'One shared distance index, clamped interpolation and in-range progress order']))
            return {}
        dungeon_corridors = re.fullmatch(r'preview dungeon corridor pruning for (?:this |the )?room graph '
                                        r'(\{.*\})\.?', body, re.I|re.S)
        if dungeon_corridors:
            try:
                params = {'spec': json.loads(dungeon_corridors[1])}
            except (ValueError,RecursionError):
                return {}
            op = dcc_operation_registry(host).get('editor.preview_dungeon_corridors')
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='authored rooms, undirected corridors and entrance',
                            parsed=dict(complete=True,params=params,evidence=[
                                'Keep a minimal connected subset of the authored corridors and report farthest rooms']))
            return {}
        dynamic_solids = re.fullmatch(r'preview grid navigation around off-grid breakable obstacles for '
                                     r'(?:this |the )?scenario (\{.*\})\.?', body, re.I|re.S)
        if dynamic_solids:
            try:
                params = {'spec': json.loads(dynamic_solids[1])}
            except (ValueError,RecursionError):
                return {}
            op = dcc_operation_registry(host).get('editor.preview_dynamic_grid_obstacles')
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='authored grid, off-grid solids and destruction order',
                            parsed=dict(complete=True,params=params,evidence=[
                                'Route around all intact solids; recompute using remaining overlaps after each destruction']))
            return {}
        portal_rehearsal = re.fullmatch(
            r'preview (?:dynamic )?portal navigation for (?:this |the )?room graph (\{.*\})'
            r'(?:\. Use the shortest portal routes for NPCs and escorts; only change unobserved interior rooms; '
            r'allow individual isolation but keep a squad exit; invalidate routes only after accepted changes)?\.?', body, re.I|re.S)
        if portal_rehearsal:
            try:
                params = {'spec': json.loads(portal_rehearsal[1])}
            except (ValueError, RecursionError):
                return {}
            op = dcc_operation_registry(host).get('editor.preview_portal_navigation')
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host, op.key, params, explicit_target=True):
                return dict(host=host, operation=op, target='authored room graph and portal proposals',
                    parsed=dict(complete=True, params=params, evidence=[
                        'Read-only rehearsal of stable exterior, protected exits, watched-room guards and route updates']))
            return {}
        meeting = re.fullmatch(
            r'(?:find|preview) (?:the )?(?:best )?base cells? (?:that minimize|minimizing) the total distance '
            r'to all goals in ([.#G]+(?:/[.#G]+)*)(?: using separate cardinal shortest paths)?\.?',body,re.I)
        pursuit = re.fullmatch(
            r'preview nearest[- ]enemy pursuit for (?:these |the )?turn snapshots (\[.*\])'
            r'(?:\. Use the shortest walkable paths for both teams and reevaluate after doors or units move)?\.?',body,re.I)
        if meeting or pursuit:
            if meeting:
                rows=meeting[1].upper().split('/')
                params={'grid':[row.replace('G','.') for row in rows],
                        'goals':[[x,y] for y,row in enumerate(rows) for x,char in enumerate(row) if char=='G']}
                name='preview_grid_meeting_point'
            else:
                try:params={'turns':json.loads(pursuit[1])}
                except (ValueError,RecursionError):return {}
                name='preview_grid_pursuit'
            op=dcc_operation_registry(host).get('editor.'+name)
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(
                    host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='authored grid and goal cells',
                            parsed=dict(complete=True,params=params,evidence=['Explicit bounded grid and traversal objective']))
            return {}
        water=re.fullmatch(r'(?:preview|calculate) side[- ]view water for (?:terrain )?heights '
            r'(\[[\d, .\-]+\]) and rainfall (\[[\d, .\-]+\])(?: with open map ends)?\.?',body.strip(),re.I)
        if water:
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            try:
                params=dict(heights=json.loads(water[1]),rainfall=json.loads(water[2]))
            except ValueError:
                return {}
            op=registered_dcc_operation(host,'editor.preview_sideview_water')
            if (op and op.context_read_safe and not op.mutates_project and len(params['heights'])==len(params['rainfall'])
                    and not validate_dcc_operation_arguments(host,op.key,params,explicit_target=True)):
                return dict(host=host,operation=op,target='terrain profile',parsed=dict(complete=True,params=params,
                    evidence=['explicit terrain heights, rainfall volumes and open map ends']))
            return {}
        dungeon=re.fullmatch(r'(?:preview|generate a read-only preview of) (?:a |the )?dungeon layout from (?:the )?predefined rooms (?:using|with) seed (-?\d{1,15}) (?:and|with) (?:this |the )?room catalog (\{.*\})\.?',body,re.I|re.S)
        if dungeon:
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            try:
                spec=json.loads(dungeon[2])
            except ValueError:
                return {}
            if not isinstance(spec,dict) or set(spec)!={'size','catalog','reserved'}:
                return {}
            op=registered_dcc_operation(host,'editor.preview_room_layout')
            params=dict(spec=spec,seed=int(dungeon[1]))
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='room catalog',parsed=dict(complete=True,params=params,
                    evidence=['explicit room footprints, door sockets, start and exit requirements, and seed']))
            return {}
        cell=r'\((\d{1,3}),\s?(\d{1,3})\)'
        route=re.fullmatch(r'(?:find|preview|plan) (?:the |a )?(?:shortest )?(?:ship|directional) (?:route|path) from '+cell+
            r' (?:facing|heading) (north|east|south|west) to '+cell+r' on ([.#]+(?:/[.#]+)*)(?: with action tiles? (.+?))?\.?',body,re.I)
        if route:
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            op=registered_dcc_operation(host,'editor.preview_grid_path')
            x,y,d,u,v,rows,actions=route.groups()
            tiles=[]
            for clause in re.split(r'\s*(?:;| and )\s*',actions,flags=re.I) if actions else []:
                match=re.fullmatch(cell+r'\s*(?:->|to|moves to)\s*'+cell,clause,re.I)
                if not match:return {}
                tiles.append(list(map(int,match.groups())))
            params=dict(grid=rows.split('/'),footprint=[1,1],start=[int(x),int(y)],goal=[int(u),int(v)],heading=d.lower(),action_tiles=tiles)
            if op and op.context_read_safe and not op.mutates_project and not validate_dcc_operation_arguments(host,op.key,params,explicit_target=True):
                return dict(host=host,operation=op,target='grid',parsed=dict(complete=True,params=params,evidence=['directional grid route']))
            return {}
        path=re.fullmatch(r'(?:find|preview) (?:a |the )?(?:shortest )?grid path for (?:a |an )?(\d{1,3})x(\d{1,3}) (?:agent|character) from \((\d{1,3}), ?(\d{1,3})\) to \((\d{1,3}), ?(\d{1,3})\) using (?:the )?minimum corner as pivot on ([.#]+(?:/[.#]+)*)\.?',body,re.I)
        if path:
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
            op=registered_dcc_operation(host,'editor.preview_grid_path')
            w,h,x,z,u,v=map(int,path.groups()[:6])
            grid=path[7].split('/')
            params=dict(grid=grid,footprint=[w,h],start=[x,z],goal=[u,v])
            if (op and op.context_read_safe and not op.mutates_project and len(set(map(len,grid)))==1
                    and max(x,u)<len(grid[0]) and max(z,v)<len(grid)
                    and not validate_dcc_operation_arguments(host,op.key,params,explicit_target=True)):
                return dict(host=host,operation=op,target='grid',parsed=dict(complete=True,params=params,evidence=['explicit grid and footprint']))
    if host=='tech_connector' and (params:=_pose_reader_preview(body)):
        from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
        operation=registered_dcc_operation(host,'editor.preview_pose_reader')
        if operation and operation.context_read_safe and not operation.mutates_project:
            return dict(host=host,operation=operation,target=params['driver'],
                        parsed=dict(complete=True,params=params,evidence=['explicit pose reader and editable graph']))
    if host=='maya' and (params:=_maya_target_mask_query(body)):
        operation=dcc_operation_registry(host).get('rigging.inspect_blendshape_target_weights')
        if operation and operation.context_read_safe and not operation.mutates_project:
            return dict(host=host,operation=operation,target=params['blendshape'],
                        parsed=dict(complete=True,params=params,evidence=['explicit logical geometry and target indices']))
    if host=='blender' and _allow_sequence and (edit:=_active_animation_edit(prompt)):
        operation=dcc_operation_registry(host).get(edit[0])
        if operation:
            return dict(host=host,operation=operation,target='active object',
                        parsed=dict(complete=True,params=edit[1],evidence=['selected animation edit']))
    if host=='blender' and _allow_sequence and (params:=_hair_profile(prompt) or _metric_panels(prompt)):
        hair = 'hair' in params
        operation=dcc_operation_registry(host).get('geometry.apply_hair_profile' if hair else 'material.apply_metric_panels')
        if operation:
            return dict(host=host,operation=operation,target=params['hair'] if hair else params['names'][0],
                        parsed=dict(complete=True,params=params,evidence=['explicit hair profile' if hair else 'explicit physical repeat']))
    if host=='maya' and (rows:=_complete_live_sculpt(prompt)):
        operation=dcc_operation_registry(host).get('rigging.apply_live_deltas')
        if operation and _allow_sequence:
            entries=[dict(host=host,operation=operation,target=row['destination'],
                          parsed=dict(complete=True,params=row,evidence=['explicit sculpt ratio'])) for row in rows]
            return entries[0] if len(entries)==1 else {**entries[0],'sequence':entries}
    if creation := _named_creation(body, host):
        return creation
    if inspection := _recognize_inspection(body, host):
        return inspection
    # The same schema protocol works for every registered read operation.
    # No fuzzy name matching and no discarded prose: extra requirements fall
    # back to the model. Mutations still need an explicit complete contract.
    body = re.sub(r"^\s*(?:please\s+)?(?:run|execute|query|inspect|show)\s+", "", body, flags=re.I)
    for operation in dcc_operation_registry(host).values():
        if not operation.mutates_project:
            for name in (operation.key, operation.function, operation.label):
                if not name or body[:len(name)].casefold() != name.casefold():
                    continue
                tail = body[len(name):]
                if tail and not (tail[0].isspace() or tail[0] in ".{"):
                    continue
                tail = tail.strip()
                tail = re.sub(r"^with\s+(?:parameters\s+)?|^parameters\s*[:=]?\s*", "", tail, flags=re.I)
                try:
                    params = _strict_parameters(tail) if tail not in {"", "."} else {}
                except (ValueError, TypeError, RecursionError):
                    continue
                if set(operation.required) - params.keys():
                    continue
                if (not getattr(operation, "input_schema", {})
                        and params.keys() - set(operation.required) - operation.optional.keys()):
                    continue
                if not validate_dcc_operation_arguments(host, operation.key, params, explicit_target=True):
                    return {"host": host, "operation": operation,
                        "parsed": {"complete": True, "params": params, "evidence": [{"start": 0, "end": len(prompt)}]}}
        contract = getattr(operation, "literal_planning", {})
        if not contract or not operation.inspection:
            continue
        module, name = contract["parser"].rsplit(".", 1)
        parsed = getattr(importlib.import_module(module), name)(prompt)
        if parsed.get("complete") and not validate_dcc_operation_arguments(host, operation.preview["operation"] if contract.get("existing_target") else operation.key, parsed["params"], explicit_target=True):
            return {"host": host, "operation": operation, "parsed": parsed}
    if _allow_sequence:
        from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_stages
        stages=dcc_request_stages(prompt,host=host)
        if 2<=len(stages)<=20:
            entries=[];targets=[]
            for stage in stages:
                stage=re.sub(r'^\s*\d+[.)]\s+','',stage)
                item=recognize_registered_literal_request(stage,host,_allow_sequence=False)
                if not item or item['host']!=host:return {}
                operation=item['operation']
                if not operation.mutates_project and not _inspection_operation(operation):return {}
                parameter=getattr(operation,'literal_planning',{}).get('target_parameter')
                if parameter:
                    target=item['parsed']['params'][parameter]
                    if target in targets:return {}
                    targets.append(target)
                entries.append(item)
            return {**entries[0],'sequence':entries}
    return {}


def _strict_parameters(text):
    if len(text) > 65536:
        raise ValueError("Parameter object is too large")
    def invalid_constant(value):
        raise ValueError("Non-finite JSON value")
    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError("Non-finite JSON value")
        return value
    value = json.loads(
        text,
        object_pairs_hook=lambda items: _unique_json_fields(items, "Duplicate parameter"),
        parse_constant=invalid_constant,
        parse_float=finite_float,
    )
    if not isinstance(value, dict):
        raise ValueError("Parameters must be an object")
    return value


def host_planning_hint(prompt, host_hint="", facts=None):
    """A cheap provisional scope; the main planner still interprets all prose.

    This does not prove capability, coverage, scene identity or execution. It
    only avoids asking another model to repeat the main planner's job.
    """
    from tech_connector.services.prompt.request_language_contract_service import _deterministic_contract, instruction_hosts
    from tech_connector.services.prompt.prompt_route_rules import _is_explicit_source_code_mutation, _has_no_execute_guard
    facts = facts or {}
    if (facts.get("settings") or {}).get("dcc_plan_first_enabled") is False:
        return {}
    from tech_connector.services.prompt.request_language_contract_service import request_destination
    destination = request_destination(prompt, host_hint)
    if destination.kind in {"guidance", "code_reply", "source_edit", "editor_edit"}:
        return {}
    from tech_connector.services.file_scope_requirement_service import is_context_bound_code_edit_request
    if destination.kind not in {"run", "host_document"} and is_context_bound_code_edit_request(prompt, active_path=str(facts.get("active_path") or
            (facts.get("active_editor") or {}).get("path") or "")):
        return {}
    language = _deterministic_contract(prompt, host_hint=host_hint).to_dict()
    explicit_hosts = instruction_hosts(prompt)
    # Names of applications are observation targets in a desktop process
    # inventory, not multiple editing destinations.
    if (re.match(r"^(?:on|in)\s+(?:the\s+)?desktop[\s,:]+(?:check|list|inspect|count|show)\b", prompt, re.I)
            and language["action"] in {"inspect", "validate", "locate"}
            and re.search(r"\b(?:processes|windows|running)\b", prompt, re.I)
            and not re.search(r"\b(?:launch|open|close|run|activate|switch|focus|quit|kill|start)\b", prompt, re.I)):
        language["host"] = "desktop"
        explicit_hosts = ["desktop"]
    if len(explicit_hosts) > 1 or not language["host"]:
        return {}
    lower = prompt.lower()
    # A prohibition on writing is compatible with an explicitly requested
    # observation. Keep global no-action, no-run and code-only scopes intact.
    read_scope = language["action"] in {"inspect", "validate", "locate", "compare"}
    guard_text = re.sub(r"\b(?:do not|don['’]?t|never)\s+(?:edit|modify|change|mutate)\s+"
                        r"(?:(?:the|my|our|this|current|open|active)\s+)*(?:scene|project|file|document|asset|anything)\b",
                        "", lower) if read_scope else lower
    if read_scope:
        guard_text = re.sub(r"\b(?:make\s+)?no\s+edits?\s*(?=[.!?;]|$)", "", guard_text)
    if (language["action"] not in {"generate", "modify", "execute", "inspect", "validate", "locate", "compose", "compare"}
            or _has_no_execute_guard(guard_text)
            or re.search(r"\b(?:explain|describe|show me)\s+(?:how|the steps|an example)\b", lower)
            or re.search(r"\bwithout\s+(?:running|executing|applying)\s+(?:anything|it|changes)\b", lower)
            or _is_explicit_source_code_mutation(prompt, lower)
            or language["object_kind"] == "class"
            or language["object_kind"] == "file" and destination.kind not in {"run", "host_document"} and not (
                read_scope and len(explicit_hosts) == 1 and not language.get("references")
                and re.search(r"\b(?:external|missing|broken|linked)\s+files?\s+(?:dependencies|paths?|references?)\b", lower)
                and re.search(r"\b(?:scene|network|nodes?|materials?|objects?|assets?)\b", lower))
            or language["object_kind"] == "function" and not (
                language["host"] == "unreal" and re.search(r"\b(?:blueprint|BP_\w+)\b", prompt, re.I))):
        return {}
    # Explicit no-execution/code-artifact language keeps the established
    # explain/preview/code workflow and its original scope.
    from tech_connector.services.prompt.artifact_contract_service import restricts_live_mutation
    if restricts_live_mutation(prompt):
        return {}
    if read_scope:
        language.update(read_only_requested=True, mutation_requested=False)
    return language


def literal_context_semantics(prompt, hint):
    """Use the same canonical semantic types for a fully consumed contract."""
    from tech_connector.services.prompt.prompt_intent_service import RequestUnderstanding, RequestTask
    from tech_connector.services.reasoning.semantic_execution_contract_service import SemanticExecutionContract
    from tech_connector.services.reasoning.problem_formulation_service import ProblemFormulation
    operation, parsed, host = hint["operation"], hint["parsed"], hint["host"]
    entries=hint.get('sequence') or [hint]
    targets=[entry.get('target') or entry['parsed']['params'].get(getattr(entry['operation'],'literal_planning',{}).get('target_parameter'),entry['operation'].key) for entry in entries]
    target=', '.join(str(value) for value in targets)
    mutation = any(entry['operation'].mutates_project for entry in entries)
    tasks = [RequestTask(task_id="build" if len(entries)==1 else 'step_'+str(i+1), action="execute", objective=entry['operation'].label, target=targets[i],
        capability="dcc_execution", read_only=not entry['operation'].mutates_project, requires_confirmation=entry['operation'].mutates_project, goal_type="execute",
        success_condition="Registered independent host readback matches every requested parameter") for i,entry in enumerate(entries)]
    contract = SemanticExecutionContract(original_prompt=prompt, normalized_request=prompt, goal=prompt,
        goal_type="execute", deliverable_type="action_result", subject_type="dcc_operation", subject_text=operation.key,
        container_type="scene_object", container_query=target, action="execute", behavior=operation.key,
        host_domain=host, context_source="live_dcc", read_only=not mutation, mutation_requested=mutation, execution_requested=True,
        expected_outputs=["execution_result", "validation_result"], evidence_required=["Independent native property readbacks"],
        success_definition=("Create the named content and independently verify its requested properties"
                            if mutation else "Return the requested observations from the bound host without editing"),
        confidence=1.0, source="verified_literal_operation").to_dict()
    understanding = RequestUnderstanding(normalized_goal=prompt, primary_intent="dcc_execution", primary_route="action_graph",
        primary_action="execute", requested_artifact="action_result", behavior_description=operation.key, host=host,
        mutation_requested=mutation, read_only_requested=not mutation, live_host_execution_requested=True,
        requires_execution=True, requires_validation=True,
        goal_type="execute", tasks=tasks, semantic_execution_contract=contract, confidence=1.0, source="verified_literal_operation")
    formulation = ProblemFormulation(original_prompt=prompt, normalized_prompt=prompt, literal_request=prompt,
        interpreted_problem=prompt, desired_outcome=contract["success_definition"], deliverables=["action_result"],
        subject=target, action_mode="execute", scope="host", knowns=["All requested parameters are literal and schema-valid"],
        prerequisites=["Bind the intended host and verify target availability before review"],
        evidence_required=contract["evidence_required"], success_conditions=[contract["success_definition"]],
        adequate=True, can_plan=True, confidence=1.0, source="verified_literal_operation")
    return understanding, formulation
