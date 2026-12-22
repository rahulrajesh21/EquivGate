"""Asks the person at this Mac to confirm a decision, in a window that EquivGate itself opens.

An approval must come from a person, and on a development machine every token can be fetched by any program, agents
included. So a request only opens this window: what counts is the button pressed in it. A reason that came with the
request is filled in for the person to see and change.
macOS lets another program click here only if a person allowed it to control the computer (Accessibility). This does
not protect EquivGate's own files or database from a program that runs as the same user.
"""

from __future__ import annotations

import getpass
import subprocess
import sys
import threading

ANSWER_WITHIN = 120  # seconds

_SCRIPT = """
on run argv
    set reminderText to ""
    repeat
        tell me to activate
        set answer to display dialog (reminderText & item 1 of argv) with title "EquivGate" default answer (item 4 of argv) ¬
            buttons {"Cancel", item 2 of argv} cancel button "Cancel" with icon caution giving up after (item 3 of argv as integer)
        if gave up of answer then error "gave up" number 1000
        if (text returned of answer) is not "" then return text returned of answer
        set reminderText to "Please write a reason." & linefeed & linefeed
    end repeat
end run
"""
_ONE_AT_A_TIME = threading.Lock()


class NoAnswer(Exception):
    """Nobody confirmed; the message says why."""


def confirm(text: str, button: str, reason: str = "") -> tuple[str, str]:
    """Returns (who, why) once the person at the screen has written a reason and pressed ``button``."""
    if sys.platform != "darwin":
        raise NoAnswer("Rules can only be decided here on a Mac, in a window on its screen.")
    if not _ONE_AT_A_TIME.acquire(blocking=False):
        raise NoAnswer("EquivGate is already asking something on your screen. Answer that first.")
    try:
        done = subprocess.run(["/usr/bin/osascript", "-e", _SCRIPT, text, button, str(ANSWER_WITHIN),
                               " ".join(reason.split())[:1000]],
                              capture_output=True, text=True, timeout=ANSWER_WITHIN * 5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NoAnswer(f"EquivGate could not ask on this Mac's screen: {exc}") from exc
    finally:
        _ONE_AT_A_TIME.release()
    if done.returncode == 0 and done.stdout.strip():
        return getpass.getuser(), done.stdout.strip()[:1000]
    if "(-128)" in done.stderr:
        raise NoAnswer("Cancelled. Nothing was decided.")
    if "(1000)" in done.stderr:
        raise NoAnswer("Nobody answered in time. Nothing was decided.")
    raise NoAnswer(f"EquivGate could not ask on this Mac's screen: {done.stderr.strip()[-300:]}")
