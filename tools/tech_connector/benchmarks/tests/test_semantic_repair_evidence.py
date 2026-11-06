"""Semantic-review findings remain valid focused-repair evidence."""

from tech_connector.services.project_edit_workflow_part_06 import (
    _is_independently_grounded_semantic_finding,
)
from tech_connector.services.project_edit_workflow_runner_attempt_synthesize import (
    _semantic_review_finding_is_contradicted_by_source,
)


def test_prefixed_semantic_finding_is_recognized() -> None:
    finding = (
        "[owner:ImageCache.__init__] [repair-scope:callable] "
        "Final requirement review [implementation] cache.py:ImageCache.__init__: "
        "unmet R2 'reject capacities below one'."
    )

    assert _is_independently_grounded_semantic_finding(finding)


def test_validation_semantic_finding_is_recognized() -> None:
    assert _is_independently_grounded_semantic_finding(
        "Final requirement review [validation] "
        "cache.py:ImageCache.__init__: unmet R2 capacity rejection."
    )


def test_static_or_unowned_prose_is_not_semantic_review_evidence() -> None:
    assert not _is_independently_grounded_semantic_finding(
        "cache.py:ImageCache.__init__: capacity validation is missing"
    )
    assert not _is_independently_grounded_semantic_finding(
        "[owner:ImageCache] Reviewer commentary without a protocol finding"
    )


def test_lazy_expiry_cleanup_in_len_disproves_remove_cleanup_review() -> None:
    source = '''class ImageCache:
    def __len__(self):
        now = self.clock()
        expired = [key for key, (_, timestamp) in self.items.items()
                   if now - timestamp >= self.ttl_seconds]
        for key in expired:
            del self.items[key]
        return len(self.items)
'''
    finding = (
        "Final requirement review [validation] cache.py:ImageCache.__len__: "
        "unmet R4 'expire entries lazily when age is at least ttl_seconds'. "
        "Evidence: __len__ deletes expired keys. Smallest repair: Remove "
        "expired-key deletion from __len__; rely solely on get and put."
    )

    assert _semantic_review_finding_is_contradicted_by_source(
        finding,
        [("cache.py", source, source)],
    )
