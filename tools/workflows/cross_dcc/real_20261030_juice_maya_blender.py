"""Generated pipeline.
Goal: Build a pipeline: import C:/depot/ArtSource/Rigs/mocap_rigs/Juice_rig_update.fbx into Maya, export its skeleton and mesh to C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/outputs/JuiceRig_clean.fbx, import that FBX into Blender.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback

def real_20261030_juice_maya_blender(response):
    (ok, payload) = response if isinstance(response, tuple) and len(response) == 2 else (True, response)
    if not ok:
        raise RuntimeError(str(payload))
    if isinstance(payload, dict):
        if payload.get('ok') is False:
            detail = '\n'.join((str(value) for value in (payload.get('error'), payload.get('traceback'), payload.get('python_stderr')) if value)) or str(payload)
            raise RuntimeError(str(detail))
        for key in ('python_result', 'result', 'data'):
            nested = payload.get(key)
            if isinstance(nested, dict):
                return nested
        text = payload.get('python_stdout') or payload.get('stdout') or payload.get('raw')
        if text:
            payload = text
        else:
            return payload
    if isinstance(payload, str):
        for line in reversed([line.strip() for line in payload.splitlines() if line.strip()]):
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    return parsed
            except (TypeError, ValueError):
                continue
    return {'result': payload}

def real_20261030_juice_maya_blender(session_ports=None, require_live_preflight=True, operation_timeout_seconds=120.0, step1_namespace=None):
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    _tc_pipeline_hosts = ['maya', 'blender']
    _tc_pipeline_callables = {'maya': ['maya_tools.Animation.bridge_import.import_fbx', 'maya_tools.Animation.anim_export.bridge_export.export_fbx'], 'blender': ['blender_tools.io.import_fbx']}
    _tc_session_ports = dict(session_ports or {})
    if require_live_preflight and _tc_pipeline_hosts:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports
        _tc_session_ports = resolve_pipeline_session_ports(_tc_pipeline_hosts, session_ports=_tc_session_ports, callables_by_host=_tc_pipeline_callables, timeout_seconds=operation_timeout_seconds)
    _tc_context_checks = {row['step']: row for row in [{'step': 2, 'host': 'maya', 'params': {'nodes': {'$pipeline_context': 'dcc_export_scope_v1', 'host': 'maya', 'scope': 'rig_contents', 'subject': 'skeletal_mesh', 'label': 'Rig, skinned meshes, and export children', 'require_selection': False}}}]}
    _tc_resolved_context = {}
    if require_live_preflight:
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import resolve_pipeline_context_params
        if 1 in _tc_context_checks:
            _tc_check = _tc_context_checks[1]
            _tc_resolved_context[1] = resolve_pipeline_context_params(_tc_check['params'], host=_tc_check['host'], session_port=_tc_session_ports.get(_tc_check['host']), timeout_seconds=operation_timeout_seconds)
    flow_links = [{'from': 'step1', 'to': 'step2'}, {'from': 'step2', 'to': 'step3'}]
    print('[Pipeline 1/3] START MAYA: stage_01_maya_io_import_fbx')
    try:
        _step1_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'filepath': 'C:/depot/ArtSource/Rigs/mocap_rigs/Juice_rig_update.fbx', 'namespace': step1_namespace}
        if require_live_preflight and 1 in _tc_context_checks and (1 not in _tc_resolved_context):
            _tc_check = _tc_context_checks[1]
            _tc_resolved_context[1] = resolve_pipeline_context_params(_tc_check['params'], host=_tc_check['host'], session_port=_tc_session_ports.get(_tc_check['host']), timeout_seconds=operation_timeout_seconds)
        _operation_params.update(_tc_resolved_context.get(1, {}))
        step1_result = execute_pipeline_operation('maya', 'io.import_fbx', 'maya_tools.Animation.bridge_import.import_fbx', _operation_params, session_port=_tc_session_ports.get('maya'), timeout_seconds=operation_timeout_seconds)
        step1_outputs = {}
        step1_outputs['maya_scene'] = step1_result.get('maya_scene', None)
        if step1_outputs['maya_scene'] is None:
            raise RuntimeError('DCC stage did not return required output: maya_scene')
        step1_outputs['objects'] = step1_result.get('objects', None)
        if step1_outputs['objects'] is None:
            raise RuntimeError('DCC stage did not return required output: objects')
        step1_outputs['joints'] = step1_result.get('joints', None)
        if step1_outputs['joints'] is None:
            raise RuntimeError('DCC stage did not return required output: joints')
        step1_outputs['meshes'] = step1_result.get('meshes', None)
        if step1_outputs['meshes'] is None:
            raise RuntimeError('DCC stage did not return required output: meshes')
        step1_outputs['animations'] = step1_result.get('animations', None)
        if step1_outputs['animations'] is None:
            raise RuntimeError('DCC stage did not return required output: animations')
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/3] COMPLETE MAYA: stage_01_maya_io_import_fbx ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'stage_01_maya_io_import_fbx', 'host': 'maya', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/3] FAILED MAYA: stage_01_maya_io_import_fbx - {e}')
        trace.append({'step': 1, 'name': 'stage_01_maya_io_import_fbx', 'host': 'maya', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 2/3] START MAYA: stage_02_maya_animation_export')
    try:
        _step2_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'export_path': 'C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/outputs/JuiceRig_clean.fbx', 'start_frame': 1, 'end_frame': 120, 'selected_only': True, 'nodes': {'$pipeline_context': 'dcc_export_scope_v1', 'host': 'maya', 'scope': 'rig_contents', 'subject': 'skeletal_mesh', 'label': 'Rig, skinned meshes, and export children', 'require_selection': False}, 'bake_animation': True, 'use_animation_range': False}
        if require_live_preflight and 2 in _tc_context_checks and (2 not in _tc_resolved_context):
            _tc_check = _tc_context_checks[2]
            _tc_resolved_context[2] = resolve_pipeline_context_params(_tc_check['params'], host=_tc_check['host'], session_port=_tc_session_ports.get(_tc_check['host']), timeout_seconds=operation_timeout_seconds)
        _operation_params.update(_tc_resolved_context.get(2, {}))
        step2_result = execute_pipeline_operation('maya', 'animation.export', 'maya_tools.Animation.anim_export.bridge_export.export_fbx', _operation_params, session_port=_tc_session_ports.get('maya'), timeout_seconds=operation_timeout_seconds)
        step2_outputs = {}
        step2_outputs['fbx_path'] = step2_result.get('fbx_path', _operation_params.get('export_path'))
        if step2_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        outputs['step2'] = step2_outputs
        results['step2'] = step2_result
        print(f'[Pipeline 2/3] COMPLETE MAYA: stage_02_maya_animation_export ({(time.perf_counter() - _step2_started) * 1000.0:.1f} ms)')
        trace.append({'step': 2, 'name': 'stage_02_maya_animation_export', 'host': 'maya', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': step2_result.get('rollback') if isinstance(step2_result, dict) else None, 'outputs': step2_outputs, 'result': step2_result})
    except Exception as e:
        print(f'[Pipeline 2/3] FAILED MAYA: stage_02_maya_animation_export - {e}')
        trace.append({'step': 2, 'name': 'stage_02_maya_animation_export', 'host': 'maya', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 2 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 3/3] START BLENDER: stage_03_blender_io_import_fbx')
    try:
        _step3_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'filepath': outputs['step2']['fbx_path'], 'use_image_search': True}
        if require_live_preflight and 3 in _tc_context_checks and (3 not in _tc_resolved_context):
            _tc_check = _tc_context_checks[3]
            _tc_resolved_context[3] = resolve_pipeline_context_params(_tc_check['params'], host=_tc_check['host'], session_port=_tc_session_ports.get(_tc_check['host']), timeout_seconds=operation_timeout_seconds)
        _operation_params.update(_tc_resolved_context.get(3, {}))
        step3_result = execute_pipeline_operation('blender', 'io.import_fbx', 'blender_tools.io.import_fbx', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step3_outputs = {}
        step3_outputs['blender_scene'] = step3_result.get('blender_scene', None)
        if step3_outputs['blender_scene'] is None:
            raise RuntimeError('DCC stage did not return required output: blender_scene')
        step3_outputs['objects'] = step3_result.get('objects', None)
        if step3_outputs['objects'] is None:
            raise RuntimeError('DCC stage did not return required output: objects')
        step3_outputs['meshes'] = step3_result.get('meshes', None)
        if step3_outputs['meshes'] is None:
            raise RuntimeError('DCC stage did not return required output: meshes')
        step3_outputs['armatures'] = step3_result.get('armatures', None)
        if step3_outputs['armatures'] is None:
            raise RuntimeError('DCC stage did not return required output: armatures')
        step3_outputs['animations'] = step3_result.get('animations', None)
        if step3_outputs['animations'] is None:
            raise RuntimeError('DCC stage did not return required output: animations')
        outputs['step3'] = step3_outputs
        results['step3'] = step3_result
        print(f'[Pipeline 3/3] COMPLETE BLENDER: stage_03_blender_io_import_fbx ({(time.perf_counter() - _step3_started) * 1000.0:.1f} ms)')
        trace.append({'step': 3, 'name': 'stage_03_blender_io_import_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': step3_result.get('rollback') if isinstance(step3_result, dict) else None, 'outputs': step3_outputs, 'result': step3_result})
    except Exception as e:
        print(f'[Pipeline 3/3] FAILED BLENDER: stage_03_blender_io_import_fbx - {e}')
        trace.append({'step': 3, 'name': 'stage_03_blender_io_import_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 3 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 3 stage(s) succeeded')
    return results.get('step3')
