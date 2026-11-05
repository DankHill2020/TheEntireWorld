"""Independent edge-case tasks kept separate from runtime implementation code."""
from __future__ import annotations
import json
from pathlib import Path
from .models import BenchmarkCase


def edge_cases() -> tuple[BenchmarkCase,...]:
    """Load versioned task prompts, initial projects and post-run independent graders."""
    path=Path(__file__).with_name('data')/'edge_cases_20261103.json'
    rows=json.loads(path.read_text(encoding='utf-8'))
    return tuple(BenchmarkCase(**{**row,'allowed_paths':tuple(row['allowed_paths'])}) for row in rows)
