"""Run the old app's code without a network, so that a check can never send a real message or charge a real card.

The old app is trusted code and not a candidate: it may read its own files, start programs and use Node's or Java's own
features. But it is a real app, and nobody wants it to act on the world because two versions of it are compared.

On macOS the system itself refuses, for the app and every program it starts. Elsewhere only Node apps are held back, by
``node_runner/offline.js``: programs that they start are not.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

SANDBOX = "/usr/bin/sandbox-exec"
# These hand a letter or a job to a program that runs outside of here.
HAND_OVER = ("/usr/sbin/sendmail", "/usr/bin/mail", "/usr/bin/mailx", "/usr/sbin/postdrop", "/usr/bin/at", "/usr/bin/crontab", "/usr/bin/open")


def profile(port: int | None = None, local: bool = False) -> str:
    """With ``port`` it may be asked there, and ask itself. ``local``: any port of this computer, for
    Java's debugger, which talks to the program that way, or a server that picks its own."""
    lines = ["(version 1)", "(allow default)", "(deny network*)", "(deny appleevent-send)", "(deny job-creation)",
             "(deny process-exec* " + " ".join(f'(literal "{path}")' for path in HAND_OVER) + ")"]
    where = "localhost:*" if local else f"localhost:{port}" if port else None
    if where:
        lines += [f'(allow network-bind (local tcp "{where}"))', f'(allow network-inbound (local tcp "{where}"))',
                  f'(allow network-outbound (remote tcp "{where}"))']
    return "\n".join(lines)


def offline(command: Sequence[str], port: int | None = None, local: bool = False) -> list[str]:
    """The command that runs ``command`` without a network. Without the sandbox of macOS it does not start at all there."""
    return [SANDBOX, "-p", profile(port, local), *command] if sys.platform == "darwin" else list(command)
