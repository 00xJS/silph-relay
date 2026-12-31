"""Operational alerts, posted to a private Discord webhook for the maintainer.

They go only to DISCORD_WEBHOOK_URL_ALERTS, which should belong to a channel
nobody else can see. They used to go to the Pokémon GO channel, where every
member read them. There is deliberately no fallback to a relay channel: with
the secret unset (or set to a relay channel's webhook) an alert is only logged,
as a warning on the run. Alerts never ping anyone.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import net

WEBHOOK_ENV = "DISCORD_WEBHOOK_URL_ALERTS"
PUBLIC_WEBHOOK_ENVS = ("DISCORD_WEBHOOK_URL", "DISCORD_WEBHOOK_URL_RESTOCKS")


def notify(message, source="silph-relay"):
    """Post one alert. Returns True if Discord accepted it. Never raises."""
    url = (os.getenv(WEBHOOK_ENV) or "").strip()
    if not url:
        print(f"::warning::[alerts] {WEBHOOK_ENV} not set — not sent: {' '.join(message.split())}")
        return False
    if url in {(os.getenv(env) or "").strip() for env in PUBLIC_WEBHOOK_ENVS}:
        print(f"::warning::[alerts] {WEBHOOK_ENV} is a relay channel's webhook — not sent: "
              f"{' '.join(message.split())}")
        return False
    body = json.dumps({
        "username":         source,
        "content":          message[:1900],
        "allowed_mentions": {"parse": []},   # an ops notice never pings anyone
    }).encode("utf-8")
    try:
        r = net.request(url, "POST", {"Content-Type": "application/json"}, body, timeout=10)
        if r.ok:
            print(f"[alerts] Sent: {message}")
            return True
        print(f"[alerts] Discord answered HTTP {r.status} — not sent: {message}")
    except Exception as e:
        print(f"[alerts] Could not reach Discord: {e} — not sent: {message}")
    return False
