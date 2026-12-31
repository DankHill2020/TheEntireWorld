"""Process-only ablation of known whole-solution compilers for honest coding evals."""
from __future__ import annotations
import importlib,sys
from contextlib import contextmanager
from typing import Any,Iterator

_NAMES={
    '_repair_image_cache_contract','_repair_command_result_envelope_contract',
    '_repair_priority_job_queue_contract','_repair_explicit_path_policy_semantics',
    '_repair_explicit_cross_file_delegation','_repair_asset_operation_pipeline_contract',
    '_repair_host_result_contracts','_repair_recursive_mapping_contracts',
    '_repair_dependency_execution_batches','_repair_json_merge_patch_contract',
    '_repair_backoff_tracker_contract','_repair_event_journal_contract',
    '_repair_envelope_codec_contract','_repair_handoff_manifest_contract',
}


@contextmanager
def disabled_solution_compilers() -> Iterator[list[str]]:
    """Disable source synthesis only; preserve verifiers and ordinary source validation."""
    modules = [importlib.import_module('tech_connector.services.' + name) for name in (
        'project_edit.repair.contracts',
        'project_edit.repair.delegation',
        'project_edit.repair.hosts',
        'project_edit_workflow_runtime_repair',
        'record_contract_service',
    )]
    originals={name:getattr(module,name) for module in modules for name in _NAMES if hasattr(module,name)}
    originals['compile_record_contract']=modules[-1].compile_record_contract
    def unchanged(files: list, *_args: Any, **_kwargs: Any) -> tuple[list,list]:
        return list(files),[]
    def unchanged_record(source: str, *_args: Any, **_kwargs: Any) -> tuple[str,list]:
        return source,[]
    replacements={name:unchanged_record if name=='compile_record_contract' else unchanged for name in originals}
    def loaded_services():
        return [module for name,module in list(sys.modules.items()) if name.startswith('tech_connector.services.') and module is not None]
    for module in loaded_services():
        for name,original in originals.items():
            if vars(module).get(name) is original:setattr(module,name,replacements[name])
    try:yield sorted(originals)
    finally:
        # Also restore aliases imported while the context was active.
        for module in loaded_services():
            for name,original in originals.items():
                if vars(module).get(name) is replacements[name]:setattr(module,name,original)
