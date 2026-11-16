"""Generated pipeline.
Goal: Create a pipeline named "Test Pipe" using @maya_tools.Rigging.create_rig.create_rig_from_mapping and Add From Context using indexed project usage.

Flow edges control execution order only.
Data edges bind return/output values into downstream function arguments.
"""
import importlib
import json
import time
import traceback

def test_pipe(response):
    ok, payload = response if isinstance(response, tuple) and len(response) == 2 else (True, response)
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

def test_pipe():
    global _TC_PIPELINE_LAST_TRACE
    results = {}
    outputs = {}
    trace = []
    _TC_PIPELINE_LAST_TRACE = trace
    flow_links = [{'from': 'step1', 'to': 'step2', 'type': 'flow'}]
    print('[Pipeline 1/2] START LOCAL: create_rig_mapping')
    try:
        _step1_started = time.perf_counter()
        import importlib.util
        spec = importlib.util.spec_from_file_location('step1_mod', 'C:/depot/tools/maya_tools/Rigging/mocap/setup_hik.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = getattr(module, 'create_rig_mapping')
        create_rig_mapping = target
        step1_result = create_rig_mapping()
        step1_outputs = {}
        if not isinstance(step1_result, (tuple, list)):
            raise RuntimeError('Step 1 expected multiple outputs but returned a single value')
        body_joint_map = step1_result[0]
        step1_outputs['body_joint_map'] = body_joint_map
        face_joint_map = step1_result[1]
        step1_outputs['face_joint_map'] = face_joint_map
        outputs['step1'] = step1_outputs
        results['step1'] = step1_result
        print(f'[Pipeline 1/2] COMPLETE LOCAL: create_rig_mapping ({(time.perf_counter() - _step1_started) * 1000.0:.1f} ms)')
        trace.append({'step': 1, 'name': 'create_rig_mapping', 'host': '', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': step1_result.get('rollback') if isinstance(step1_result, dict) else None, 'outputs': step1_outputs, 'result': step1_result})
    except Exception as e:
        print(f'[Pipeline 1/2] FAILED LOCAL: create_rig_mapping - {e}')
        trace.append({'step': 1, 'name': 'create_rig_mapping', 'host': '', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step1_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 1 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline 2/2] START LOCAL: create_rig_from_mapping')
    try:
        _step2_started = time.perf_counter()
        import importlib.util
        spec = importlib.util.spec_from_file_location('step2_mod', 'C:/depot/tools/maya_tools/Rigging/create_rig.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = getattr(module, 'create_rig_from_mapping')
        create_rig_from_mapping = target
        step2_result = create_rig_from_mapping(body_joint_map=outputs['step1']['body_joint_map'], face_joint_map=outputs['step1']['face_joint_map'])
        step2_outputs = {}
        if not isinstance(step2_result, (tuple, list)):
            raise RuntimeError('Step 2 expected multiple outputs but returned a single value')
        body_joint_map = step2_result[0]
        step2_outputs['body_joint_map'] = body_joint_map
        face_joint_map = step2_result[1]
        step2_outputs['face_joint_map'] = face_joint_map
        outputs['step2'] = step2_outputs
        results['step2'] = step2_result
        print(f'[Pipeline 2/2] COMPLETE LOCAL: create_rig_from_mapping ({(time.perf_counter() - _step2_started) * 1000.0:.1f} ms)')
        trace.append({'step': 2, 'name': 'create_rig_from_mapping', 'host': '', 'ok': True, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': step2_result.get('rollback') if isinstance(step2_result, dict) else None, 'outputs': step2_outputs, 'result': step2_result})
    except Exception as e:
        print(f'[Pipeline 2/2] FAILED LOCAL: create_rig_from_mapping - {e}')
        trace.append({'step': 2, 'name': 'create_rig_from_mapping', 'host': '', 'ok': False, 'elapsed_ms': round((time.perf_counter() - _step2_started) * 1000.0, 3), 'rollback': getattr(e, 'rollback', None), 'error': str(e)})
        print(f'Step 2 failed: {e}')
        traceback.print_exc()
        raise
    print('[Pipeline] COMPLETE: 2 stage(s) succeeded')
    return results.get('step2')
