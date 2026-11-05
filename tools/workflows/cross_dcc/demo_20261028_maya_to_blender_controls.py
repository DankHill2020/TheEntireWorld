"""Generated pipeline.
Goal: In Maya, create a rigged animated proxy and export its skeleton and weighted mesh as FBX to C:/Users/Aaron/Documents/ChatGPT/TechConnect/demo_pipelines_20261028/outputs/maya_rigged_proxy.fbx; import into Blender, clean imported skeletal FBX and build Blender rig controls from it.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback


def demo_20261028_maya_to_blender_controls(session_ports=None, require_live_preflight=True, operation_timeout_seconds=120.0):
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    _tc_pipeline_hosts = ['maya', 'blender']
    _tc_pipeline_callables = {'maya': ['maya_tools.Rigging.validation_proxy.create_rigged_proxy', 'maya_tools.Animation.anim_export.bridge_export.export_fbx'], 'blender': ['blender_tools.io.import_fbx', 'blender_tools.io.clean_imported_skeletal_fbx', 'blender_tools.Rigging.rigging_host_adapter.build_control_rig_from_import']}
    _tc_session_ports = dict(session_ports or {})
    if require_live_preflight and _tc_pipeline_hosts:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports
        _tc_session_ports = resolve_pipeline_session_ports(_tc_pipeline_hosts, session_ports=_tc_session_ports, callables_by_host=_tc_pipeline_callables, timeout_seconds=operation_timeout_seconds)
    flow_links = [{'from': 'step1', 'to': 'step2'}, {'from': 'step2', 'to': 'step3'}, {'from': 'step3', 'to': 'step4'}, {'from': 'step4', 'to': 'step5'}]
    print('[Pipeline 1/5] START MAYA: stage_01_maya_pipeline_create_rigged_proxy')
    try:
        _step1_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'name_prefix': 'AIStudio_Proxy', 'start_frame': 1, 'end_frame': 24, 'travel_distance': 100.0}
        step1_result = execute_pipeline_operation('maya', 'pipeline.create_rigged_proxy', 'maya_tools.Rigging.validation_proxy.create_rigged_proxy', _operation_params, session_port=_tc_session_ports.get('maya'), timeout_seconds=operation_timeout_seconds)
        step1_outputs = {}
        step1_outputs['maya_scene'] = step1_result.get('maya_scene', None)
        if step1_outputs['maya_scene'] is None:
            raise RuntimeError('DCC stage did not return required output: maya_scene')
        step1_outputs['mesh'] = step1_result.get('mesh', None)
        if step1_outputs['mesh'] is None:
            raise RuntimeError('DCC stage did not return required output: mesh')
        step1_outputs['root_joint'] = step1_result.get('root_joint', None)
        if step1_outputs['root_joint'] is None:
            raise RuntimeError('DCC stage did not return required output: root_joint')
        step1_outputs['joints'] = step1_result.get('joints', None)
        if step1_outputs['joints'] is None:
            raise RuntimeError('DCC stage did not return required output: joints')
        step1_outputs['frame_range'] = step1_result.get('frame_range', None)
        if step1_outputs['frame_range'] is None:
            raise RuntimeError('DCC stage did not return required output: frame_range')
        step1_outputs['selection'] = step1_result.get('selection', None)
        if step1_outputs['selection'] is None:
            raise RuntimeError('DCC stage did not return required output: selection')
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/5] COMPLETE MAYA: stage_01_maya_pipeline_create_rigged_proxy ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'stage_01_maya_pipeline_create_rigged_proxy', 'host': 'maya', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/5] FAILED MAYA: stage_01_maya_pipeline_create_rigged_proxy - {e}')
        trace.append({'step': 1, 'name': 'stage_01_maya_pipeline_create_rigged_proxy', 'host': 'maya', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 2/5] START MAYA: stage_02_maya_animation_export')
    try:
        _step2_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'export_path': 'C:/Users/Aaron/Documents/ChatGPT/TechConnect/demo_pipelines_20261028/outputs/maya_rigged_proxy.fbx', 'start_frame': 1, 'end_frame': 120, 'selected_only': True, 'nodes': outputs['step1']['selection'], 'bake_animation': True, 'use_animation_range': False}
        step2_result = execute_pipeline_operation('maya', 'animation.export', 'maya_tools.Animation.anim_export.bridge_export.export_fbx', _operation_params, session_port=_tc_session_ports.get('maya'), timeout_seconds=operation_timeout_seconds)
        step2_outputs = {}
        step2_outputs['fbx_path'] = step2_result.get('fbx_path', _operation_params.get('export_path'))
        if step2_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        outputs['step2'] = step2_outputs
        results['step2'] = step2_result
        print(f'[Pipeline 2/5] COMPLETE MAYA: stage_02_maya_animation_export ({(time.perf_counter() - _step2_started) * 1000.0:.1f} ms)')
        trace.append({'step': 2, 'name': 'stage_02_maya_animation_export', 'host': 'maya', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': step2_result.get('rollback') if isinstance(step2_result, dict) else None, 'outputs': step2_outputs, 'result': step2_result})
    except Exception as e:
        print(f'[Pipeline 2/5] FAILED MAYA: stage_02_maya_animation_export - {e}')
        trace.append({'step': 2, 'name': 'stage_02_maya_animation_export', 'host': 'maya', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 2 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 3/5] START BLENDER: stage_03_blender_io_import_fbx')
    try:
        _step3_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'filepath': outputs['step2']['fbx_path'], 'use_image_search': True}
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
        print(f'[Pipeline 3/5] COMPLETE BLENDER: stage_03_blender_io_import_fbx ({(time.perf_counter() - _step3_started) * 1000.0:.1f} ms)')
        trace.append({'step': 3, 'name': 'stage_03_blender_io_import_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': step3_result.get('rollback') if isinstance(step3_result, dict) else None, 'outputs': step3_outputs, 'result': step3_result})
    except Exception as e:
        print(f'[Pipeline 3/5] FAILED BLENDER: stage_03_blender_io_import_fbx - {e}')
        trace.append({'step': 3, 'name': 'stage_03_blender_io_import_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step3_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 3 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 4/5] START BLENDER: stage_04_blender_io_clean_imported_skeletal_fbx')
    try:
        _step4_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'objects': outputs['step3']['objects'], 'filepath': outputs['step2']['fbx_path']}
        step4_result = execute_pipeline_operation('blender', 'io.clean_imported_skeletal_fbx', 'blender_tools.io.clean_imported_skeletal_fbx', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step4_outputs = {}
        step4_outputs['fbx_path'] = step4_result.get('fbx_path', _operation_params.get('filepath'))
        if step4_outputs['fbx_path'] is None:
            raise RuntimeError('DCC stage did not return required output: fbx_path')
        step4_outputs['objects'] = step4_result.get('objects', None)
        if step4_outputs['objects'] is None:
            raise RuntimeError('DCC stage did not return required output: objects')
        step4_outputs['meshes'] = step4_result.get('meshes', None)
        if step4_outputs['meshes'] is None:
            raise RuntimeError('DCC stage did not return required output: meshes')
        step4_outputs['armatures'] = step4_result.get('armatures', None)
        if step4_outputs['armatures'] is None:
            raise RuntimeError('DCC stage did not return required output: armatures')
        outputs['step4'] = step4_outputs
        results['step4'] = step4_result
        print(f'[Pipeline 4/5] COMPLETE BLENDER: stage_04_blender_io_clean_imported_skeletal_fbx ({(time.perf_counter() - _step4_started) * 1000.0:.1f} ms)')
        trace.append({'step': 4, 'name': 'stage_04_blender_io_clean_imported_skeletal_fbx', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step4_started) * 1000.0, 3), 'rollback': step4_result.get('rollback') if isinstance(step4_result, dict) else None, 'outputs': step4_outputs, 'result': step4_result})
    except Exception as e:
        print(f'[Pipeline 4/5] FAILED BLENDER: stage_04_blender_io_clean_imported_skeletal_fbx - {e}')
        trace.append({'step': 4, 'name': 'stage_04_blender_io_clean_imported_skeletal_fbx', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step4_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 4 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 5/5] START BLENDER: stage_05_blender_rigging_build_control_rig_from_import')
    try:
        _step5_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'armatures': outputs['step4']['armatures'], 'set_t_pose': False, 'ik_fk_blend': 0.0}
        step5_result = execute_pipeline_operation('blender', 'rigging.build_control_rig_from_import', 'blender_tools.Rigging.rigging_host_adapter.build_control_rig_from_import', _operation_params, session_port=_tc_session_ports.get('blender'), timeout_seconds=operation_timeout_seconds)
        step5_outputs = {}
        step5_outputs['control_rig'] = step5_result.get('control_rig', None)
        if step5_outputs['control_rig'] is None:
            raise RuntimeError('DCC stage did not return required output: control_rig')
        step5_outputs['controls'] = step5_result.get('controls', None)
        if step5_outputs['controls'] is None:
            raise RuntimeError('DCC stage did not return required output: controls')
        outputs['step5'] = step5_outputs
        results['step5'] = step5_result
        print(f'[Pipeline 5/5] COMPLETE BLENDER: stage_05_blender_rigging_build_control_rig_from_import ({(time.perf_counter() - _step5_started) * 1000.0:.1f} ms)')
        trace.append({'step': 5, 'name': 'stage_05_blender_rigging_build_control_rig_from_import', 'host': 'blender', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step5_started) * 1000.0, 3), 'rollback': step5_result.get('rollback') if isinstance(step5_result, dict) else None, 'outputs': step5_outputs, 'result': step5_result})
    except Exception as e:
        print(f'[Pipeline 5/5] FAILED BLENDER: stage_05_blender_rigging_build_control_rig_from_import - {e}')
        trace.append({'step': 5, 'name': 'stage_05_blender_rigging_build_control_rig_from_import', 'host': 'blender', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step5_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 5 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 5 stage(s) succeeded')
    return results.get('step5')
