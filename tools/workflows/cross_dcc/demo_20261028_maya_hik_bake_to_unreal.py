"""Generated pipeline.
Goal: In Maya, transfer animation FBX "C:/depot/ArtSource/Exports/Animation/Gameplay/TesBoi.fbx" onto control rig "C:/depot/ArtSource/Rigs/Juice_rig_update.0001.ma" using target HIK "C:/depot/ArtSource/Rigs/mocap_rigs/Juice_rig_update.fbx"; bake animation to animator controls, save scene "C:/Users/Aaron/Documents/ChatGPT/TechConnect/demo_pipelines_20261028/outputs/TesBoi_Demo.ma" and export clean FBX to "C:/Users/Aaron/Documents/ChatGPT/TechConnect/demo_pipelines_20261028/outputs/TesBoi_Demo.fbx", then import into Unreal at /Game/TechConnector/Demo/TesBoi using skeleton /Game/TCProbe/TesBoiCarrierV1/SK_TesBoiCarrier_Skeleton and verify registry readback.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback


def demo_20261028_maya_hik_bake_to_unreal(session_ports=None, require_live_preflight=True, operation_timeout_seconds=120.0, maya_fbx_to_engine_timeout_seconds=300.0):
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    _tc_pipeline_hosts = ['maya', 'unreal']
    _tc_pipeline_callables = {'maya': ['maya_tools.Rigging.mocap.fbx_to_engine.transfer_fbx_to_engine'], 'unreal': ['unreal_tools.asset_transfer_adapter.import_fbx_verified', 'unreal_tools.asset_transfer_adapter.registry_readback']}
    _tc_session_ports = dict(session_ports or {})
    if require_live_preflight and _tc_pipeline_hosts:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports
        _tc_session_ports = resolve_pipeline_session_ports(_tc_pipeline_hosts, session_ports=_tc_session_ports, callables_by_host=_tc_pipeline_callables, timeout_seconds=operation_timeout_seconds)
    flow_links = [{'from': 'step1', 'to': 'step2'}, {'from': 'step2', 'to': 'step3'}]
    print('[Pipeline 1/3] START MAYA: stage_01_maya_animation_fbx_to_engine')
    try:
        _step1_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'animation_fbx': 'C:/depot/ArtSource/Exports/Animation/Gameplay/TesBoi.fbx', 'rig_scene': 'C:/depot/ArtSource/Rigs/Juice_rig_update.0001.ma', 'target_hik_fbx': 'C:/depot/ArtSource/Rigs/mocap_rigs/Juice_rig_update.fbx', 'output_scene': 'C:/Users/Aaron/Documents/ChatGPT/TechConnect/demo_pipelines_20261028/outputs/TesBoi_Demo.ma', 'output_fbx': 'C:/Users/Aaron/Documents/ChatGPT/TechConnect/demo_pipelines_20261028/outputs/TesBoi_Demo.fbx', 'source_hik_fbx': None, 'source_mapping': None, 'source_tpose_frame': None, 'mapping_profile': None, 'target_character': None, 'overwrite': False, 'force_discard_scene': False}
        step1_result = execute_pipeline_operation('maya', 'animation.fbx_to_engine', 'maya_tools.Rigging.mocap.fbx_to_engine.transfer_fbx_to_engine', _operation_params, session_port=_tc_session_ports.get('maya'), timeout_seconds=maya_fbx_to_engine_timeout_seconds)
        step1_outputs = {}
        step1_outputs['fbx_path'] = step1_result.get('fbx_path', None)
        if step1_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        step1_outputs['maya_scene'] = step1_result.get('maya_scene', None)
        if step1_outputs['maya_scene'] is None:
            raise RuntimeError('DCC stage did not return required output: maya_scene')
        step1_outputs['frame_range'] = step1_result.get('frame_range', None)
        if step1_outputs['frame_range'] is None:
            raise RuntimeError('DCC stage did not return required output: frame_range')
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/3] COMPLETE MAYA: stage_01_maya_animation_fbx_to_engine ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'stage_01_maya_animation_fbx_to_engine', 'host': 'maya', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/3] FAILED MAYA: stage_01_maya_animation_fbx_to_engine - {e}')
        trace.append({'step': 1, 'name': 'stage_01_maya_animation_fbx_to_engine', 'host': 'maya', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 2/3] START UNREAL: stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified')
    try:
        _step2_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'source_file': outputs['step1']['fbx_path'], 'destination_path': '/Game/TechConnector/Demo/TesBoi', 'subject': 'animation', 'skeleton_path': '/Game/TCProbe/TesBoiCarrierV1/SK_TesBoiCarrier_Skeleton', 'replace_existing': False, 'save': True, 'assemble_lods': False}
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
        print(f'[Pipeline 2/3] COMPLETE UNREAL: stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified ({(time.perf_counter() - _step2_started) * 1000.0:.1f} ms)')
        trace.append({'step': 2, 'name': 'stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': step2_result.get('rollback') if isinstance(step2_result, dict) else None, 'outputs': step2_outputs, 'result': step2_result})
    except Exception as e:
        print(f'[Pipeline 2/3] FAILED UNREAL: stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified - {e}')
        trace.append({'step': 2, 'name': 'stage_02_unreal_unreal_tools_asset_transfer_adapter_import_fbx_verified', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 2 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 3/3] START UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback')
    try:
        _step3_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'imported_paths': outputs['step2']['imported_paths'], 'destination_path': '/Game/TechConnector/Demo/TesBoi'}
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
        print(f'[Pipeline 3/3] COMPLETE UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback ({(time.perf_counter() - _step3_started) * 1000.0:.1f} ms)')
        trace.append({'step': 3, 'name': 'stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': step3_result.get('rollback') if isinstance(step3_result, dict) else None, 'outputs': step3_outputs, 'result': step3_result})
    except Exception as e:
        print(f'[Pipeline 3/3] FAILED UNREAL: stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback - {e}')
        trace.append({'step': 3, 'name': 'stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 3 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 3 stage(s) succeeded')
    return results.get('step3')
