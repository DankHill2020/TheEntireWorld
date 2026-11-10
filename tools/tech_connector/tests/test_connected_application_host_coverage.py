from __future__ import annotations

from tech_connector.services.capability_availability_service import build_capability_availability
from tech_connector.services.connected_account_service import connected_application_status
from tech_connector.ui.status_panel import STATUS_CARD_KEYS


EXPECTED_HOSTS = {
    "maya", "unreal", "blender", "substance_painter", "motionbuilder", "unity",
    "houdini", "3dsmax", "photoshop", "gimp", "godot",
}


class _Bridge:
    def __init__(self, port=None):
        self.port = port

    def find_port(self):
        return self.port


class _Router:
    def _host_bridge_for_operation(self, host):
        return _Bridge(7071 if host == "godot" else None)


def test_existing_status_panel_exposes_every_registered_host():
    card_ids = {key for key, _label in STATUS_CARD_KEYS}
    assert EXPECTED_HOSTS <= card_ids


def test_connected_application_dialog_includes_every_registered_host():
    rows = connected_application_status({}, _Router())
    apps = {row["id"]: row for row in rows if row["category"] == "DCC/Engine"}
    assert EXPECTED_HOSTS <= set(apps)
    assert apps["godot"]["connected"] is True
    assert apps["godot"]["mode"] == "bridge:7071"


def test_planner_availability_uses_the_same_host_coverage():
    result = build_capability_availability(status_cards={})
    assert EXPECTED_HOSTS <= set(result["hosts"])
