"""Generated pipeline.
Goal: Build a pipeline in Unreal: create a cinematic sequence from C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/sequence/TesBoi_Motion_Shot_Pipeline.json at /Game/TechConnector/Examples/Cinematics.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback

def real_20261030_tesboi_cinematic(response):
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

def real_20261030_tesboi_cinematic(session_ports=None, require_live_preflight=True, operation_timeout_seconds=120.0):
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    _tc_pipeline_hosts = ['unreal']
    _tc_pipeline_callables = {'unreal': ['unreal_tools.sequence_importer.create_cinematic_sequence_from_json']}
    _tc_session_ports = dict(session_ports or {})
    if require_live_preflight and _tc_pipeline_hosts:
        from tech_connector.game_engine.integration.pipeline_execution_preflight_service import resolve_pipeline_session_ports
        _tc_session_ports = resolve_pipeline_session_ports(_tc_pipeline_hosts, session_ports=_tc_session_ports, callables_by_host=_tc_pipeline_callables, timeout_seconds=operation_timeout_seconds)
    print('[Pipeline 1/1] START UNREAL: stage_01_unreal_create_cinematic_sequence')
    try:
        _step1_started = time.perf_counter()
        from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation
        _operation_params = {'anim_dict_path': 'C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/sequence/TesBoi_Motion_Shot_Pipeline.json', 'destination_path': '/Game/TechConnector/Examples/Cinematics', 'from_cmd': False}
        step1_result = execute_pipeline_operation('unreal', 'unreal_tools.sequence_importer.create_cinematic_sequence_from_json', 'unreal_tools.sequence_importer.create_cinematic_sequence_from_json', _operation_params, session_port=_tc_session_ports.get('unreal'), timeout_seconds=operation_timeout_seconds)
        step1_outputs = {}
        step1_outputs['sequence_path'] = step1_result.get('sequence_path', None)
        if step1_outputs['sequence_path'] is None:
            raise RuntimeError('DCC stage did not return required output: sequence_path')
        step1_outputs['status'] = step1_result.get('status', None)
        if step1_outputs['status'] is None:
            raise RuntimeError('DCC stage did not return required output: status')
        step1_outputs['ok'] = step1_result.get('ok', None)
        if step1_outputs['ok'] is None:
            raise RuntimeError('DCC stage did not return required output: ok')
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/1] COMPLETE UNREAL: stage_01_unreal_create_cinematic_sequence ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'stage_01_unreal_create_cinematic_sequence', 'host': 'unreal', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/1] FAILED UNREAL: stage_01_unreal_create_cinematic_sequence - {e}')
        trace.append({'step': 1, 'name': 'stage_01_unreal_create_cinematic_sequence', 'host': 'unreal', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 1 stage(s) succeeded')
    return results.get('step1')
