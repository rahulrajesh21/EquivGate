"""Asks the person at this computer to confirm a decision, in a window that EquivGate itself opens.

An approval must come from a person, and on a development machine every token can be fetched by any program, agents
included. So a request only opens this window: what counts is the button pressed in it. A reason that came with the
request is filled in for the person to see and change.
macOS lets another program click here only if a person allowed it to control the computer (Accessibility). Linux has no
such rule for this window, in WSL neither: a program that runs as the same user can press the button. On no system does
this protect EquivGate's own files or database from such a program.
"""

from __future__ import annotations

import getpass
import json
import subprocess
import sys
import threading

from control import ask_window

ANSWER_WITHIN = 120  # seconds
CANCELLED = "Cancelled. Nothing was decided."
TOO_LATE = "Nobody answered in time. Nothing was decided."
COULD_NOT_ASK = "EquivGate could not ask on this computer's screen"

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
    ask = {"darwin": _ask_on_mac, "linux": _ask_on_linux}.get(sys.platform)
    if ask is None:
        raise NoAnswer("Rules can only be decided here on a Mac or on Linux, in a window on its screen.")
    if not _ONE_AT_A_TIME.acquire(blocking=False):
        raise NoAnswer("EquivGate is already asking something on your screen. Answer that first.")
    try:
        why = ask(text, button, " ".join(reason.split())[:1000])
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NoAnswer(f"{COULD_NOT_ASK}: {exc}") from exc
    finally:
        _ONE_AT_A_TIME.release()
    return getpass.getuser(), why[:1000]


def _ask_on_mac(text: str, button: str, reason: str) -> str:
    done = subprocess.run(["/usr/bin/osascript", "-e", _SCRIPT, text, button, str(ANSWER_WITHIN), reason],
                          capture_output=True, text=True, timeout=ANSWER_WITHIN * 5)
    if done.returncode == 0 and done.stdout.strip():
        return done.stdout.strip()
    if "(-128)" in done.stderr:
        raise NoAnswer(CANCELLED)
    if "(1000)" in done.stderr:
        raise NoAnswer(TOO_LATE)
    raise NoAnswer(f"{COULD_NOT_ASK}: {done.stderr.strip()[-300:]}")


def _ask_on_linux(text: str, button: str, reason: str) -> str:
    asked = {"text": text, "button": button, "reason": reason, "seconds": ANSWER_WITHIN}
    done = subprocess.run([sys.executable, "-I", ask_window.__file__], input=json.dumps(asked),
                          capture_output=True, text=True, timeout=ANSWER_WITHIN * 5)
    if done.returncode == ask_window.PRESSED:
        try:
            why = json.loads(done.stdout)
        except ValueError:
            why = ""
        if isinstance(why, str) and why.strip():
            return why.strip()
    if done.returncode == ask_window.CANCELLED:
        raise NoAnswer(CANCELLED)
    if done.returncode == ask_window.TOO_LATE:
        raise NoAnswer(TOO_LATE)
    raise NoAnswer(f"{COULD_NOT_ASK}: {done.stderr.strip()[-300:]}")
