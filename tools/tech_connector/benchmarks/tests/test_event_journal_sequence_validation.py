"""Validate equivalent persistent event-journal representations."""

import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    validate_generated_files_against_implementation_plan,
)


class EventJournalSequenceValidationTests(unittest.TestCase):
    """Cover sequence storage without prescribing one tuple construction style."""

    @staticmethod
    def _plan(path: str) -> dict:
        return {
            "chunks": [
                {
                    "path": path,
                    "owner": "EventJournal",
                    "kind": "class",
                    "requirements": [
                        {
                            "text": "append stores a deep copy and returns a "
                            "monotonically increasing integer sequence starting at 1"
                        },
                        {"text": "Retain only the newest capacity events"},
                        {
                            "text": "clear removes events without reusing sequence "
                            "IDs"
                        },
                    ],
                    "declaration_contract": {
                        "required_methods": ["append", "since", "clear", "__len__"]
                    },
                }
            ]
        }

    @staticmethod
    def _source(stored_event: str) -> str:
        return f'''class EventJournal:
    def __init__(self, capacity):
        self.capacity = capacity
        self.events = []
        self._sequence_counter = 0

    def append(self, topic, payload):
        event = (topic, payload)
        sequence_id = self._sequence_counter + 1
        self._sequence_counter += 1
        self.events.append({stored_event})
        return sequence_id

    def since(self, sequence, topic=None):
        return tuple(event for event in self.events if event[0] > sequence)

    def clear(self):
        self.events.clear()

    def __len__(self):
        return len(self.events)
'''

    def test_accepts_sequence_plus_starred_event_tuple(self) -> None:
        path = "runtime/journal.py"
        errors = validate_generated_files_against_implementation_plan(
            self._plan(path), [(path, "", self._source("(sequence_id, *event)"))]
        )
        self.assertFalse(
            any("monotonic event identity" in error for error in errors), errors
        )

    def test_rejects_event_tuple_without_stored_sequence(self) -> None:
        path = "runtime/journal.py"
        errors = validate_generated_files_against_implementation_plan(
            self._plan(path), [(path, "", self._source("event"))]
        )
        self.assertTrue(
            any("monotonic event identity" in error for error in errors), errors
        )


if __name__ == "__main__":
    unittest.main()
