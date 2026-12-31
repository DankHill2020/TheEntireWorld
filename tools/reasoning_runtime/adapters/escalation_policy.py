"""Compatibility exports for model escalation contracts.

The canonical implementation lives in ``reasoning_runtime.models``.
"""

from reasoning_runtime.models.escalation import (
    ABC as ABC, Any as Any, EscalationDecision as EscalationDecision,
    EscalationPolicy as EscalationPolicy, ModelTier as ModelTier,
    ModelTierEscalationPolicy as ModelTierEscalationPolicy, annotations as annotations,
    dataclass as dataclass, field as field,
)
