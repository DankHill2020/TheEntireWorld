"""TTL expiry validation checks current-minus-stored time direction."""

import ast

from tech_connector.services.implementation_plan_quality_part_04 import (
    _reversed_injected_clock_age,
)


def _method(source: str) -> ast.FunctionDef:
    return ast.parse(source).body[0]


def test_reversed_timestamp_minus_clock_is_rejected() -> None:
    method = _method(
        "def get(self, key):\n"
        "    value, timestamp = self.items[key]\n"
        "    age = timestamp - self.clock()\n"
        "    return age\n"
    )

    assert _reversed_injected_clock_age(method)


def test_reversed_timestamp_minus_private_injected_clock_is_rejected() -> None:
    method = _method(
        "def get(self, key):\n"
        "    value, timestamp = self.items[key]\n"
        "    age = timestamp - self._clock()\n"
        "    return age\n"
    )

    assert _reversed_injected_clock_age(
        method,
        clock_attributes={"clock", "_clock"},
    )


def test_current_minus_timestamp_is_accepted() -> None:
    method = _method(
        "def get(self, key):\n"
        "    current = self.clock()\n"
        "    value, timestamp = self.items[key]\n"
        "    age = current - timestamp\n"
        "    return age\n"
    )

    assert not _reversed_injected_clock_age(method)
