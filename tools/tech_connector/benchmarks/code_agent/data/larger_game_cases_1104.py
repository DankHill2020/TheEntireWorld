"""Frozen larger game-development and cleanup benchmark tasks."""
import json
from pathlib import Path
from ..models import BenchmarkCase

def larger_game_cases():
    """Load immutable prompts, seed projects and independent graders."""
    rows=json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
    return tuple(BenchmarkCase(**{**row,'allowed_paths':tuple(row['allowed_paths'])}) for row in rows)
