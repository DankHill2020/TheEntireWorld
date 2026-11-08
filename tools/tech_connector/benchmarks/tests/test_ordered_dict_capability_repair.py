"""Model-invented OrderedDict APIs are repaired only on proven instances."""

from tech_connector.services.project_edit_workflow_runner_attempt_finalize import (
    _repair_invalid_ordered_dict_peekitem,
)


def test_repairs_peekitem_on_proven_ordered_dict() -> None:
    source = '''from collections import OrderedDict

class Cache:
    def __init__(self):
        self.items: OrderedDict[str, int] = OrderedDict()

    def oldest(self):
        return self.items.peekitem(0)
'''
    records, notes = _repair_invalid_ordered_dict_peekitem([
        ("cache.py", "", source)
    ])
    namespace = {}
    exec(records[0][2], namespace)
    cache = namespace["Cache"]()
    cache.items["first"] = 1
    assert cache.oldest() == ("first", 1)
    assert notes


def test_does_not_rewrite_unproven_custom_peekitem() -> None:
    source = "def oldest(container):\n    return container.peekitem(0)\n"
    records, notes = _repair_invalid_ordered_dict_peekitem([
        ("custom.py", "", source)
    ])
    assert records[0][2] == source
    assert not notes
