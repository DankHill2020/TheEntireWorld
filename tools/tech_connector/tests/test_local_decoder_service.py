"""Offline transport checks. No server, local worker or host is contacted."""
from __future__ import annotations

import copy
import io
import json
import urllib.error
import urllib.request

import pytest

from tech_connector.knowledge import search
from tech_connector.services import llama_cpp_service as llama
from tech_connector.services import llm_router_service as router
from tech_connector.services import local_decoder_service as local
from tech_connector.services import ollama_service, settings_service
from tech_connector.services.dcc_compact_planning_service import local_decoder_schema


PATTERN = r"^(?!.*[\r\n\u0000])\S(?:.*\S)?$"
CONTRACT = {"type": "object", "properties": {"name": {"type": "string", "pattern": PATTERN}},
            "required": ["name"], "additionalProperties": False}
ERROR = b'{"error":"failed to parse grammar: unknown escape at private content"}'


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(local, "_rejected", local.OrderedDict())
    monkeypatch.setattr(ollama_service, "ensure_ollama_server", lambda: (True, "ready"))
    monkeypatch.setattr(ollama_service, "resolve_ollama_model_name", lambda model: model)
    monkeypatch.setattr(ollama_service, "track_desktop_model", lambda *a: None)
    monkeypatch.setattr(settings_service, "load_settings", lambda: {})
    monkeypatch.setattr(search, "get_installed_ollama_models", lambda: ["unit"])
    monkeypatch.setattr(llama, "_windows_headroom", lambda: None)
    router.pop_last_inference_metrics()
    yield
    router.pop_last_inference_metrics()


@pytest.mark.parametrize("provider", ["llamacpp", "ollama"])
@pytest.mark.parametrize("response", [
    '{"review":{"verified":false,"verified":true}}',
    '{"args":{"rate":-12,"rate":10}}', '{"args":{"scale":1e999}}',
])
def test_ambiguous_or_nonfinite_output_cannot_be_a_verdict(provider, response):
    decoder = local.LocalDecoder(provider, "fixture", {"type":"object"})
    with pytest.raises(local.LocalReplyError, match="invalid JSON"):
        decoder.validate(response, provider=provider)


def test_projection_walks_only_schema_locations_even_for_shared_values():
    field = {"type": "string", "pattern": PATTERN}
    schema = {
        "$defs": {"const": field, "default": {"pattern": r"\S"}, "x-node": {"pattern": r"^\w+$"}},
        "type": "object", "properties": {
            "pattern": field, "default": field, "x-attribute": field, "examples": field,
            "enum": {"const": field}, "maxItems": {"type": "array", "maxItems": 2048},
            "id": {"type": "string", "pattern": "^[A-Za-z_][a-z0-9_]{0,63}$"},
            "values": {"anyOf": [{"items": field}, {"$ref": "#/$defs/const"}]},
        },
        "x-data": field, "examples": [field], "default": field,
    }
    initial = copy.deepcopy(schema)
    wire = local_decoder_schema(schema)
    assert schema == initial
    assert wire == local_decoder_schema(wire)
    assert all("pattern" not in v for v in wire["$defs"].values())
    props = wire["properties"]
    assert all(props[key] == {"type": "string"} for key in ("pattern", "default", "x-attribute", "examples"))
    assert props["enum"]["const"] == wire["default"] == wire["examples"][0] == wire["x-data"] == field
    assert props["maxItems"] == {"type": "array"}
    assert props["id"] == schema["properties"]["id"]
    assert props["values"]["anyOf"] == [{"items": {"type": "string"}}, {"$ref": "#/$defs/const"}]
    props["id"].clear()
    assert schema == initial


def test_bad_contract_fails_before_inference():
    with pytest.raises(ValueError, match="Invalid local response schema"):
        local.LocalDecoder("ollama", "unit", {"type": "object", "required": "name"})


def test_truncation_respects_the_actual_contract():
    decoder = local.LocalDecoder("ollama", "unit", CONTRACT)
    with pytest.raises(local.LocalTruncatedReplyError):
        decoder.validate("{}", reason="length")
    answer = '{"name":"finished"}'
    assert decoder.validate(answer, reason="length") == answer
    with pytest.raises(local.LocalReplyError, match="JSON"):
        decoder.validate('{"name":NaN}')


def test_recovery_stops_if_generic_json_fails_or_time_runs_out():
    attempts = []

    def reject(wire, remaining):
        attempts.append(wire)
        local.check_grammar_error(None, "failed to parse grammar: private schema")

    with pytest.raises(local.GrammarRejected) as error:
        local.LocalDecoder("ollama", "unit", CONTRACT).generate(reject, 5)
    assert "private" not in str(error.value)
    assert attempts == [local_decoder_schema(CONTRACT), "json"]
    attempts.clear()
    with pytest.raises(local.GrammarRejected):
        local.LocalDecoder("llamacpp", "unit", CONTRACT).generate(reject, .5)
    assert attempts == [local_decoder_schema(CONTRACT)]


def test_ollama_preflight_also_preserves_exclusive_alternatives():
    common = {"type": "array", "maxItems": 3}
    schema = {"properties": {"parts": common}, "required": ["parts"], "oneOf": [
        {"type": "object", "properties": {"parts": {**common, "minItems": 1}}, "required": ["parts"]},
        {"type": "object", "properties": {"parts": {"const": []}, "reason": {"type": "string"}},
         "required": ["parts", "reason"]}]}
    decoder = local.LocalDecoder("ollama", "unit", schema)
    assert decoder.wire == {"oneOf": schema["oneOf"]}
    with pytest.raises(local.LocalReplyError, match="oneOf"):
        decoder.validate('{"parts":[]}')


def test_projected_repetition_count_still_enforced_on_receipt():
    decoder = local.LocalDecoder("ollama", "unit", {"type": "array", "maxItems": 2048})
    assert decoder.wire == {"type": "array"}
    with pytest.raises(local.LocalReplyError, match="maxItems"):
        decoder.validate(json.dumps([1] * 2049))


def test_cached_rejection_is_local_scoped_and_expires(monkeypatch):
    now = [100.]
    monkeypatch.setattr(local, "time", type("Clock", (), {"monotonic": lambda: now[0]}))
    decoder = local.LocalDecoder("ollama", "unit", CONTRACT)
    attempts = []

    def submit(fmt, remaining):
        attempts.append((fmt, remaining))
        if fmt != "json":
            now[0] += 2
            local.check_grammar_error(400, "JSON schema conversion failed")
        return "{}"

    with pytest.raises(local.LocalReplyError, match="required"):
        decoder.validate(decoder.generate(submit, 12))
    assert attempts == [(local_decoder_schema(CONTRACT), 12), ("json", 10)]
    assert local.LocalDecoder("ollama", "unit", CONTRACT).wire == "json"
    assert local.LocalDecoder("llamacpp", "unit", CONTRACT).wire != "json"
    assert local.LocalDecoder("ollama", "another", CONTRACT).wire != "json"
    assert local.LocalDecoder("ollama", "unit", {"type": "object"}).wire != "json"
    now[0] += 1000
    assert local.LocalDecoder("ollama", "unit", CONTRACT).wire != "json"


@pytest.mark.parametrize("mode", ["router", "text", "progress", "early_json"])
def test_native_ollama_routes_recover_once_and_revalidate(monkeypatch, mode):
    packets = []
    replies = [ERROR, '{"name":"東京"}', '{"name":" leading"}']

    def open_fake(request, timeout):
        packets.append(json.loads(request.data))
        reply = replies.pop(0)
        if reply == ERROR:
            raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, io.BytesIO(ERROR))
        return io.BytesIO(json.dumps({"done": True, "message": {"content": reply}}).encode())

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: type("Opener", (), {"open": staticmethod(open_fake)}))

    def ask():
        if mode == "router":
            return router._query_ollama("unit", "user", "system", CONTRACT)
        if mode == "early_json":
            return search.query_ollama_json_until_complete("unit", "system", "user", response_format=CONTRACT)
        progress = (lambda _: None) if mode == "progress" else None
        return search.query_ollama_text("unit", "system", "user", response_format=CONTRACT, progress_callback=progress)

    assert json.loads(ask()) == {"name": "東京"}
    if mode == "router":
        assert router.peek_last_inference_metrics()["schema_decoder_retry_count"] == 1
    with pytest.raises(local.LocalReplyError, match="pattern"):
        ask()
    assert [p["format"] for p in packets] == [local_decoder_schema(CONTRACT), "json", "json"]
    assert packets[0]["messages"] == packets[1]["messages"] == packets[2]["messages"]


@pytest.mark.parametrize("mode", ["router", "text", "early_json"])
def test_structured_ollama_length_surfaces_as_truncation(monkeypatch, mode):
    def open_fake(*a, **kw):
        return io.BytesIO(json.dumps({"done": True, "done_reason": "length",
                                      "message": {"content": '{"part":'}}).encode())

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: type("Opener", (), {"open": staticmethod(open_fake)}))
    with pytest.raises(llama.LocalTruncatedReplyError) as error:
        if mode == "router":
            router._query_ollama("unit", "user", response_format=CONTRACT)
        elif mode == "text":
            search.query_ollama_text("unit", "system", "user", response_format=CONTRACT)
        else:
            search.query_ollama_json_until_complete("unit", "system", "user", response_format=CONTRACT)
    assert error.value.completion_reason == "length"
    assert error.value.partial_response == '{"part":'
    assert router._query_ollama("unit", "user") == '{"part":'


def test_llamacpp_retries_only_compiler_rejections(monkeypatch):
    packets = []
    status = [400, 400, 200, 200]
    errors = [b'{"error":"prompt too long"}', ERROR]
    outputs = ['{"name":"active"}', '{"name":""}']

    class FakeConnection:
        def __init__(self, host, port, timeout):
            self.status = status.pop(0)

        def request(self, method, path, data, headers):
            packets.append(json.loads(data))

        def getresponse(self):
            return self

        def read(self, limit):
            if self.status != 200:
                return errors.pop(0)
            return json.dumps({"model": "unit", "choices": [
                {"finish_reason": "stop", "message": {"content": outputs.pop(0)}}]}).encode()

        def close(self):
            pass

    monkeypatch.setattr(llama.http.client, "HTTPConnection", FakeConnection)
    with pytest.raises(RuntimeError, match="HTTP 400"):
        llama.complete("unit", "user", "", CONTRACT, {}, 20)
    assert len(packets) == 1
    answer, metrics = llama.complete("unit", "user", "", CONTRACT, {}, 20)
    assert json.loads(answer) == {"name": "active"}
    assert metrics["schema_decoder_projection"] and metrics["schema_decoder_retry_count"] == 1
    with pytest.raises(llama.LocalReplyError, match="pattern"):
        llama.complete("unit", "user", "", CONTRACT, {}, 20)
    assert packets[1]["response_format"]["json_schema"]["schema"] == local_decoder_schema(CONTRACT)
    assert packets[2]["response_format"] == packets[3]["response_format"] == {"type": "json_object"}
