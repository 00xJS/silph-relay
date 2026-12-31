"""Alerts reach the private webhook or nothing — never a relay channel.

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

import alerts  # noqa: E402

PUBLIC = {"DISCORD_WEBHOOK_URL": "https://hook/go", "DISCORD_WEBHOOK_URL_RESTOCKS": "https://hook/tcg"}


class Destination(unittest.TestCase):
    def notify(self, **env):
        """Returns (what notify returned, the URLs it posted to)."""
        with mock.patch.dict(os.environ, {**PUBLIC, **env}, clear=True), \
                mock.patch.object(alerts.net, "request", return_value=mock.Mock(ok=True)) as request, \
                redirect_stdout(StringIO()):
            sent = alerts.notify("problem")
        return sent, [call.args[0] for call in request.call_args_list]

    def test_goes_only_to_the_private_webhook(self):
        self.assertEqual(self.notify(DISCORD_WEBHOOK_URL_ALERTS="https://hook/me"), (True, ["https://hook/me"]))

    def test_without_one_nothing_is_posted(self):
        self.assertEqual(self.notify(), (False, []))

    def test_a_relay_channels_webhook_is_refused(self):
        for url in PUBLIC.values():
            self.assertEqual(self.notify(DISCORD_WEBHOOK_URL_ALERTS=url), (False, []))


if __name__ == "__main__":
    unittest.main()
