"""The publish step against a GitHub that cannot be reached.

2026-12-18..20: runners could not connect to github.com:443. A refused
connection failed the publish on its first fetch, a hung one ran out the
job's timeout, and a push lost to the network was logged as "Remote moved".
These tests script git's answers and check what the publish does with them.

Run: python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import commit_data  # noqa: E402

OK = commit_data.GitResult(0, "", "")
DIRTY = commit_data.GitResult(1, "", "")       # `diff --cached --quiet`: something is staged
REFUSED = commit_data.GitResult(128, "", "fatal: unable to access 'https://github.com/x/y/': "
                                         "Failed to connect to github.com port 443 after 3 ms")
RACED = commit_data.GitResult(1, "", " ! [rejected]        HEAD -> main (fetch first)\n"
                                     "error: failed to push some refs")


class Clock:
    """time.monotonic and time.sleep, without the waiting."""
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Publish(unittest.TestCase):
    def run_publish(self, fetches, pushes, staged=None, delta_json='{"seen": ["1"]}'):
        """Run main() with scripted answers; the last answer of each list repeats."""
        calls = {"fetch": 0, "push": 0, "diff": 0}
        script = {"fetch": fetches, "push": pushes, "diff": staged or [DIRTY]}

        def fake_git(*args, check=True, timeout=None):
            verb = next((a for a in args if a in script), None)
            if verb is None:
                return OK
            answers = script[verb]
            r = answers[min(calls[verb], len(answers) - 1)]
            calls[verb] += 1
            return r

        clock = Clock()
        with tempfile.TemporaryDirectory() as d:
            delta = Path(d) / "delta.json"
            delta.write_text(delta_json)
            out = StringIO()
            with mock.patch.object(commit_data, "DELTA_FILE", delta), \
                 mock.patch.object(commit_data, "git", fake_git), \
                 mock.patch.object(commit_data, "apply_delta", lambda delta: None), \
                 mock.patch.object(commit_data.time, "monotonic", clock.monotonic), \
                 mock.patch.object(commit_data.time, "sleep", clock.sleep), \
                 redirect_stdout(out):
                code = commit_data.main()
        return code, out.getvalue(), calls, clock.now

    def test_fetch_is_retried_until_github_answers(self):
        code, out, calls, _ = self.run_publish([REFUSED, REFUSED, OK], [OK])
        self.assertEqual(code, 0)
        self.assertEqual(calls["fetch"], 3)
        self.assertIn("Cannot reach GitHub", out)
        self.assertIn("Published", out)

    def test_network_push_failure_is_not_called_a_race(self):
        code, out, calls, _ = self.run_publish([OK], [REFUSED, OK])
        self.assertEqual(code, 0)
        self.assertEqual(calls["push"], 2)
        self.assertIn("Push did not reach GitHub", out)
        self.assertNotIn("Remote moved", out)

    def test_lost_race_is_still_retried_on_fresh_main(self):
        code, out, calls, _ = self.run_publish([OK], [RACED, OK])
        self.assertEqual(code, 0)
        self.assertEqual(calls["fetch"], 2)
        self.assertIn("Remote moved (attempt 1/", out)

    def test_push_that_landed_despite_the_error_is_not_pushed_twice(self):
        code, out, calls, _ = self.run_publish([OK], [REFUSED], staged=[DIRTY, OK])
        self.assertEqual(code, 0)
        self.assertEqual(calls["push"], 1)
        self.assertIn("Already published", out)

    def test_gives_up_inside_the_budget_when_github_stays_down(self):
        code, out, _, elapsed = self.run_publish([REFUSED], [OK])
        self.assertEqual(code, 1)
        self.assertLessEqual(elapsed, commit_data.PUBLISH_BUDGET_SECONDS)
        self.assertIn("NOT published", out)

    def test_giving_up_is_only_a_warning_when_the_run_posted_nothing(self):
        quiet = '{"seen": [], "deliveries": [], "log": [], "alerts": {"streak": 1}}'
        code, out, _, elapsed = self.run_publish([REFUSED], [OK], delta_json=quiet)
        self.assertEqual(code, 0)
        self.assertLessEqual(elapsed, commit_data.PUBLISH_BUDGET_SECONDS)
        self.assertIn("::warning", out)
        self.assertNotIn("ERROR", out)

    def test_a_delivered_post_left_unrecorded_still_fails_when_the_push_never_lands(self):
        code, out, _, _ = self.run_publish([OK], [REFUSED])
        self.assertEqual(code, 1)
        self.assertIn("NOT published", out)

    def test_endless_races_still_stop(self):
        code, out, calls, _ = self.run_publish([OK], [RACED])
        self.assertEqual(code, 1)
        self.assertEqual(calls["push"], commit_data.MAX_ATTEMPTS)


class GitTimeout(unittest.TestCase):
    def test_a_hung_git_command_is_killed(self):
        started = time.monotonic()
        r = commit_data.git("-c", "alias.hang=!sleep 30", "hang", check=False, timeout=1)
        self.assertEqual(r.returncode, 124)
        self.assertIn("timed out", r.stderr)
        self.assertLess(time.monotonic() - started, 15)


if __name__ == "__main__":
    unittest.main()
