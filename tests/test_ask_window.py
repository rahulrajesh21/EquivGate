"""The window that asks on Linux: what its answers mean, and the real window where there is a screen for one."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from control import ask_person, ask_window

TEXT = "Approve RULE_1 for my__folder & <b>that</b>?"


def test_only_the_pressed_button_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[dict] = []

    def answers(code: int, out: str = "", err: str = "") -> None:
        def run(command: list[str], **given: object) -> subprocess.CompletedProcess:
            assert command == [sys.executable, "-I", ask_window.__file__]
            asked.append(json.loads(str(given["input"])))
            return subprocess.CompletedProcess(command, code, stdout=out, stderr=err)
        monkeypatch.setattr(ask_person.subprocess, "run", run)

    monkeypatch.setattr(ask_person.sys, "platform", "linux")
    answers(ask_window.PRESSED, json.dumps("Legal agreed"))
    assert ask_person.confirm(TEXT, "Approve", "because\n of  this")[1] == "Legal agreed"
    assert asked == [{"text": TEXT, "button": "Approve", "reason": "because of this", "seconds": ask_person.ANSWER_WITHIN}]
    for code, out, err, why in ((ask_window.CANCELLED, "", "", "Cancelled"), (ask_window.TOO_LATE, "", "", "in time"),
                                (ask_window.NO_WINDOW, "", "no display", "no display"),
                                # A crash, or an end without a reason, is never a yes.
                                (1, json.dumps("yes"), "Traceback", "Traceback"), (-9, "", "", "could not ask"),
                                (ask_window.PRESSED, "", "", "could not ask"),
                                (ask_window.PRESSED, json.dumps("  "), "", "could not ask"),
                                (ask_window.PRESSED, "true", "", "could not ask")):
        answers(code, out, err)
        with pytest.raises(ask_person.NoAnswer, match=why):
            ask_person.confirm(TEXT, "Approve")


@pytest.mark.skipif(sys.platform != "linux", reason="this window is for Linux")
def test_without_a_screen_nothing_is_decided(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    with pytest.raises(ask_person.NoAnswer, match="could not ask"):
        ask_person.confirm(TEXT, "Approve", "a reason")


@pytest.mark.skipif(sys.platform != "linux" or not os.environ.get("DISPLAY"), reason="needs a Linux screen")
def test_the_real_window() -> None:
    tkinter = pytest.importorskip("tkinter")

    def window(reason: str = "", seconds: float = 30) -> ask_window.Window:
        shown = ask_window.Window(tkinter, TEXT, "Approve", reason, seconds)
        shown.root.update()
        return shown

    pressed = window("Legal  agreed")
    assert TEXT in [w.cget("text") for w in pressed.root.winfo_children() if w.winfo_class() == "Label"]
    pressed.entry.event_generate("<Return>")
    pressed.root.update()
    assert pressed.status == ask_window.CANCELLED, "the Return key decides nothing"
    pressed.button.invoke()
    assert (pressed.status, pressed.reason) == (ask_window.PRESSED, "Legal agreed")

    empty = window()
    empty.button.invoke()
    assert empty.status == ask_window.CANCELLED and empty.missing.cget("text") == ask_window.NEEDS_REASON
    empty.cancel.invoke()
    assert empty.status == ask_window.CANCELLED

    late = window("a reason", seconds=0.2)
    late.root.mainloop()
    assert late.status == ask_window.TOO_LATE
