"""When a health problem is announced, including one that comes and goes.

From 2026-12-10 every post source failed in about half of all runs. Each good
run in between ended the streak, so 11 days of it never raised an alert, and
the state was committed ~600 times a day.

Run: python3 -m unittest discover -s tests
"""
import os
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import main  # noqa: E402

BAD, GOOD = ["no source answered"], []


class Streaks(unittest.TestCase):
    def play(self, runs, state=None):
        """Feed (minute, problems) runs through update_alerts.

        Returns (messages, number of state changes, final state).
        """
        state = dict(state or main.EMPTY_ALERT_STATE)
        messages, writes = [], 0
        for minute, problems in runs:
            with mock.patch.object(main, "load_alert_state", return_value=dict(state)), \
                    mock.patch.object(main.time, "time", return_value=1_000_000 + minute * 60), \
                    mock.patch.object(main, "notify", side_effect=lambda m: messages.append(m) or True), \
                    redirect_stdout(StringIO()):
                new = main.update_alerts(problems)
            if new is not None:
                state, writes = new, writes + 1
        return messages, writes, state

    def test_a_flapping_problem_is_announced_once_and_committed_rarely(self):
        messages, writes, _ = self.play((m, BAD if m % 2 else GOOD) for m in range(1, 121))
        self.assertEqual(len(messages), 1)
        self.assertIn("on and off", messages[0])
        self.assertLessEqual(writes, 25)          # was one per run: 120

    def test_a_constant_problem_is_announced_after_ten_minutes(self):
        self.assertEqual(self.play((m, BAD) for m in range(0, 10))[0], [])
        self.assertEqual(len(self.play((m, BAD) for m in range(0, 12))[0]), 1)

    def test_lone_blips_stay_quiet(self):
        runs = [(m, BAD if m in (0, 12) else GOOD) for m in range(0, 60)]
        messages, _, state = self.play(runs)
        self.assertEqual(messages, [])
        self.assertIsNone(state["since"])

    def test_recovery_is_announced_once_after_a_quiet_spell(self):
        runs = [(m, BAD) for m in range(0, 15)] + [(m, GOOD) for m in range(15, 60)]
        messages, _, state = self.play(runs)
        self.assertEqual(len(messages), 2)
        self.assertIn("cleared", messages[1])
        self.assertEqual(state, main.EMPTY_ALERT_STATE)

    def test_state_saved_before_last_bad_existed_still_works(self):
        old = {"since": 1_000_000, "last_bad": None, "alerted": None, "problems": BAD}
        _, _, state = self.play([(30, GOOD)], old)
        self.assertIsNone(state["since"])


if __name__ == "__main__":
    unittest.main()
