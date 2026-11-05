"""Opt-in synthetic benchmark stage capture; never enabled in product sessions."""
from __future__ import annotations
import json
from pathlib import Path


def enable_stage_trace(destination: Path) -> None:
    """Record benchmark prompts and raw replies without changing model calls.

    :param destination: Attempt-local JSONL artifact outside the source workspace.
    :return: None; the isolated worker exits after the attempt.
    """
    from tech_connector.services import project_edit_workflow_runner_dependencies as dependencies
    original = dependencies._query_stage
    import importlib
    query_module=importlib.import_module(original.__module__)
    original_transport=query_module.generate_llm_response
    transport_path=destination.with_name('model_transport.jsonl')
    def transport(*args,**kwargs):
        response=original_transport(*args,**kwargs)
        with transport_path.open('a',encoding='utf-8') as stream:
            stream.write(json.dumps({key:kwargs.get(key) for key in ('model','system','prompt','response_format','options')}
                | {'response':str(response)},default=str)+'\n')
        return response
    query_module.generate_llm_response=transport

    def traced(stage, *args, **kwargs):
        result = original(stage, *args, **kwargs)
        with destination.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"key": stage.key, "system": stage.system_prompt,
                "user": stage.user_prompt, "metadata": stage.metadata,
                "response": result[0], "authoring_response": getattr(result[0],"model_body",None)}, default=str) + "\n")
        return result

    dependencies._query_stage = traced
