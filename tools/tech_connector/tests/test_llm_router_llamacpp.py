"""Route llama.cpp through the existing local queue without live model downloads."""
import json

import pytest

from tech_connector.services import llama_cpp_service as transport
from tech_connector.services import llm_router_service as router
from tech_connector.services.llm_request_queue_service import llm_queue_lane_options
from tech_connector.services.prompt import freeform_behavior_service as behavior


@pytest.fixture
def endpoint(monkeypatch):
    class Server:
        status = 200
        closed = False
        answer = {"model": "unit", "choices": [
            {"finish_reason": "stop", "message": {"content": '{"count":3}'}}],
            "usage": {"completion_tokens": 6}}
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 8091)
            Server.timeout = timeout
        def request(self, method, url, data, headers):
            assert (method, url) == ("POST", "/v1/chat/completions")
            assert "Authorization" not in headers
            Server.packet = json.loads(data)
        def getresponse(self):
            return self
        def read(self, limit):
            return json.dumps(self.answer).encode()
        def close(self):
            Server.closed = True

    from tech_connector.services import settings_service
    monkeypatch.setattr(settings_service, "load_settings", lambda: {"general_model": "openai:test"})
    monkeypatch.setattr(transport.http.client, "HTTPConnection", Server)
    monkeypatch.setattr(router, "_query_ollama", lambda *a, **k: pytest.fail("unintended Ollama call"))
    monkeypatch.setattr(router, "_query_openai", lambda *a, **k: pytest.fail("unintended cloud call"))
    return Server


SCHEMA = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}


def test_local_transport_and_queue(endpoint):
    route = router.resolve_llm_provider_route("llamacpp:unit", {"local_only": True})
    assert not route.cloud_active and route.provider == "llamacpp"
    assert llm_queue_lane_options({}, route.provider)["concurrency"] == 1
    answer = behavior._local("llamacpp:unit", "system text", {"question": "count"}, schema=SCHEMA)
    assert json.loads(answer) == {"count": 3}
    assert endpoint.packet["response_format"]["json_schema"]["schema"] == SCHEMA
    assert endpoint.packet["messages"][0]["content"] == "system text"
    assert endpoint.packet["max_tokens"] == 1100
    assert endpoint.closed
    assert router.pop_last_inference_metrics()["eval_count"] == 6


def test_grammar_compiler_gets_branches_only_for_redundant_constraints(endpoint):
    field = {"type": "array", "maxItems": 5}
    schema = {"required": ["events"], "properties": {"events": field}, "oneOf": [
        {"type": "object", "required": ["events"],
         "properties": {"events": {**field, "items": {"type": "integer"}, "minItems": 1}}},
        {"type": "object", "required": ["events", "reason"],
         "properties": {"events": {"const": []}, "reason": {"type": "string"}}},
    ]}
    initial = json.dumps(schema)
    endpoint.answer["choices"][0]["message"]["content"] = '{"events":[2]}'
    transport.complete("unit", "plan", "", schema, {}, 15)
    sent = endpoint.packet["response_format"]["json_schema"]["schema"]
    assert sent == {"oneOf": schema["oneOf"]}
    assert json.dumps(schema) == initial
    endpoint.answer["choices"][0]["message"]["content"] = '{"events":["oops"]}'
    with pytest.raises(RuntimeError, match="schema"):
        transport.complete("unit", "plan", "", schema, {}, 15)

    # A top-level bound may be stronger than its branches. Never drop it.
    field["maxItems"] = 2
    assert transport._decoder_contract(schema) is schema
    field["maxItems"] = 5
    schema["oneOf"][1]["required"].remove("events")
    assert transport._decoder_contract(schema) is schema


def test_structured_call(endpoint):
    assert json.loads(router.query_structured_llm_until_complete(
        model="llamacpp:unit", system_prompt="test", user_prompt="request",
        response_format=SCHEMA, num_ctx=4096, timeout=15, temperature=0,
    )) == {"count": 3}
    assert endpoint.timeout <= 15


@pytest.mark.parametrize("failure", ["redirect", "wrong_model", "truncated", "schema", "empty", "invalid"])
def test_transport_rejects_invalid_response(endpoint, failure):
    if failure == "redirect":
        endpoint.status = 307
    elif failure == "wrong_model":
        endpoint.answer["model"] = "someone_else"
    elif failure == "truncated":
        endpoint.answer["choices"][0]["finish_reason"] = "length"
    else:
        endpoint.answer["choices"][0]["message"]["content"] = {
            "schema": '{"count":"3"}', "empty": " ", "invalid": "{"
        }[failure]
    with pytest.raises(RuntimeError):
        router.generate_llm_response("llamacpp:unit", "test", response_format=SCHEMA)
    assert endpoint.closed


def test_schema_mismatch_reports_failed_constraint_without_payload(endpoint):
    schema = {"type":"object", "properties":{"steps":{"type":"array",
              "items":{"type":"string","maxLength":4}}}}
    endpoint.answer["choices"][0]["message"]["content"] = '{"steps":["private"]}'
    with pytest.raises(transport.LocalReplyError) as info:
        transport.complete("unit", "plan", "", schema, {}, 15)
    assert "maxLength at $.steps[0] (limit 4, received 7)" in str(info.value)
    assert "private" not in str(info.value)
    schema = {"type":"object","additionalProperties":{"type":"integer"}}
    with pytest.raises(transport.LocalReplyError) as info:
        transport.complete("unit", "plan", "", schema, {}, 15)
    assert "type at $[field]" in str(info.value)
    assert "steps" not in str(info.value)


def test_empty_alias():
    with pytest.raises(ValueError):
        router.resolve_llm_provider_route("llamacpp:", {"general_model": "unit"})


def test_only_model_content_errors_can_be_discarded_for_an_optional_review(endpoint):
    endpoint.answer["choices"][0]["finish_reason"] = "length"
    with pytest.raises(transport.LocalReplyError):
        router.generate_llm_response("llamacpp:unit", "test", response_format=SCHEMA)
    endpoint.answer["model"] = "unexpected"
    with pytest.raises(RuntimeError) as error:
        router.generate_llm_response("llamacpp:unit", "test", response_format=SCHEMA)
    assert not isinstance(error.value, transport.LocalReplyError)
    assert endpoint.closed
