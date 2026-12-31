"""Compatibility shim for the canonical reasoning service module.

The implementation lives in ``tech_connector.services.reasoning.request_frame_service``.
Keep this root import path for older callers while avoiding duplicate logic.
"""

from tech_connector.services.reasoning.request_frame_service import (
    Any as Any, RequestFrame as RequestFrame, analyze_request_frame as analyze_request_frame,
    annotations as annotations, asdict as asdict, dataclass as dataclass, field as field,
    re as re,
)
