"""Controller-owned design, optional Blender previews and verified native assembly."""
from __future__ import annotations

import copy
import json
import time
import uuid
from contextvars import ContextVar
from pathlib import Path

from .asset_layout import choose_detailing, design_components, layout_parameters

_active = ContextVar("blender_asset_preview", default=None)


def _registered_writer(packet):
    for candidate in packet.get("context_candidates", ()):
        value = candidate.get("value", {})
        if not isinstance(value, dict):
            continue
        for op in value.get("internal_operations", ()):
            if op.get("key") == "modeling.build_asset":
                return True
        for stage in value.get("stages", ()):
            for group in ("workflow_operations", "typed_candidates"):
                if any(isinstance(o, dict) and o.get("key") == "modeling.build_asset" for o in stage.get(group, ())):
                    return True
    return False


def _ask(model, route, timeout, events):
    from jsonschema import Draft202012Validator, ValidationError
    from ..llm_router_service import generate_llm_response

    def ask(stage, instruction, source, schema):
        start = time.monotonic()
        prompt = json.dumps(source, ensure_ascii=False, separators=(",", ":"))
        system = instruction + " Return only JSON matching the schema."
        if route.cloud_active:
            # Even a text provider without constrained decoding sees the complete contract.
            system += "\nResponse contract\n" + json.dumps(schema, separators=(",", ":"))
        raw = generate_llm_response(
            model=model, provider_route=route, system=system,
            prompt=prompt, response_format=schema, timeout=timeout, allow_cloud_fallback=False,
            options={"temperature": 0.0, "repeat_penalty": 1.08, "num_predict": 2048,
                     "num_ctx": 8192, "num_thread": 3, "think": False})
        try:
            parsed = json.loads(raw)
            Draft202012Validator(schema).validate(parsed)
        except (ValidationError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid {stage} response from the selected model. {str(exc)[:240]}") from exc
        events.append({"stage": stage, "seconds": round(time.monotonic()-start, 3), "result": parsed})
        return copy.deepcopy(parsed)
    return ask


def _require_visible(report, params):
    if not report.get("ok") or report.get("name") != params["name"]:
        raise ValueError("The preview does not identify the proposed asset.")
    from collections import Counter
    from blender_tools.asset_assembly import _members
    expected = Counter((part["name"], key) for part, _, key in _members(params["parts"]))
    visible = set()
    for view in report.get("views", [report]):
        parts = view.get("parts", ())
        if Counter((r.get("part"), r.get("name")) for r in parts) != expected:
            raise ValueError("Rendered parts do not match the proposed design.")
        visible.update(p["name"] for p in parts if p.get("visible_pixels"))
    hidden = [name for _, name in expected if name not in visible]
    if hidden:
        raise ValueError("The studio cameras cannot see these parts: " + ", ".join(hidden))


def _light_errors(params, report):
    """Measure lost chroma on colored emitters as well as clipped highlights."""
    lights = {m["name"]: m for m in params["materials"] if m.get("emission")}
    errors = {}
    for row in (part for view in report.get("views", [report]) for part in view["parts"]):
        name = row["material"]
        if name not in lights or row["visible_pixels"] < 9 or (row.get("visibility") or 1) < .1:
            continue
        rgb = row["mean_rgb"]
        color = lights[name]["color"]
        contrast = (max(rgb) - min(rgb)) / max(.001, max(rgb))
        target = (max(color) - min(color)) / max(.001, max(color))
        clipped = max(row["bright_fraction"], row["near_white_fraction"]) - .35
        lost = min(.45, .5 * target) - contrast if max(rgb) > .8 else 0
        errors[name] = max(errors.get(name, 0), clipped, lost)
    return errors


def _exposure_error(params, report):
    return sum(_light_errors(params, report).values())


def _correct_exposure(params, report):
    errors = _light_errors(params, report)
    revised = copy.deepcopy(params)
    for mat in revised["materials"]:
        if errors.get(mat["name"], 0) > .01 and mat.get("emission", 0) > .8:
            mat["emission"] = max(.8, round(mat["emission"] * .48, 6))
    return revised


def _small_repeat_groups(design, report):
    """Find undersized round arrays relative to their measured parent face."""
    import re

    bounds = {}
    for part in report["parts"]:
        left, top, right, bottom = part["bounds_px"]
        bounds.setdefault(part["part"], []).append(min(right - left, bottom - top))
    errors = {}
    for row in design["features"]:
        if row["count"] < 2 or row["form"] not in {"disk", "sphere", "ring"}:
            continue
        if re.search(r"\b(tiny|small|narrow|miniature|slim|thin|micro)\b|\d+\s*(cm|mm|in)\b",
                     row.get("source", ""), re.I):
            continue
        parent = bounds[row["on"]][0]
        diameter = min(bounds[row["name"]])
        # Account for the pitch required by a long row. This is a readability
        # preference for unconstrained estimates, never a physical dimension.
        target = min(.13, .52 / row["count"])
        errors[row["name"]] = max(0, target - diameter / max(1, parent))
    return errors


def _retained_visibility(before, after):
    """Measure occlusion of each original feature from every useful angle."""
    retained = {}
    for view, candidate in zip(before["views"], after["views"]):
        if view["camera"]["view"] != candidate["camera"]["view"]:
            raise ValueError("Cannot compare different camera angles.")
        measured = {p["name"]: p for p in candidate["parts"]}
        for part in view["parts"]:
            if part["part"] == "Body" or part["visible_pixels"] < 25:
                continue
            name = part["name"]
            fraction = measured.get(name, {}).get("visibility") or 0
            retained[name] = min(retained.get(name, 1), fraction / part["visibility"])
    return retained


def _eye_size_specified(request):
    import re
    return bool(re.search(r"\b(?:eyes?|pupils?|irises|proportions?)\b", request, re.I))


def _eye_coverage(report):
    """Measure the smaller eye silhouette against the projected head width."""
    by_name = {row["name"]:row for row in report["parts"]}
    head = by_name["Head"]["bounds_px"]
    if not all(by_name[name]["visible_pixels"] for name in ("Eye_L", "Eye_R")):
        raise ValueError("Both eyes must be visible from the front camera.")
    return min(by_name[name]["bounds_px"][2] - by_name[name]["bounds_px"][0]
               for name in ("Eye_L","Eye_R")) / max(1, head[2]-head[0])


class AssetReview:
    def __init__(self, prompt, folder, facade, session):
        self.prompt = prompt
        self.folder = folder
        self.facade = facade
        self.session = session
        self.params = None
        self.started = False
        self.history = []
        self.tried = []
        self.blockout = None
        self.design = None
        self.error = ""
        self.kind = None
        self.style = {}
        self.figure_design = None
        self.host = "blender"
        self.port = session.get("port")
        self.figure_only = False
        self.cloud_design_route = None
        self.writer = "modeling.build_asset"
        self.reader = "modeling.inspect_asset"

    def check_session(self):
        current = self.facade.session_at(self.session["port"])
        if not current.get("ok") or any(current.get(k) != self.session.get(k)
                                        for k in ("session_id", "port", "pid", "scene")):
            raise ValueError("The Blender session or scene changed during visual planning.")

    def render(self, params):
        from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
        from .planning_progress import milestone

        issues = validate_dcc_operation_arguments("blender", "modeling.build_asset", params)
        if issues:
            raise ValueError(str(issues[0]))
        self.check_session()
        milestone("Inspecting the front, opposite side and rear of the proposal")
        output = self.folder / ("view_" + uuid.uuid4().hex + ".png")
        receipt = self.facade.run_operation("render.preview_asset_draft",
            dict(params, filepath=str(output)), approved=True, timeout=120)
        report = receipt.get("result") or {}
        if not receipt.get("ok") or not output.is_file() or output.stat().st_size < 64:
            raise ValueError("Could not measure a rendered draft. " + str(receipt.get("error"))[:480])
        views = report.get("views", [])
        if (len(views) != 3 or len({v["camera"]["view"] for v in views}) != 3
                or len({v["filepath"] for v in views}) != 3
                or any(v["name"] != params["name"] or not v["ok"] or not Path(v["filepath"]).is_file()
                       or Path(v["filepath"]).parent != self.folder for v in views)):
            raise ValueError("Three separate renders are required. Reload the Blender preview bridge.")
        self.history.append({"stage": "render", "report": report, "filepath": str(output),
                             "materials": copy.deepcopy(params["materials"])})
        self.check_session()
        _require_visible(report, params)
        return report

    def _figure(self, kind, ask, context, revise):
        from .figure_design import design_figure, figure_parameters, restyle
        from .planning_progress import milestone
        milestone("Fitting the figure, pose and color palette")
        if self.figure_design is None:
            design = design_figure(kind, self.prompt, ask, context, self.style)
        else:
            design = restyle(self.figure_design, self.style)
        params = figure_parameters(design)
        if revise and params in self.tried:
            raise ValueError("The revision repeats the rejected anatomy and style.")
        self.tried.append(params)
        self.design = design
        if self.facade is None:
            self.params = params
            return
        report = self.render(params)
        # A fresh proposal can improve facial legibility. Preserve explicit
        # proportions and locked designs across later style comparisons.
        score = _eye_coverage(report)
        style = design["style"]
        locked = (self.figure_design is not None or "eye_scale" in self.style or
                  style["eye_scale"] != 1. or _eye_size_specified(self.prompt))
        if not locked and score < .19:
            milestone("Checking a larger eye silhouette against all three views")
            revised = restyle(design, {"eye_scale":round(min(1.15, .19 / max(.01, score)), 3)})
            candidate = figure_parameters(revised)
            measured = self.render(candidate)
            improved = _eye_coverage(measured)
            retained = _retained_visibility(report, measured)
            accept = improved > score and min(retained.values(), default=1.) >= .58
            self.history.append({"stage":"face_review", "before":score, "after":improved,
                                 "retained_visibility":retained, "accepted":accept})
            self.tried.append(candidate)
            if accept:
                self.design, params, report = revised, candidate, measured
        self.params, self.best_view = params, report

    def _prop(self, ask, context, revise):
        from .planning_progress import milestone
        design = design_components(self.prompt, ask, context)
        params = layout_parameters(design)
        if self.blockout and self.blockout[0] == params:
            report = self.blockout[1]
        else:
            report = self.render(params)
            self.blockout = (params, report)
        self.design = design
        milestone("Classifying the visible surfaces for mechanical detailing")
        detailed = copy.deepcopy(design)
        sizes = _small_repeat_groups(design, report)
        for feature in detailed["features"]:
            name = feature["name"]
            feature["observed_pixels"] = {
                view["camera"]["view"]: sum(p["visible_pixels"] for p in view["parts"] if p["part"] == name)
                for view in report["views"]}
            if sizes.get(name, 0) > .005 and feature["prominence"] == "small":
                feature["prominence"] = "secondary"
        choose_detailing(self.prompt, detailed, ask)
        candidate = layout_parameters(detailed)
        if revise and any(item == candidate for item in self.tried):
            raise ValueError("The proposed revision repeats an already reviewed design.")
        self.tried.append(candidate)
        if candidate != params:
            milestone("Comparing fitted details and readability across the three views")
            measured = self.render(candidate)
            next_sizes = _small_repeat_groups(detailed, measured)
            retained = _retained_visibility(report, measured)
            better = (min(retained.values(), default=1) >= .58 and
                      sum(next_sizes.values()) <= sum(sizes.values()) + .005)
            self.history.append({"stage": "construction", "before": sizes, "after": next_sizes,
                                 "retained_visibility": retained, "accepted": better})
            if better:
                self.design, params, report = detailed, candidate, measured
        for _ in range(3):
            errors = _light_errors(params, report)
            revised = _correct_exposure(params, report)
            if revised == params:
                break
            milestone("Adjusting washed out emission and comparing a new render")
            updated = self.render(revised)
            after = _light_errors(revised, updated)
            accepted = _exposure_error(revised, updated) < _exposure_error(params, report) and all(
                after[key] <= error for key, error in errors.items())
            self.history.append({"stage": "compare", "before": errors, "after": after, "accepted": accepted})
            if not accepted:
                break
            params, report = revised, updated
        if params != self.tried[-1]:
            self.tried.append(params)
        self.best_view = report
        self.params = params

    def propose(self, packet):
        from .prompt_execution_context_service import _planning_model
        from ..llm_router_service import current_model_provider_route, resolve_llm_provider_route
        from .planning_progress import milestone
        feedback = packet.get("verification_failure")
        revise = bool(feedback and self.params)
        if not self.started or revise:
            self.started = True
            if self.figure_only:
                from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
                writer = registered_dcc_operation(self.host, self.writer)
                reader = registered_dcc_operation(self.host, self.reader)
                if not writer or not reader or (writer.inspection or {}).get("operation") != self.reader:
                    raise ValueError(f"{self.host} needs a registered figure writer and matching inspector.")
            elif not _registered_writer(packet):
                raise ValueError("A supported assembly creation tool was not discovered for this request.")
            settings = packet["settings"]
            model = _planning_model(settings)
            route = current_model_provider_route() or resolve_llm_provider_route(model, settings)
            if self.cloud_design_route is not None:
                if route != self.cloud_design_route or self.facade or self.folder or not self.figure_only:
                    raise ValueError("The approved figure provider or preview destination changed.")
            elif route.cloud_active or route.provider not in ("ollama", "llamacpp"):
                raise ValueError("Visual drafting requires a selected local model.")
            ask = _ask(model, route, int(settings.get("dcc_planning_timeout_seconds") or 180), self.history)
            milestone("Identifying the subject and its visible features")
            context = packet.get("active_requirement_sources") or {}
            if revise:
                context = dict(sources=context, previous_design=self.design, verification_failure=feedback,
                               instruction="Preserve correct features and resolve the specific review findings.")
            from .figure_design import subject_kind
            if not self.kind:
                self.kind = subject_kind(self.prompt, ask, context)
            if self.kind in ("character", "creature"):
                self._figure(self.kind, ask, context, revise)
            elif self.kind == "prop":
                if self.style or self.figure_only:
                    raise ValueError("Figure style controls require a character or creature.")
                self._prop(ask, context, revise)
            else:
                raise ValueError("This workflow needs a single prop, humanoid or four-legged creature.")
        if not self.params:
            raise ValueError(self.error or "No complete measured design is available.")
        return {"function_calls": [{"action_type": "execute_dcc", "reason": "Create the proposed editable assembly",
            "arguments": {"host":self.host, "operation":self.writer, "params":copy.deepcopy(self.params)}}],
            "steps":[{"step_id":"step_1","action":"execute","objective":"Create the proposed editable assembly",
                      "depends_on":[], "success_condition":"Verify parts, placements and shaders by independent host readback."}],
            "primary_route":"dcc_execute", "host":self.host, "intent_category":"dcc_execution",
            "goal_type":"execute", "deliverable":"action_result", "scope":"host",
            "interpreted_request": self.prompt, "mutation_requested":True, "execution_requested":True}


def matching_figure_design(params):
    """Include style provenance only when reviewing this exact compiled assembly."""
    review = _active.get()
    if review and review.kind in ("character", "creature") and review.params == params:
        return copy.deepcopy(review.design)
    return None


def figure_resolution(host, prompt):
    """Bind an explicit figure request to native creation and inspection before generic noun matching."""
    review = _active.get()
    if not review or not review.figure_only:
        return None
    if review.host != host:
        raise ValueError("The destination host changed during figure planning.")
    from ..universal_dcc_api_service import typed_operation_descriptors
    keys = {review.writer, review.reader}
    tools = [row for row in typed_operation_descriptors(host) if row["key"] in keys]
    if {row["key"] for row in tools} != keys:
        raise ValueError(f"{host} needs registered figure creation and inspection.")
    return {"schema":"tech_connector.universal_dcc_api_resolution.v1", "host":host,
            "stages":[{"request":prompt, "typed_candidates":tools}]}


def active_preview(packet, host='blender'):
    current = _active.get()
    if current is None:
        return None
    if current.host != host or (current.port is not None and
            (packet.get("_bound_dcc_ports") or {}).get(host) != current.port):
        raise ValueError("Cannot move an approved draft to another session.")
    try:
        return current.propose(packet)
    except (ValueError, RuntimeError, TimeoutError) as exc:
        current.error = str(exc)
        raise


def plan_with_previews(api, prompt, directory, port, progress, *, style=None, figure_design=None,
                       host="blender", figure_only=False, preview_session_port=None, allow_cloud_design=False):
    from ..host_mcp_facade_service import HostMcpFacade
    from ..llm_router_service import current_model_provider_route
    route = current_model_provider_route()
    # Cloud permission here covers the configured text planner only. No render, image
    # directory, or other provider inherits that permission.
    cloud_design = (allow_cloud_design is True and figure_only and directory is None
                    and preview_session_port is None and route and route.cloud_active)
    if not cloud_design and (not route or route.cloud_active or route.provider not in ("ollama", "llamacpp")):
        return {"ok": False, "status": "local_model_required",
                "error": "Select a local model before requesting draft renders."}
    folder = facade = None
    selected = {}
    if directory is not None:
        folder = Path(directory).resolve(strict=True)
        if not folder.is_dir():
            raise ValueError("Choose a local preview directory.")
        preview_port = port if host == "blender" else preview_session_port
        facade = HostMcpFacade("blender")
        if not preview_port or not facade.select_session(preview_port).get("ok"):
            raise ValueError("Select a connected Blender bridge for asset previews.")
        selected = facade.session_at(preview_port)
        if not selected.get("ok") or not selected.get("pid"):
            raise ValueError("Blender must identify its session for draft rendering.")
    elif not figure_only:
        raise ValueError("Choose a local preview directory.")
    review = AssetReview(prompt, folder, facade, selected)
    review.host, review.port, review.figure_only = host, port, figure_only
    if cloud_design:
        review.cloud_design_route = route
    if host == "tech_connector":
        review.writer, review.reader = "editor.build_figure", "editor.inspect_figure"
    elif host != "blender":
        review.writer, review.reader = "modeling.build_figure", "modeling.inspect_figure"
    from .figure_design import _style, restyle
    try:
        review.style = _style({} if style is None else style)
        if figure_design is not None:
            review.figure_design = restyle(figure_design, {})
            review.kind = review.figure_design["kind"]
    except ValueError as exc:
        return {"ok": False, "status": "invalid_figure", "error": str(exc)}
    token = _active.set(review)
    try:
        result = api.plan_development(prompt, host=host, session_port=port, progress_callback=progress)
        if result.get("ok"):
            if facade is not None:
                review.check_session()
            actions = (result.get("graph") or {}).get("actions", [])
            proposed = [a["args"]["params"] for a in actions
                        if a.get("type") == "execute_dcc" and a["args"].get("operation") == review.writer]
            allowed = {("execute_dcc", review.writer), ("query_dcc", review.reader)}
            if (not review.params or proposed != [review.params] or
                    any(a["args"].get("host") != host or
                        (a.get("type"), a["args"].get("operation")) not in allowed for a in actions)
                    or not actions or actions[-1]["type"] != "query_dcc"
                    or any(a["args"].get("params") != {"name": review.params["name"]}
                           or not a.get("expected_outcomes") for a in actions if a["type"] == "query_dcc")):
                raise ValueError("The reviewed graph does not match the proposed design and inspection.")
    except (ValueError, RuntimeError, TimeoutError) as exc:
        result = {"status": "visual_review_failed", "ok": False, "error": str(exc)}
    finally:
        _active.reset(token)
    result["visual_review"] = {"design":review.design, "history":review.history,
                               "rendered": bool(getattr(review, "best_view", None)),
                               "selected": getattr(review, "best_view", None), "error":review.error}
    return result
