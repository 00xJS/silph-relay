"""FxTwitter's two timelines: what is asked next, and what may be relayed.

From 2026-12-10 21:52 UTC the plain timeline answered HTTP 500 on and off for
every account, while "with replies" kept answering. That second timeline also
carries strangers' posts, from the conversations the account replied in; they
must never reach Discord. These tests script the answers, no network.

Run: python3 -m unittest discover -s tests
"""
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import fetcher  # noqa: E402
import net  # noqa: E402

ACCOUNT = {"handle": "LeekDuck", "user_id": "42", "display": "@LeekDuck", "webhook_env": "X"}
ME = {"id": "42", "screen_name": "LeekDuck"}
STRANGER = {"id": "7", "screen_name": "someone"}


def status(num, author=ME, **extra):
    return {"id": str(num), "url": f"https://x.com/{author['screen_name']}/status/{num}",
            "text": f"post {num}", "author": author, "created_timestamp": time.time(), **extra}


def answer(code, results=()):
    return net.Response(code, {}, json.dumps({"code": code, "results": list(results)}).encode())


class FxTimelines(unittest.TestCase):
    def fetch(self, *answers, seen=()):
        """Run one fetch against scripted answers; returns (result, urls asked)."""
        with mock.patch.object(net, "request", side_effect=list(answers)) as req, \
                redirect_stdout(StringIO()):
            result = fetcher.fetch_account_fx(ACCOUNT, set(seen))
        return result, [c.args[0] for c in req.call_args_list]

    def ids(self, result):
        return [fetcher.status_num(p["id"]) for p in result[0]]

    def test_plain_timeline_is_enough_when_it_answers(self):
        result, urls = self.fetch(answer(200, [status(1)]))
        self.assertEqual(self.ids(result), ["1"])
        self.assertEqual(len(urls), 1)
        self.assertNotIn("with_replies", urls[0])

    def test_a_500_falls_through_to_with_replies(self):
        result, urls = self.fetch(answer(500), answer(200, [status(1)]))
        self.assertEqual(self.ids(result), ["1"])
        self.assertTrue(urls[1].endswith("/statuses?with_replies=1"))

    def test_strangers_are_neither_relayed_nor_marked_seen(self):
        result, _ = self.fetch(answer(500), answer(200, [
            status(1),
            status(2, STRANGER),                                          # what it replied to
            status(3, STRANGER, replying_to={"screen_name": "LeekDuck"}),  # a reply to it
            {"id": "4", "text": "no author", "created_timestamp": time.time()},
        ]))
        self.assertEqual(self.ids(result), ["1"])
        self.assertEqual(result[1], set())

    def test_reposts_and_threads_are_kept_replies_to_others_are_not(self):
        result, _ = self.fetch(answer(500), answer(200, [
            status(5, STRANGER, reposted_by=ME),
            status(4, STRANGER, reposted_by=STRANGER),
            status(3, replying_to={"screen_name": "leekduck"}),
            status(2, replying_to={"screen_name": "someone"}),
        ]))
        self.assertEqual(self.ids(result), ["5", "3"])
        self.assertEqual(result[1], set())

    def test_already_relayed_posts_do_not_repeat_across_timelines(self):
        result, _ = self.fetch(answer(500), answer(200, [status(1), status(2)]), seen=["1"])
        self.assertEqual(self.ids(result), ["2"])

    def test_only_strangers_counts_as_no_answer(self):
        result, _ = self.fetch(answer(500), answer(200, [status(2, STRANGER)]))
        self.assertIsNone(result)

    def test_rate_limit_or_dead_connection_is_not_asked_twice(self):
        for first in (answer(429), OSError("timed out")):
            result, urls = self.fetch(first, answer(200, [status(1)]))
            self.assertIsNone(result)
            self.assertEqual(len(urls), 1)

    def test_both_failing_reaches_nitter(self):
        with mock.patch.object(net, "request", side_effect=[answer(500), answer(500)]), \
                mock.patch.object(fetcher, "fetch_account_nitter",
                                  return_value=([], set(), "nitter.example")), \
                mock.patch.object(fetcher, "_fx_down", set()), \
                mock.patch.object(fetcher, "FEED_SOURCE", "auto"), redirect_stdout(StringIO()):
            self.assertEqual(fetcher.fetch_account(ACCOUNT, set())[2], "nitter.example")


if __name__ == "__main__":
    unittest.main()
