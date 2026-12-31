"""Build the offline operation output index from local source. Never import a vendor SDK.

Run python -m tech_connector.benchmarks.build_result_contracts [--check].
Only intersect successful return branches. Open outputs require a runtime observation.
"""
from __future__ import annotations

import ast
from collections import Counter
from functools import lru_cache
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
HOSTS = 'tech_connector unreal blender maya houdini motionbuilder substance_painter unity 3dsmax photoshop gimp godot desktop'.split()
EDITOR = 'tech_connector.game_engine.assets.editor_python_api'
DESTINATION = ROOT / 'tech_connector/services/_result_index.py'


def imports(module, nodes):
    table = {}
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            base = module.split('.')[:-node.level] if node.level else []
            if node.module:
                base.append(node.module)
            for alias in node.names:
                table[alias.asname or alias.name] = '.'.join([*base, alias.name])
    return table


@lru_cache(None)
def parse(module):
    path = ROOT.joinpath(*module.split('.')).with_suffix('.py')
    if not path.is_file() or not path.resolve().is_relative_to(ROOT):
        return {}, {}
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    symbols = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            symbols[node.name] = node
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        symbols[node.name + '.' + item.name] = item
    return symbols, imports(module, tree.body)


def find(symbol):
    parts = symbol.split('.')
    for index in (len(parts)-1, len(parts)-2):
        if index < 1:
            continue
        module, key = '.'.join(parts[:index]), '.'.join(parts[index:])
        node = parse(module)[0].get(key)
        if node:
            return module, node
    return '', None


def scoped(node):
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.ClassDef, ast.Lambda, ast.AsyncFunctionDef)):
            yield child
            yield from scoped(child)


def annotation(node):
    if node is None:
        return ''
    return ast.unparse(node).strip("'\"").split('[')[0]


def local_symbol(module, name):
    return parse(module)[1].get(name, module + '.' + name)


@lru_cache(None)
def attributes(owner):
    module, init = find(owner + '.__init__')
    if not init:
        return {}
    result = {}
    for stmt in init.body:
        if not isinstance(stmt, ast.Assign):
            continue
        value = stmt.value
        if isinstance(value, ast.BoolOp):
            value = value.values[-1]
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            result[ast.unparse(stmt.targets[0])] = local_symbol(module, value.func.id)
    return result


def annotation_shape(symbol):
    module, node = find(symbol)
    name = annotation(getattr(node, 'returns', None))
    if name in ('tuple','list','List','Tuple','Sequence','set','Set'):
        return 'array', ()
    if name in ('int','str','bool','float','None','Path'):
        return 'scalar', ()
    if name in ('dict','Dict','Mapping'):
        return 'mapping', ()
    if name:
        return record_shape(local_symbol(module, name))
    return 'dynamic', ()


def record_shape(symbol):
    _, cls = find(symbol)
    if isinstance(cls, ast.ClassDef) and any(ast.unparse(d).startswith('dataclass') for d in cls.decorator_list):
        return 'record', tuple(sorted(n.target.id for n in cls.body if isinstance(n, ast.AnnAssign)
                                       and isinstance(n.target, ast.Name) and annotation(n.annotation) != 'ClassVar'))
    return 'dynamic', ()


def shape(symbol, trail=()):
    if symbol in trail or len(trail) > 10:
        return 'dynamic', ()
    module, node = find(symbol)
    if not node:
        return 'missing', ()
    if isinstance(node, ast.ClassDef):
        return record_shape(symbol)
    rows = list(scoped(node))
    aliases = {**parse(module)[1], **imports(module, node.body)}
    owner = symbol.rpartition('.')[0]
    assignments = {}
    for row in rows:
        if isinstance(row, (ast.Assign, ast.AnnAssign)):
            for target in row.targets if isinstance(row, ast.Assign) else [row.target]:
                if isinstance(target, ast.Name):
                    assignments.setdefault(target.id, []).append(row.value)

    def resolve(expr):
        if isinstance(expr, ast.Name):
            return aliases.get(expr.id, module + '.' + expr.id)
        if isinstance(expr, ast.Attribute):
            attr = ast.unparse(expr.value)
            if attr == 'self':
                return owner + '.' + expr.attr
            if attr in attributes(owner):
                return attributes(owner)[attr] + '.' + expr.attr
            if isinstance(expr.value, ast.Call):
                return resolve(expr.value.func) + '.' + expr.attr
            values = assignments.get(attr, [])
            if len(values) == 1 and isinstance(values[0], ast.Call):
                return resolve(values[0].func) + '.' + expr.attr
        return ''

    def infer(expr, visited=()):
        if isinstance(expr, ast.Name):
            values = assignments.get(expr.id, [])
            if len(values) == 1 and expr.id not in visited:
                return infer(values[0], (*visited, expr.id))
        if isinstance(expr, ast.Dict):
            fields = {k.value:v for k,v in zip(expr.keys,expr.values)
                      if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            if any(isinstance(fields.get(k),ast.Constant) and fields[k].value is False for k in ('ok','success')):
                return 'failure', ()
            return ('record' if fields else 'mapping'), tuple(sorted(fields))
        if isinstance(expr, (ast.List,ast.ListComp,ast.Tuple)):
            return 'array', ()
        if isinstance(expr, (ast.Constant,ast.JoinedStr,ast.Compare)):
            return 'scalar', ()
        if isinstance(expr, ast.Call):
            name = ast.unparse(expr.func)
            if name in ('json.dumps','copy.deepcopy','deepcopy','asdict','dataclasses.asdict') and expr.args:
                return infer(expr.args[0], visited)
            if name in ('tuple','list','sorted'):
                return 'array', ()
            if name in ('int','float','bool','str','len'):
                return 'scalar', ()
            if name == 'dict' or (name in ('_json_result','_result') and module.startswith('unreal_tools.')):
                fields = {k.arg:k.value for k in expr.keywords if k.arg}
                if name == "dict" and len(expr.args) == 1 and fields:
                    # dict(record, ok=True) retains the record's other keys. Resolve
                    # the literal before classifying an overridden failure default.
                    base = expr.args[0]
                    if isinstance(base, ast.Name):
                        sources = assignments.get(base.id, ())
                        destructive = any(
                            isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name)
                            and item.value.id == base.id and item.attr in {"clear", "pop", "popitem"}
                            or isinstance(item, ast.Subscript) and isinstance(item.ctx, ast.Del)
                            and isinstance(item.value, ast.Name) and item.value.id == base.id
                            for item in rows
                        )
                        if len(sources) == 1 and not destructive:
                            base = sources[0]
                    if isinstance(base, ast.Dict) and all(
                            isinstance(k, ast.Constant) and isinstance(k.value, str) for k in base.keys):
                        fields = {**{k.value: v for k, v in zip(base.keys, base.values)}, **fields}
                if fields:
                    return infer(ast.Dict(keys=[ast.Constant(k) for k in fields],values=list(fields.values())))
                if expr.args:
                    return infer(expr.args[0], visited)
            if isinstance(expr.func,ast.Attribute) and expr.func.attr == 'to_dict':
                base = expr.func.value
                if isinstance(base,ast.Call):
                    target = resolve(base.func)
                    mod, fn = find(target)
                    if fn:
                        record = local_symbol(mod, annotation(getattr(fn, 'returns', None)))
                        if find(record + '.to_dict')[1]:
                            return shape(record + '.to_dict', trail + (symbol,))
                if isinstance(base,ast.Name) and base.id == 'self':
                    return record_shape(owner)
            target = resolve(expr.func)
            if target and find(target)[1]:
                result = shape(target, trail + (symbol,))
                if result[0] != 'dynamic':
                    return result
        return 'dynamic', ()

    variants = [infer(r.value) for r in rows if isinstance(r, ast.Return)]
    variants = [v for v in variants if v[0] != 'failure']
    if variants and all(t == 'record' for t,_ in variants):
        common = set.intersection(*(set(fields) for _,fields in variants))
        return ('record' if common else 'mapping'), tuple(sorted(common))
    if variants and len(set(variants)) == 1 and variants[0][0] not in ('dynamic','missing'):
        return variants[0]
    if module.startswith('unreal_tools.') and annotation(node.returns)=='str':
        return 'dynamic', ()
    return annotation_shape(symbol)


def target(host, op):
    if host == 'tech_connector':
        return EDITOR + '.TCEditorAPI.' + op.key.removeprefix('editor.')
    return op.function


# Successful wire payloads implemented outside Python. Keep these next to the
# extractor, never in a prompt, and never infer them from a tool's inputs.
NATIVE = {
    'unreal': {
        'animation.sample_pose': 'ok capability animation_path normalized_time sample_time_seconds play_length_seconds sampled_bone_count positions',
        'physics.qualify_chaos_ccd_substepping': 'ok capability backend discrete ccd substepped ccd_prevented_tunneling',
        'control_rig.qualify_execution': 'ok asset executed observable_output_changed observable_output_error',
        'motion_matching.qualify_decisions': 'ok capability status database_path pose_count cardinality weights_sqrt pose_values decisions',
    },
    'godot': {
        'scene.snapshot': 'scene nodes',
        'scene.list_nodes': 'scene nodes',
        'scene.select_node': 'node_path name',
        'scene.create_node': 'node_path name type',
        'scene.set_transform': 'node_path position',
        'scene.save': 'saved scene_path absolute_path',
        'workflow.inspect_scene_assembly': 'scene_path absolute_path node_path node_type parity_checks',
    },
    'unity': {
        'assets.import_fbx': 'asset_path absolute_path name',
        'prefab.create': 'asset_path absolute_path name',
        'material.create': 'asset_path absolute_path name',
        'material.assign': 'gameobject_name material_path renderer_count',
        'scene.add_prefab': 'object_id name',
        'workflow.inspect_prefab_asset': 'parity_checks model_guid material_guid prefab_guid',
    },
    'photoshop': {
        'document.info': 'name path file_path width height resolution colorMode bitDepth colorProfile layerCount parity_checks',
        'document.name': ':scalar', 'document.path': ':scalar',
        'document.batch_play': ':array', 'layer.list': ':array', 'selection.info': ':dynamic',
    },
    'gimp': {
        'image.convert_batch': 'ok files format',
        'texture.pack_pbr': 'ok output_path width height head_sha256 parity_checks',
        'script.run': ':dynamic',
    },
}


@lru_cache(None)
def script_shapes(host):
    """Read the dispatched script's printed JSON, without evaluating interpolations."""
    module = 'tech_connector.game_engine.integration.dcc_operation_service'
    generator = local_symbol(module, host + '_operation_code')
    _, fn = find(generator)
    if fn is None:
        raise LookupError(f'Cannot find the script generator {generator}')
    template = fn.body[-1].value
    source = ''.join(v.value if isinstance(v, ast.Constant) else 'placeholder' for v in template.values)
    records = {}
    for branch in ast.walk(ast.parse(source)):
        if not isinstance(branch, ast.If) or not isinstance(branch.test, ast.Compare):
            continue
        test = branch.test
        if ast.unparse(test.left) != 'operation' or not isinstance(test.ops[0], ast.Eq):
            continue
        key = ast.literal_eval(test.comparators[0])
        if key in ('api.call', 'script.run', 'tool.call'):
            continue
        body = ast.Module(body=branch.body, type_ignores=[])
        for call in scoped(body):
            if not isinstance(call, ast.Call) or ast.unparse(call.func) != 'print' or not call.args:
                continue
            payload = call.args[0]
            if isinstance(payload, ast.Call) and ast.unparse(payload.func) == 'json.dumps':
                value = payload.args[0]
                if isinstance(value, ast.Name):
                    values = [s.value for s in branch.body if isinstance(s, ast.Assign)
                              and ast.unparse(s.targets[0]) == value.id and s.lineno < call.lineno]
                    if len(values) == 1:
                        value = values[0]
                if isinstance(value, ast.Call) and isinstance(value.func, (ast.Name, ast.Attribute)):
                    # A generated bridge may import the function or the module
                    # containing it. Follow only a statically imported local name.
                    local, dot, suffix = ast.unparse(value.func).partition(".")
                    imports = [node for node in branch.body if isinstance(node, ast.ImportFrom)
                               and node.module and node.lineno < call.lineno]
                    origins = {node.module + "." + name.name + dot + suffix
                               for node in imports for name in node.names
                               if (name.asname or name.name) == local}
                    if len(origins) == 1:
                        result = shape(next(iter(origins)))
                        if result[0] != "missing":
                            records[key] = result
                if isinstance(value, ast.Dict):
                    fields = tuple(sorted(k.value for k in value.keys if isinstance(k, ast.Constant)))
                    if fields:
                        records[key] = 'record', fields
            elif isinstance(payload, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                records.setdefault(key, ('scalar', ()))
    return records


def contract(host, op):
    if op.execution_mode == 'user_delegated':
        return 'delegated', ()
    if op.function in ('bridge.session_info', 'bridge.get_scene_snapshot'):
        return 'mapping', ()
    native = NATIVE.get(host, {}).get(op.key)
    if native:
        return (native[1:], ()) if native.startswith(':') else ('record', tuple(sorted(native.split())))
    if host in ('maya', 'blender'):
        script = script_shapes(host).get(op.key)
        if script:
            return script
        if op.key in ('api.call', 'script.run', 'tool.call'):
            return 'dynamic', ()
    if host == 'blender':
        from tech_connector.bridges.blender.operation_code import MARKER_FUNCTIONS
        if op.key in MARKER_FUNCTIONS:
            return shape('blender_tools.creator_assets.' + MARKER_FUNCTIONS[op.key])
    if op.function.startswith(host + ".command.") and not op.mutates_project and op.context_read_safe:
        from tech_connector.services.transport_contracts import transport_contract
        fields = (op.invocation_contract or {}).get("result_fields")
        transport = transport_contract(host, op)
        if fields and transport and transport["status"] == "transport_bound":
            return "record", tuple(sorted(fields))
    return shape(target(host, op))


def generate():
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    for host in HOSTS:
        registry = dcc_operation_registry(host)
        if not registry:
            raise ValueError(f'Cannot build from an empty registry for {host}')
        readbacks = {}
        for op in registry.values():
            inspection = getattr(op, 'inspection', {}) or {}
            readbacks.setdefault(inspection.get('operation'), set()).update(inspection.get('checks', {}))
        for key, op in sorted(registry.items()):
            kind, fields = contract(host, op)
            if kind == 'missing':
                raise ValueError(f'No implementation for {host}:{key} ({op.function})')
            # A nested path is selectable only when independently named by
            # the registered readback and its parent exists on the producer.
            fields = tuple(sorted(set(fields) | {p for p in readbacks.get(key, ())
                                  if isinstance(p, str) and p.split('.')[0] in fields}))
            yield host, key, op.function, kind, fields


if __name__ == '__main__':
    rows = list(generate())
    for h in HOSTS:
        print(h, Counter(x[3] for x in rows if x[0]==h))
    text = '# Generated by tech_connector.benchmarks.build_result_contracts. Do not hand edit.\nRESULTS = {\n'
    text += ''.join(f'    {(host, key)!r}: {(function, kind, fields)!r},\n' for host,key,function,kind,fields in rows)
    text += '}\n'
    if '--check' in sys.argv:
        if DESTINATION.read_text(encoding='utf-8') != text:
            sys.exit('Operation source and result index differ. Regenerate the result contracts.')
    else:
        DESTINATION.write_text(text, encoding='utf-8')

