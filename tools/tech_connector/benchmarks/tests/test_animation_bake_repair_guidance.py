"""Repair guidance must preserve the off-grid inclusive bake endpoint."""

import unittest

from tech_connector.services.repair_prompt_enforcement_service import (
    _algorithmic_repair_guidance,
)


class AnimationBakeRepairGuidanceTests(unittest.TestCase):
    def test_off_grid_endpoint_guidance_uses_final_append(self) -> None:
        guidance = _algorithmic_repair_guidance([
            "Return frames advancing by step and always including end_frame "
            "exactly once even when it is off the step grid."
        ])
        self.assertIn("append `end_frame` exactly once", guidance)
        self.assertIn("after the final append", guidance)

    def test_ordinary_step_ranges_do_not_gain_unrequested_endpoint(self) -> None:
        guidance = _algorithmic_repair_guidance([
            "Return frames in range(start_frame, end_frame, step)."
        ])
        self.assertNotIn("append `end_frame`", guidance)


if __name__ == "__main__":
    unittest.main()
