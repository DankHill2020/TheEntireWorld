"""Small validated proposals with binding failures should keep dependent calls together."""
from types import SimpleNamespace

import pytest

from tech_connector.services.prompt.planning_window_service import can_window


@pytest.mark.parametrize("host", ["unreal", "blender", "maya", "tech_connector", "houdini"])
def test_binding_failure_with_room_keeps_a_single_retry_across_providers(host):
    codec = SimpleNamespace(property_focused=False, registered_focused=False, composition_focused=False,
                            required_calls={}, total_call_limit=12, schema={"properties":{"calls":{"type":"array"}}})
    wire = {"host": host, "raw_prompt": "Create a tree. Clone it. Move the copy. Rename it. Verify the result.",
            "tools": [{"id": "t0", "operation": "create"}, {"id": "t1", "operation": "clone"}],
            "rejected_response": {"finding": "invalid dependency", "binding_draft_bytes": 384}}
    assert not can_window(codec, wire, output_tokens=2048)
    # Only a known, fully parsed response with margin can suppress partitioning.
    assert can_window(codec, wire, output_tokens=512)
    assert can_window(codec, wire, oversized=True, output_tokens=2048)
    for size in (None, True, -3, 0, 2560):
        wire["rejected_response"]["binding_draft_bytes"] = size
        assert can_window(codec, wire, output_tokens=2048)
