"""The window in which a person on Linux confirms a decision. ``ask_person`` runs this file as a program of its own.

It reads {"text", "button", "reason", "seconds"} as JSON on stdin. Exit status: 0 the button was pressed, with the
reason on stdout; 3 cancelled or closed; 4 nobody answered in time; 5 no window could be opened, with why on stderr.
"""

from __future__ import annotations

import json
import sys
from typing import Any

PRESSED, CANCELLED, TOO_LATE, NO_WINDOW = 0, 3, 4, 5
NEEDS_REASON = "Please write a reason."


class Window:
    def __init__(self, tk: Any, text: str, button: str, reason: str, seconds: float) -> None:
        self.status, self.reason, self._wait, self._timer = CANCELLED, "", int(seconds * 1000), None
        self.root = root = tk.Tk(className="EquivGate")
        root.title("EquivGate")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        # A label shows the text as it is: a rule's title or a folder's name cannot format it or add a button.
        tk.Label(root, text=text, justify="left", anchor="w", wraplength=520).pack(fill="x", padx=20, pady=(18, 8))
        self.missing = tk.Label(root, text="", fg="#b00020", anchor="w")
        self.missing.pack(fill="x", padx=20)
        self.entry = tk.Entry(root, width=64)
        self.entry.insert(0, reason)
        self.entry.pack(fill="x", padx=20, pady=(0, 14))
        row = tk.Frame(root)
        row.pack(fill="x", padx=20, pady=(0, 16))
        # No key presses the button: somebody who was typing when the window came up has not decided anything.
        self.button = tk.Button(row, text=button, command=self.press, takefocus=False)
        self.button.pack(side="right")
        self.cancel = tk.Button(row, text="Cancel", command=root.destroy, takefocus=False)
        self.cancel.pack(side="right", padx=(0, 8))
        root.bind("<Escape>", lambda _event: root.destroy())
        root.attributes("-topmost", True)
        root.lift()
        self.entry.focus_set()
        self._restart()

    def _restart(self) -> None:
        if self._timer is not None:
            self.root.after_cancel(self._timer)
        self._timer = self.root.after(self._wait, self._give_up)

    def _give_up(self) -> None:
        self.status = TOO_LATE
        self.root.destroy()

    def press(self) -> None:
        self.reason = " ".join(self.entry.get().split())
        if not self.reason:
            self.missing.config(text=NEEDS_REASON)
            self._restart()
            return
        self.status = PRESSED
        self.root.destroy()


def main() -> int:
    asked = json.load(sys.stdin)
    try:
        import tkinter
    except ImportError:
        print("Python's window toolkit is missing. On Ubuntu: sudo apt install python3-tk", file=sys.stderr)
        return NO_WINDOW
    try:
        window = Window(tkinter, asked["text"], asked["button"], asked["reason"], asked["seconds"])
    except tkinter.TclError as exc:
        print(exc, file=sys.stderr)
        return NO_WINDOW
    window.root.mainloop()
    if window.status == PRESSED:
        print(json.dumps(window.reason))
    return window.status


if __name__ == "__main__":
    sys.exit(main())
