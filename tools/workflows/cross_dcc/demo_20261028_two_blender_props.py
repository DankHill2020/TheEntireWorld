"""Generated pipeline.
Goal: Export two separate static meshes named Crate_A and Barrel_B from Blender as FBX and import both into Unreal under /Game/TechConnector/Demo/TwoProps; verify registry readback.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback


def demo_20261028_two_blender_props(session_ports=None, require_live_preflight=True, operation_timeout_seconds=120.0, step2_skeleton_path=None, step5_skeleton_path=None):
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    _tc_pipeline_hosts = ['blender', 'unreal']
    _tc_pipeline_callables = {'blender': ['ai_studio.blender.generated.blender_export_fbx'], 'unreal': ['unreal_tools.asset_transfer_adapter.import_fbx_verified', 'unreal_tools.asset_transfer_adapter.registry_readback']}
    _tc_session_ports = dict(session_ports or {})
    if require_live_preflight and _tc_pipeline_hosts:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports
        _tc_session_ports = resolve_pipeline_session_ports(_tc_pipeline_hosts, session_ports=_tc_session_ports, callables_by_host=_tc_pipeline_callables, timeout_seconds=operation_timeout_seconds)
    _tc_context_checks = [{'step': 1, 'host': 'blender', 'params': {'selection': {'$pipeline_context': 'dcc_export_scope_v1', 'host': 'blender', 'scope': 'named_object', 'subject': 'static_mesh', 'name': 'Crate_A', 'label': 'Named mesh Crate_A'}}}, {'step': 4, 'host': 'blender', 'params': {'selection': {'$pipeline_context': 'dcc_export_scope_v1', 'host': 'blender', 'scope': 'named_object', 'subject': 'static_mesh', 'name': 'Barrel_B', 'label': 'Named mesh Barrel_B'}}}]
    _tc_resolved_context = {}
    if require_live_preflight:
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import resolve_pipeline_context_params
        for _tc_check in _tc_context_checks:
            _tc_resolved_context[_tc_check['step']] = resolve_pipeline_context_params(_tc_check['params'], host=_tc_check['host'], session_port=_tc_session_ports.get(_tc_check['host']), timeout_seconds=operation_timeout_seconds)
    flow_links = [{'from': 'step1', 'to': 'step2'}, {'from': 'step2', 'to': 'step3'}, {'from': 'step4', 'to': 'step5'}, {'from': 'step5', 'to': 'step6'}]
    print('[Pipeline 1/6] START BLENDER: stage_01_blender_blender_export_fbx')
    try:
        _step1_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'output_path': '${pipeline_workspace}/Crate_A.fbx', 'selection': {'$pipeline_context': 'dcc_export_scope_v1', 'host': 'blender', 'scope': 'named_object', 'subject': 'static_mesh', 'name': 'Crate_A', 'label': 'Named mesh Crate_A'}, 'settings': {'axis_forward': '-Y', 'axis_up': 'Z', 'apply_unit_scale': True, 'bake_animation': False}}
        _operation_params.update(_tc_resolved_context.get(1, {}))
        step1_result = execute_pipeline_operation('blender', 'blender.export_fbx', 'ai_studio.blender.generated.blender_export_fbx', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step1_outputs = {}
        step1_outputs['fbx_path'] = step1_result.get('fbx_path', _operation_params.get('output_path'))
        if step1_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/6] COMPLETE BLENDER: stage_01_blender_blender_export_fbx ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'stage_01_blender_blender_export_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/6] FAILED BLENDER: stage_01_blender_blender_export_fbx - {e}')
        trace.append({'step': 1, 'name': 'stage_01_blender_blender_export_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 2/6] START UNREAL: stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified')
    try:
        _step2_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'source_file': outputs['step1']['fbx_path'], 'destination_path': '/Game/TechConnector/Demo/TwoProps', 'subject': 'static_mesh', 'skeleton_path': step2_skeleton_path, 'replace_existing': False, 'save': True, 'assemble_lods': False}
        _operation_params.update(_tc_resolved_context.get(2, {}))
        step2_result = execute_pipeline_operation('unreal', 'unreal_tools.asset_transfer_adapter.import_fbx_verified', 'unreal_tools.asset_transfer_adapter.import_fbx_verified', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step2_outputs = {}
        step2_outputs['asset_path'] = step2_result.get('asset_path', None)
        if step2_outputs['asset_path'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_path')
        step2_outputs['imported_paths'] = step2_result.get('imported_paths', None)
        if step2_outputs['imported_paths'] is None:
            raise RuntimeError('DCC stage did not return required output: imported_paths')
        step2_outputs['asset_count'] = step2_result.get('asset_count', None)
        if step2_outputs['asset_count'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_count')
        outputs['step2'] = step2_outputs
        results['step2'] = step2_result
        print(f'[Pipeline 2/6] COMPLETE UNREAL: stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified ({(time.perf_counter() - _step2_started) * 1000.0:.1f} ms)')
        trace.append({'step': 2, 'name': 'stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': step2_result.get('rollback') if isinstance(step2_result, dict) else None, 'outputs': step2_outputs, 'result': step2_result})
    except Exception as e:
        print(f'[Pipeline 2/6] FAILED UNREAL: stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified - {e}')
        trace.append({'step': 2, 'name': 'stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 2 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 3/6] START UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback')
    try:
        _step3_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'imported_paths': outputs['step2']['imported_paths'], 'destination_path': '/Game/TechConnector/Demo/TwoProps'}
        _operation_params.update(_tc_resolved_context.get(3, {}))
        step3_result = execute_pipeline_operation('unreal', 'unreal_tools.asset_transfer_adapter.registry_readback', 'unreal_tools.asset_transfer_adapter.registry_readback', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step3_outputs = {}
        step3_outputs['assets'] = step3_result.get('assets', None)
        if step3_outputs['assets'] is None:
            raise RuntimeError('DCC stage did not return required output: assets')
        step3_outputs['asset_count'] = step3_result.get('asset_count', None)
        if step3_outputs['asset_count'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_count')
        outputs['step3'] = step3_outputs
        results['step3'] = step3_result
        print(f'[Pipeline 3/6] COMPLETE UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback ({(time.perf_counter() - _step3_started) * 1000.0:.1f} ms)')
        trace.append({'step': 3, 'name': 'stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': step3_result.get('rollback') if isinstance(step3_result, dict) else None, 'outputs': step3_outputs, 'result': step3_result})
    except Exception as e:
        print(f'[Pipeline 3/6] FAILED UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback - {e}')
        trace.append({'step': 3, 'name': 'stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 3 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 4/6] START BLENDER: stage_04_blender_blender_export_fbx')
    try:
        _step4_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'output_path': '${pipeline_workspace}/Barrel_B.fbx', 'selection': {'$pipeline_context': 'dcc_export_scope_v1', 'host': 'blender', 'scope': 'named_object', 'subject': 'static_mesh', 'name': 'Barrel_B', 'label': 'Named mesh Barrel_B'}, 'settings': {'axis_forward': '-Y', 'axis_up': 'Z', 'apply_unit_scale': True, 'bake_animation': False}}
        _operation_params.update(_tc_resolved_context.get(4, {}))
        step4_result = execute_pipeline_operation('blender', 'blender.export_fbx', 'ai_studio.blender.generated.blender_export_fbx', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step4_outputs = {}
        step4_outputs['fbx_path'] = step4_result.get('fbx_path', _operation_params.get('output_path'))
        if step4_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        outputs['step4'] = step4_outputs
        results['step4'] = step4_result
        print(f'[Pipeline 4/6] COMPLETE BLENDER: stage_04_blender_blender_export_fbx ({(time.perf_counter() - _step4_started) * 1000.0:.1f} ms)')
        trace.append({'step': 4, 'name': 'stage_04_blender_blender_export_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step4_started) * 1000.0, 3), 'rollback': step4_result.get('rollback') if isinstance(step4_result, dict) else None, 'outputs': step4_outputs, 'result': step4_result})
    except Exception as e:
        print(f'[Pipeline 4/6] FAILED BLENDER: stage_04_blender_blender_export_fbx - {e}')
        trace.append({'step': 4, 'name': 'stage_04_blender_blender_export_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step4_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 4 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 5/6] START UNREAL: stage_05_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified')
    try:
        _step5_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'source_file': outputs['step4']['fbx_path'], 'destination_path': '/Game/TechConnector/Demo/TwoProps', 'subject': 'static_mesh', 'skeleton_path': step5_skeleton_path, 'replace_existing': False, 'save': True, 'assemble_lods': False}
        _operation_params.update(_tc_resolved_context.get(5, {}))
        step5_result = execute_pipeline_operation('unreal', 'unreal_tools.asset_transfer_adapter.import_fbx_verified', 'unreal_tools.asset_transfer_adapter.import_fbx_verified', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step5_outputs = {}
        step5_outputs['asset_path'] = step5_result.get('asset_path', None)
        if step5_outputs['asset_path'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_path')
        step5_outputs['imported_paths'] = step5_result.get('imported_paths', None)
        if step5_outputs['imported_paths'] is None:
            raise RuntimeError('DCC stage did not return required output: imported_paths')
        step5_outputs['asset_count'] = step5_result.get('asset_count', None)
        if step5_outputs['asset_count'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_count')
        outputs['step5'] = step5_outputs
        results['step5'] = step5_result
        print(f'[Pipeline 5/6] COMPLETE UNREAL: stage_05_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified ({(time.perf_counter() - _step5_started) * 1000.0:.1f} ms)')
        trace.append({'step': 5, 'name': 'stage_05_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step5_started) * 1000.0, 3), 'rollback': step5_result.get('rollback') if isinstance(step5_result, dict) else None, 'outputs': step5_outputs, 'result': step5_result})
    except Exception as e:
        print(f'[Pipeline 5/6] FAILED UNREAL: stage_05_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified - {e}')
        trace.append({'step': 5, 'name': 'stage_05_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step5_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 5 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 6/6] START UNREAL: stage_06_unreal_unreal_tools_asset_transfer_adapter_registry_readback')
    try:
        _step6_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'imported_paths': outputs['step5']['imported_paths'], 'destination_path': '/Game/TechConnector/Demo/TwoProps'}
        _operation_params.update(_tc_resolved_context.get(6, {}))
        step6_result = execute_pipeline_operation('unreal', 'unreal_tools.asset_transfer_adapter.registry_readback', 'unreal_tools.asset_transfer_adapter.registry_readback', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step6_outputs = {}
        step6_outputs['assets'] = step6_result.get('assets', None)
        if step6_outputs['assets'] is None:
            raise RuntimeError('DCC stage did not return required output: assets')
        step6_outputs['asset_count'] = step6_result.get('asset_count', None)
        if step6_outputs['asset_count'] is None:
            raise RuntimeError('DCC stage did not return required output: asset_count')
        outputs['step6'] = step6_outputs
        results['step6'] = step6_result
        print(f'[Pipeline 6/6] COMPLETE UNREAL: stage_06_unreal_unreal_tools_asset_transfer_adapter_registry_readback ({(time.perf_counter() - _step6_started) * 1000.0:.1f} ms)')
        trace.append({'step': 6, 'name': 'stage_06_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step6_started) * 1000.0, 3), 'rollback': step6_result.get('rollback') if isinstance(step6_result, dict) else None, 'outputs': step6_outputs, 'result': step6_result})
    except Exception as e:
        print(f'[Pipeline 6/6] FAILED UNREAL: stage_06_unreal_unreal_tools_asset_transfer_adapter_registry_readback - {e}')
        trace.append({'step': 6, 'name': 'stage_06_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step6_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 6 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 6 stage(s) succeeded')
    return results.get('step6')
