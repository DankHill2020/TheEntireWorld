"""Plan the next development stage with the selected host and saved project evidence."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def plan_next_stage(
    api: Any,
    project_id: str,
    *,
    session_port: int | None,
) -> dict[str, Any]:
    """Plan one stage and record the graph or the reason planning failed."""
    from tech_connector.services.development_project_service import DevelopmentProjectService
    service = DevelopmentProjectService(api.project_root)
    part = service.next_part(project_id)
    if not part["ok"]:
        return part
    stage = part["stage"]
    checks = stage.get("checks") or []
    host = stage["host"]
    check_ids = [row.get("id") for row in checks]
    if host == "unreal" and stage["areas"] == ["player"] and stage.get("planning_feedback"):
        part = service.split_player_possession(project_id, stage["id"])
        stage = part["stage"]
        checks = stage["checks"]
        check_ids = [row.get("id") for row in checks]
    verified_standin = None
    if host == "unreal" and stage["areas"] == ["player"] and (
            stage.get("planning_feedback") or check_ids == ["player_base_identity"]):
        import re
        owned = set(stage.get("requirement_ids") or ())
        owned_text = " ".join(row["requirement"] for row in part["project"]["requirements"] if row["id"] in owned)
        optional = re.search(
            r"\bUse\s+([A-Za-z][A-Za-z0-9_]*)['’]s\s+[^.!?]{1,120}?\s+if\s+it\s+is\s+available",
            owned_text, re.I)
        snapshot = part["project"].get("host_sessions", {}).get("unreal") or {}
        if optional and "stand-in" in owned_text.lower() and snapshot.get("port"):
            from tech_connector.services.host_mcp_facade_service import HostMcpFacade
            facade = HostMcpFacade("unreal")
            live = next((row for row in facade.sessions().get("sessions", ())
                if row.get("ok") and row.get("port") == snapshot["port"]
                and row.get("session_id") == snapshot.get("session_id")
                and row.get("project_dir") == snapshot.get("project_dir")
                and row.get("scene") == snapshot.get("scene")), None)
            if live and (session_port is None or live["port"] == session_port):
                facade.selected_port = live["port"]
                observed = facade.run_operation("project.snapshot", timeout=10)
                inventory = observed.get("result") if observed.get("ok") else None
                if (isinstance(inventory,dict) and len(inventory.get("assets", ())) == inventory.get("asset_count")
                        and not any(optional[1].casefold() in str(row.get("name","")).casefold()
                                    for row in inventory.get("assets", ()))):
                    level = str(inventory.get("current_level") or "")
                    if re.fullmatch(r"/Game/Developers/AI_Validation/[A-Za-z0-9_]+", level):
                        verified_standin = (live, level)
                        if check_ids != ["player_base_identity"]:
                            part = service.split_player_base(project_id, stage["id"])
                            stage = part["stage"]
                            checks = stage["checks"]
                            check_ids = [row["id"] for row in checks]
    destination_name = ""
    if check_ids == ["level_destination"] and host in {"tech_connector", "unreal"}:
        import re
        owned = set(stage.get("requirement_ids") or ())
        names = [match.group(1).strip(" \"'") for row in part["project"]["requirements"]
                 if row["id"] in owned for match in re.finditer(
                     r"\b(?:named|called)\s+([A-Za-z0-9 '\"_-]{1,72}?)\s+(?:in|inside)\s+(?:a|one)\s+new\s+(?:level|map)\b",
                     row["requirement"], re.I)]
        if len(names) == 1:
            destination_name = re.sub(r"[^A-Za-z0-9_]+", "_", names[0]).strip("_")
    if check_ids == ["player_base_identity"]:
        if verified_standin is None:
            return {"ok":False,"status":"context_required","error":"Verify the isolated fallback branch in the live Unreal project."}
        from tech_connector.services.prompt.prompt_execution_context_service import _model_json
        live, level = verified_standin
        shape = {"type":"object","required":["asset_name"],"additionalProperties":False,"properties":{
            "asset_name":{"type":"string","pattern":r"^BP_[A-Za-z0-9_]+_StandIn$","maxLength":64}}}
        packet = {"title":part["project"]["title"],"part":stage["objective"],
                  "settings":api.settings,"_response_tokens":128}
        raw = _model_json("Name one new prototype character Blueprint. Return only {asset_name:string}. "
            "Use BP_<short project name>_StandIn. The controller owns the folder and exact native operations.",
            packet,timeout=int(api.settings.get("dcc_planning_timeout_seconds") or 90),response_schema=shape)
        name = raw.get("asset_name","") if isinstance(raw,dict) else ""
        if not isinstance(name,str) or len(name) > 64 or not re.fullmatch(r"BP_[A-Za-z0-9_]+_StandIn",name):
            return {"ok":False,"status":"planning_failed","error":packet.get("_model_failure") or "No valid stand-in name was generated."}
        folder = level + "_Assets"
        asset = f"{folder}/{name}"
        planned = {"ok":True,"status":"planned","graph":{
            "goal":stage["objective"],"planner":"registered_standin_base",
            "host_session_snapshot":live,"dcc_session_ports":{"unreal":int(live["port"])},
            "actions":[
                {"id":"make_standin","type":"execute_dcc","args":{"host":"unreal",
                    "operation":"blueprint.create_from_template","params":{"template":"character","asset_path":asset,"save":True}}},
                {"id":"inspect_standin","type":"query_dcc","depends_on":["make_standin"],"args":{
                    "host":"unreal","operation":"project.snapshot","params":{"directory":folder}},
                    "development_check_ids":["player_base_identity"],"expected_outcomes":[
                        {"path":"result.asset_count","equals":1},{"path":"result.assets.0.package","equals":asset}]}]}}
    elif check_ids == ["placed_player_possession"]:
        from tech_connector.services.development_project_service import plan_unreal_player_possession
        planned = plan_unreal_player_possession(part, api.settings, session_port)
    elif destination_name:
        snapshot = part["project"].get("host_sessions", {}).get(host) or {}
        if host == "unreal" and (not snapshot.get("port") or
                                 (session_port is not None and int(snapshot["port"]) != session_port)):
            return {"ok":False,"status":"session_required","error":"Recheck the isolated Unreal project session."}
        operation, params = (("editor.create_validation_world", {"name":destination_name})
                             if host == "tech_connector" else ("level.create_validation_map", {
                                 "map_path":f"/Game/Developers/AI_Validation/{destination_name}",
                                 "create_only":True,"save":True}))
        planned = {"ok": True, "status": "planned", "graph": {
            "goal": stage["objective"], "planner": "explicit_level_destination",
            "host_session_snapshot": snapshot,
            "dcc_session_ports": {host:int(snapshot["port"])} if host == "unreal" else {},
            "actions": [{"id":"create_level_destination","type":"execute_dcc",
                         "args":{"host":host,"operation":operation,"params":params}}]}}
        if host == "unreal" and stage.get("receipts"):
            map_path = params["map_path"]
            previous = stage["receipts"][-1]
            recovered_file = Path(api.project_root) / "Content" / (map_path.removeprefix("/Game/") + ".umap")
            if recovered_file.is_file() and any(
                row.get("action_id") == "create_level_destination"
                and "validation_map_ready" in row.get("error", "") and map_path in row.get("error", "")
                for row in previous.get("failures", ())
            ):
                from tech_connector.services.host_mcp_facade_service import HostMcpFacade
                current = next((row for row in HostMcpFacade(host).sessions().get("sessions", ())
                                if row.get("ok") and row.get("port") == snapshot.get("port")
                                and row.get("session_id") == snapshot.get("session_id")
                                and row.get("project_dir") == snapshot.get("project_dir")
                                and row.get("scene") == destination_name), None)
                if current:
                    planned["graph"].update(planner="verify_created_level_after_save_report",
                        host_session_snapshot=current, actions=[{
                            "id":"verify_level_destination","type":"query_dcc","args":{
                                "host":host,"operation":"project.snapshot","params":{}},
                            "development_check_ids":["level_destination"],
                            "expected_outcomes":[{"path":"result.current_level","equals":map_path}]}])
    elif stage.get("areas") == ["project"] and check_ids == ["project_context"] and host in {"tech_connector", "unreal"}:
        # The whole-game planner identified this as a read-only inventory step.
        # The host already exposes its exact inspector, so no model round-trip
        # or full catalog is needed to compile the known call.
        host = stage["host"]
        snapshot = {"host": host, "project_dir": api.project_root}
        ports = {}
        if host == "unreal":
            from tech_connector.services.host_mcp_facade_service import HostMcpFacade
            sessions = HostMcpFacade(host).sessions().get("sessions") or []
            matches = [row for row in sessions if row.get("ok") and
                       (session_port is None or int(row["port"]) == session_port)]
            if len(matches) != 1:
                return {"ok": False, "status": "session_required",
                        "error": "Select one connected Unreal session for the project inventory."}
            snapshot = dict(matches[0])
            ports = {host: int(snapshot["port"])}
        operation, identity = (("project.snapshot", "project_file") if host == "unreal"
                               else ("editor.project_snapshot", "project_root"))
        planned = {"ok": True, "status": "planned", "graph": {
            "goal": stage["objective"], "planner": "registered_project_inventory",
            "host_session_snapshot": snapshot, "dcc_session_ports": ports,
            "actions": [{"id": "project_inventory", "type": "query_dcc",
                         "args": {"host": host, "operation": operation, "params": {}},
                         "development_check_ids": ["project_context"],
                         "expected_outcomes": [{"path": f"result.{identity}", "truthy": True},
                                               {"path": "result.asset_count", "exists": True}]}]
        }}
    elif host == "tech_connector" and stage.get("areas") == ["levels"] and stage["objective"].startswith("Populate the verified level"):
        from tech_connector.services.development_project_service import plan_garden_layout
        planned = plan_garden_layout(part,api.settings,api.project_root)
    elif host == "unreal" and stage.get("areas") == ["levels"] and stage["objective"].startswith("Populate the verified level"):
        from tech_connector.services.development_project_service import plan_unreal_layout
        planned = plan_unreal_layout(part,api.settings)
    else:
        planned = api.plan_development(part["prompt"], host=stage["host"],
            session_port=session_port, stage_contract=stage, context=part.get("request_context"))
    if not planned.get("ok"):
        if planned.get("status") == "planning_failed" and planned.get("error"):
            service.note_planning_failure(project_id, stage["id"], planned["error"])
        return planned
    if [row.get("id") for row in checks] == ["level_destination"]:
        # A known one-level destination operation has a deterministic
        # independent readback. The model still chooses the name/path.
        actions = planned["graph"].get("actions") or []
        host = stage["host"]
        create_key = "editor.create_validation_world" if host == "tech_connector" else "level.create_validation_map"
        writes = [row for row in actions if row.get("type") == "execute_dcc"]
        if (len(writes) == 1 and writes[0].get("args", {}).get("operation") == create_key
                and not any(row.get("development_check_ids") for row in actions)):
            writer = writes[0]
            params = writer["args"].get("params") or {}
            if not params.get("spawn_actors"):
                if host == "tech_connector":
                    observer = ("editor.inspect_playable_world", {"level_asset_id": {
                        "from_action": writer["id"], "result_path": "level_asset_id"}},
                        [{"path": "result.level_asset_id", "truthy": True},
                         {"path": "result.entity_names", "equals": []}])
                elif params.get("create_only") is True and str(params.get("map_path") or "").startswith("/Game/"):
                    observer = ("project.snapshot", {}, [
                        {"path": "result.current_level", "equals": params["map_path"].split(".", 1)[0]}])
                else:
                    observer = None
                if observer:
                    operation, inputs, outcomes = observer
                    actions.append({"id":"verify_level_destination","type":"query_dcc","depends_on":[writer["id"]],
                                    "args":{"host":host,"operation":operation,"params":inputs},
                                    "development_check_ids":["level_destination"],"expected_outcomes":outcomes})
    try:
        planned["graph"] = service.bind_graph(project_id, part["stage"]["id"], planned["graph"])
    except ValueError as exc:
        service.note_planning_failure(project_id, stage["id"], exc)
        return {"ok":False,"status":"planning_failed","error":str(exc),"project":service.load(project_id),
                "planning_result":planned.get("planning_result")}
    return {**planned,"project":service.load(project_id),"stage_id":part["stage"]["id"]}
