"""Publish this run's data changes, safely, even when another run raced us.

Why this exists: the data files are append-only logs that two runs can touch
at once. Rebasing a local commit onto a moved origin/main produced hard
conflicts and failed the whole job — which left seen_ids unpublished, so the
next run re-posted the same tweets and failed the same way.

This never rebases. Each attempt starts from a freshly fetched origin/main and
re-applies the run's delta on top, so a concurrent push costs a retry, not a
conflict. Nothing here can lose records: the delta is re-applied in full and
the save_* helpers de-duplicate.

GitHub being unreachable is expected too (2026-12-18..20: runners could not
connect to github.com:443, or the connection hung until the job's timeout).
Every git call has its own timeout, a fetch or push that fails for any reason
other than a moved remote is retried, and the whole publish gives up after
PUBLISH_BUDGET_SECONDS so the job ends by itself instead of holding the
concurrency group until GitHub cancels it. Giving up fails the run only when
it leaves a delivered post unrecorded (the next run would relay it again);
a run that posted nothing ends green with a warning — there is nothing to
duplicate, and a red run per GitHub blip is noise.
"""
import json
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))

from tracker import (DELTA_FILE, load_seen_ids, save_seen_ids,
                     load_deliveries, save_deliveries,
                     load_recent_posts, save_recent_posts, save_alert_state)

MAX_ATTEMPTS = 6            # pushes lost to a concurrent run before giving up
GIT_TIMEOUT = 20            # seconds for any one git command
# Everything here must end well inside the job's timeout-minutes (pipeline.yml),
# after the bot step has already used up to about a minute of it.
PUBLISH_BUDGET_SECONDS = float(os.getenv("PUBLISH_BUDGET_SECONDS") or 90)
# git's own guard against a connection that is open but dead.
NET_OPTS = ("-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=10")
# What git says when the push lost a race, as opposed to not reaching GitHub.
RACE_MARKERS = ("non-fast-forward", "fetch first", "[rejected]", "cannot lock ref")
DATA_FILES = ["data/seen_ids.json", "data/deliveries.json", "data/recent_posts.json", "data/alerts.json"]


class GitResult:
    def __init__(self, returncode, stdout, stderr):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def git(*args, check=True, timeout=GIT_TIMEOUT):
    # Its own process group: on a timeout git's helper (git-remote-https) must
    # die too, or it keeps the pipes open and the hang simply moves here.
    group = {"start_new_session": True} if os.name == "posix" else {}
    p = subprocess.Popen(("git",) + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, **group)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if group:
                os.killpg(p.pid, signal.SIGKILL)
            else:
                p.kill()
        except OSError:
            pass
        try:
            p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        out, err, code = "", f"timed out after {timeout}s", 124
    else:
        code = p.returncode
    if check and code != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{err.strip()}")
    return GitResult(code, out, err)


def last_line(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else "no output"


def records_posts(delta):
    """Does this delta hold anything whose loss could repeat or drop a post?"""
    return any(delta.get(k) for k in ("seen", "deliveries", "log"))


def apply_delta(delta):
    """Union the run's additions into whatever is currently on disk."""
    if delta.get("seen"):
        save_seen_ids(load_seen_ids() | set(delta["seen"]))
    if delta.get("deliveries"):
        save_deliveries(load_deliveries() + [(str(a), int(b)) for a, b in delta["deliveries"]])
    if delta.get("log"):
        save_recent_posts(load_recent_posts() + delta["log"])
    if delta.get("alerts") is not None:
        save_alert_state(delta["alerts"])   # whole-state, last writer wins


def main():
    if not DELTA_FILE.exists():
        print("[commit] No delta from this run — nothing to publish")
        return 0

    try:
        delta = json.loads(DELTA_FILE.read_text())
    except Exception as e:
        print(f"[commit] Delta unreadable ({e}) — nothing to publish")
        return 0

    deadline = time.monotonic() + PUBLISH_BUDGET_SECONDS
    races = unreachable = 0

    def wait(seconds, why):
        """Sleep before the next attempt; False when the time budget is spent."""
        if time.monotonic() + seconds + GIT_TIMEOUT > deadline:
            gave_up = f"gave up after {PUBLISH_BUDGET_SECONDS:.0f}s — {why}"
            if records_posts(delta):
                print(f"[commit] ERROR: {gave_up}. "
                      f"This run's records are NOT published; the next run may post them again.")
            else:
                # `::warning::` puts it on the run's summary page
                print(f"::warning title=Data not published::{gave_up}. The run posted nothing, "
                      f"so no post can repeat; only its alert state was dropped.")
                print("[commit] Nothing lost — not failing the run")
            return False
        time.sleep(seconds)
        return True

    while True:
        # Start from the current remote every time, then re-apply our delta —
        # this is what makes a concurrent push harmless.
        r = git(*NET_OPTS, "fetch", "--quiet", "origin", "main", check=False)
        if r.returncode != 0:
            unreachable += 1
            why = f"fetch failed: {last_line(r.stderr)}"
            print(f"[commit] Cannot reach GitHub (failure {unreachable}) — {why}")
            if not wait(min(3 * unreachable, 15), why):
                return 1 if records_posts(delta) else 0
            continue

        git("reset", "--quiet", "--hard", "FETCH_HEAD")   # leaves the untracked delta alone

        apply_delta(delta)

        git("add", *DATA_FILES)
        if git("diff", "--cached", "--quiet", check=False).returncode == 0:
            # Also where a push that timed out here but landed on GitHub ends up.
            print("[commit] Already published — nothing to do")
            return 0

        git("commit", "--quiet", "-m", "chore: update seen post IDs [skip ci]")

        r = git(*NET_OPTS, "push", "--quiet", "origin", "HEAD:main", check=False)
        if r.returncode == 0:
            print(f"[commit] Published on attempt {races + unreachable + 1}")
            return 0

        if any(m in r.stderr for m in RACE_MARKERS):
            races += 1
            if races >= MAX_ATTEMPTS:
                print(f"[commit] ERROR: remote moved {races} times in a row — could not publish")
                return 1
            why = "remote kept moving"
            print(f"[commit] Remote moved (attempt {races}/{MAX_ATTEMPTS}) — retrying on fresh main")
            pause = 1.5 * races
        else:
            unreachable += 1
            why = f"push failed: {last_line(r.stderr)}"
            print(f"[commit] Push did not reach GitHub (failure {unreachable}) — {why}")
            pause = min(3 * unreachable, 15)
        if not wait(pause, why):
            return 1 if records_posts(delta) else 0


if __name__ == "__main__":
    sys.exit(main())
