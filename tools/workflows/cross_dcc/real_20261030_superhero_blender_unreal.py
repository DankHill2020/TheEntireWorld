"""Generated pipeline.
Goal: Build a pipeline: import C:/depot/tools/maya_tools/Rigging/joint_placement_regression_cases/assets/quaternius_universal_base/Superhero_Male_FullBody.fbx into Blender, export the rigged character as FBX to C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/outputs/Superhero_Male_Publish.fbx, then import into Unreal /Game/TechConnector/Examples/SuperheroMale and verify registry readback.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback

def real_20261030_superhero_blender_unreal(response):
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

def real_20261030_superhero_blender_unreal(session_ports=None, require_live_preflight=True, operation_timeout_seconds=120.0, step3_skeleton_path=None):
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    _tc_pipeline_hosts = ['blender', 'unreal']
    _tc_pipeline_callables = {'blender': ['blender_tools.io.import_fbx', 'ai_studio.blender.generated.blender_export_fbx'], 'unreal': ['unreal_tools.asset_transfer_adapter.import_fbx_verified', 'unreal_tools.asset_transfer_adapter.registry_readback']}
    _tc_session_ports = dict(session_ports or {})
    if require_live_preflight and _tc_pipeline_hosts:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports
        _tc_session_ports = resolve_pipeline_session_ports(_tc_pipeline_hosts, session_ports=_tc_session_ports, callables_by_host=_tc_pipeline_callables, timeout_seconds=operation_timeout_seconds)
    flow_links = [{'from': 'step1', 'to': 'step2'}, {'from': 'step2', 'to': 'step3'}, {'from': 'step3', 'to': 'step4'}]
    print('[Pipeline 1/4] START BLENDER: stage_01_blender_io_import_fbx')
    try:
        _step1_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'filepath': 'C:/depot/tools/maya_tools/Rigging/joint_placement_regression_cases/assets/quaternius_universal_base/Superhero_Male_FullBody.fbx', 'use_image_search': True}
        step1_result = execute_pipeline_operation('blender', 'io.import_fbx', 'blender_tools.io.import_fbx', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step1_outputs = {}
        step1_outputs['blender_scene'] = step1_result.get('blender_scene', None)
        if step1_outputs['blender_scene'] is None:
            raise RuntimeError('DCC stage did not return required output: blender_scene')
        step1_outputs['objects'] = step1_result.get('objects', None)
        if step1_outputs['objects'] is None:
            raise RuntimeError('DCC stage did not return required output: objects')
        step1_outputs['meshes'] = step1_result.get('meshes', None)
        if step1_outputs['meshes'] is None:
            raise RuntimeError('DCC stage did not return required output: meshes')
        step1_outputs['armatures'] = step1_result.get('armatures', None)
        if step1_outputs['armatures'] is None:
            raise RuntimeError('DCC stage did not return required output: armatures')
        step1_outputs['animations'] = step1_result.get('animations', None)
        if step1_outputs['animations'] is None:
            raise RuntimeError('DCC stage did not return required output: animations')
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/4] COMPLETE BLENDER: stage_01_blender_io_import_fbx ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'stage_01_blender_io_import_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/4] FAILED BLENDER: stage_01_blender_io_import_fbx - {e}')
        trace.append({'step': 1, 'name': 'stage_01_blender_io_import_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 2/4] START BLENDER: stage_02_blender_blender_export_fbx')
    try:
        _step2_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'output_path': 'C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/outputs/Superhero_Male_Publish.fbx', 'selection': outputs['step1']['objects'], 'settings': {'axis_forward': '-Y', 'axis_up': 'Z', 'apply_unit_scale': True, 'bake_animation': True}}
        step2_result = execute_pipeline_operation('blender', 'blender.export_fbx', 'ai_studio.blender.generated.blender_export_fbx', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step2_outputs = {}
        step2_outputs['fbx_path'] = step2_result.get('fbx_path', _operation_params.get('output_path'))
        if step2_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        outputs['step2'] = step2_outputs
        results['step2'] = step2_result
        print(f'[Pipeline 2/4] COMPLETE BLENDER: stage_02_blender_blender_export_fbx ({(time.perf_counter() - _step2_started) * 1000.0:.1f} ms)')
        trace.append({'step': 2, 'name': 'stage_02_blender_blender_export_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': step2_result.get('rollback') if isinstance(step2_result, dict) else None, 'outputs': step2_outputs, 'result': step2_result})
    except Exception as e:
        print(f'[Pipeline 2/4] FAILED BLENDER: stage_02_blender_blender_export_fbx - {e}')
        trace.append({'step': 2, 'name': 'stage_02_blender_blender_export_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 2 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 3/4] START UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified')
    try:
        _step3_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'source_file': outputs['step2']['fbx_path'], 'destination_path': '/Game/TechConnector/Examples/SuperheroMale', 'subject': 'skeletal_mesh', 'skeleton_path': step3_skeleton_path, 'replace_existing': False, 'save': True, 'assemble_lods': False}
        step3_result = execute_pipeline_operation('unreal', 'unreal_tools.asset_transfer_adapter.import_fbx_verified', 'unreal_tools.asset_transfer_adapter.import_fbx_verified', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step3_outputs = {}
        step3_outputs['asset_path'] = step3_result.get('asset_path', None)
        if step3_outputs['asset_path'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_path')
        step3_outputs['imported_paths'] = step3_result.get('imported_paths', None)
        if step3_outputs['imported_paths'] is None:
            raise RuntimeError('DCC stage did not return required output: imported_paths')
        step3_outputs['asset_count'] = step3_result.get('asset_count', None)
        if step3_outputs['asset_count'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_count')
        outputs['step3'] = step3_outputs
        results['step3'] = step3_result
        print(f'[Pipeline 3/4] COMPLETE UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified ({(time.perf_counter() - _step3_started) * 1000.0:.1f} ms)')
        trace.append({'step': 3, 'name': 'stage_03_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': step3_result.get('rollback') if isinstance(step3_result, dict) else None, 'outputs': step3_outputs, 'result': step3_result})
    except Exception as e:
        print(f'[Pipeline 3/4] FAILED UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified - {e}')
        trace.append({'step': 3, 'name': 'stage_03_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 3 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 4/4] START UNREAL: stage_04_unreal_unreal_tools_asset_transfer_adapter_registry_readback')
    try:
        _step4_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'imported_paths': outputs['step3']['imported_paths'], 'destination_path': '/Game/TechConnector/Examples/SuperheroMale'}
        step4_result = execute_pipeline_operation('unreal', 'unreal_tools.asset_transfer_adapter.registry_readback', 'unreal_tools.asset_transfer_adapter.registry_readback', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step4_outputs = {}
        step4_outputs['assets'] = step4_result.get('assets', None)
        if step4_outputs['assets'] is None:
            raise RuntimeError('DCC stage did not return required output: assets')
        step4_outputs['asset_count'] = step4_result.get('asset_count', None)
        if step4_outputs['asset_count'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_count')
        outputs['step4'] = step4_outputs
        results['step4'] = step4_result
        print(f'[Pipeline 4/4] COMPLETE UNREAL: stage_04_unreal_unreal_tools_asset_transfer_adapter_registry_readback ({(time.perf_counter() - _step4_started) * 1000.0:.1f} ms)')
        trace.append({'step': 4, 'name': 'stage_04_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step4_started) * 1000.0, 3), 'rollback': step4_result.get('rollback') if isinstance(step4_result, dict) else None, 'outputs': step4_outputs, 'result': step4_result})
    except Exception as e:
        print(f'[Pipeline 4/4] FAILED UNREAL: stage_04_unreal_unreal_tools_asset_transfer_adapter_registry_readback - {e}')
        trace.append({'step': 4, 'name': 'stage_04_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step4_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 4 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 4 stage(s) succeeded')
    return results.get('step4')
