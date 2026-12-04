from __future__ import annotations

import pytest

from tech_connector.services.prompt.context_precedence_service import (
    context_precedence_prompt_contract,
    resolve_context_value,
)


def test_context_contract_applies_platform_wide_precedence():
    contract = context_precedence_prompt_contract(
        "Use this mapping from the open Maya UI; otherwise inspect the current scene."
    )

    assert "supplied arguments have first priority" in contract
    assert "active open UI" in contract
    assert "use safe auto-detection" in contract
    assert "Never silently replace user-authored UI state" in contract
    assert "ask the user" in contract


def test_context_resolver_prefers_explicit_then_ui_then_live_state():
    explicit, explicit_source = resolve_context_value(
        explicit_value={"joint": "explicit"},
        active_ui_provider=lambda: {"joint": "ui"},
        live_state_provider=lambda: {"joint": "detected"},
    )
    assert (explicit, explicit_source) == ({"joint": "explicit"}, "explicit")

    ui, ui_source = resolve_context_value(
        active_ui_provider=lambda: {"joint": "ui"},
        live_state_provider=lambda: {"joint": "detected"},
    )
    assert (ui, ui_source) == ({"joint": "ui"}, "active_ui")

    detected, detected_source = resolve_context_value(
        active_ui_provider=lambda: None,
        live_state_provider=lambda: {"joint": "detected"},
    )
    assert (detected, detected_source) == (
        {"joint": "detected"},
        "live_state",
    )


def test_context_resolver_does_not_replace_invalid_ui_state():
    with pytest.raises(ValueError, match="active ui.*Select the missing context"):
        resolve_context_value(
            active_ui_provider=lambda: {},
            live_state_provider=lambda: {"joint": "detected"},
            validator=bool,
            context_label="HIK mapping",
        )
