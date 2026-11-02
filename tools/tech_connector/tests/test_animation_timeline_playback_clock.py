"""Regression checks for presentation-paced animation playback."""

import unittest

from tech_connector.ui.game_engine.animation_timeline import playback_tick_for_deadline


class AnimationTimelinePlaybackClockTests(unittest.TestCase):
    def test_24_fps_cannot_reach_frame_72_before_three_seconds(self):
        index = 0
        deadline = 1.0 / 24.0
        for tick in range(47):
            now = (tick + 1) / 24.0
            index, deadline, advanced = playback_tick_for_deadline(
                index, now, deadline, 24.0, 250
            )
            self.assertTrue(advanced)
        self.assertEqual(index, 47)
        self.assertLess(47 / 24.0, 2.0)

        for tick in range(47, 72):
            now = (tick + 1) / 24.0
            index, deadline, advanced = playback_tick_for_deadline(
                index, now, deadline, 24.0, 250
            )
            self.assertTrue(advanced)
        self.assertEqual(index, 72)
        self.assertAlmostEqual(deadline, 73 / 24.0, places=6)

    def test_late_ui_callback_advances_only_one_frame(self):
        index, deadline, advanced = playback_tick_for_deadline(
            10,
            now_seconds=2.0,
            deadline_seconds=1.0 / 24.0,
            fps=24.0,
            frame_count=250,
        )
        self.assertTrue(advanced)
        self.assertEqual(index, 11)
        self.assertAlmostEqual(deadline, 2.0 + 1.0 / 24.0, places=6)

    def test_early_timer_callback_does_not_advance(self):
        index, deadline, advanced = playback_tick_for_deadline(
            10,
            now_seconds=0.02,
            deadline_seconds=1.0 / 24.0,
            fps=24.0,
            frame_count=250,
        )
        self.assertFalse(advanced)
        self.assertEqual(index, 10)
        self.assertAlmostEqual(deadline, 1.0 / 24.0, places=6)


if __name__ == "__main__":
    unittest.main()
