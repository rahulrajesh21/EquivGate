"""Which functions of the old and the new app ran for a request that did not end the same, to show where to look.

Only a hint: the comparison (``control.web_check``) is done before, without any of this, and nothing here changes its
result. Names of functions are never matched between the two apps, because the new code may name its own as it likes.
The new app tells its list itself and could lie, so only functions that stand in its files are believed.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

MAX_LINES, MAX_CALLS = 4, 8
AT_LEAST = 60  # requests to look at, when there are so many: what runs for most of them says little about one
SOURCES = {".js", ".mjs", ".cjs", ".ts", ".html", ".hbs", ".ejs", ".pug"}

Key = tuple[str, str]
Ran = dict[Key, list[Key]]  # each function, in the order they began, with the ones it called


def _written(files: Mapping[str, str]) -> set[Key]:
    out = set()
    for file, text in files.items():
        if file.endswith(".py"):
            try:
                out |= {(file, node.name) for node in ast.walk(ast.parse(text)) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            except (SyntaxError, ValueError, RecursionError):
                continue
    return out


def _read(told: Any, known: set[Key] | None) -> Ran:
    """``told``: [[file, name, [positions of the functions it called]], ...] as the app's side sent it."""
    keys = [(str(file), str(name)) for file, name, _ in told]
    ran: Ran = {}
    for key, (_, _, calls) in zip(keys, told):
        if known is None or key in known:
            called = [keys[at] for at in calls if isinstance(at, int) and 0 <= at < len(keys)]
            ran.setdefault(key, []).extend(k for k in called if k != key and (known is None or k in known))
    return ran


def _lines(log: Mapping[int, Ran], number: int, wanted: Sequence[int]) -> list[dict[str, Any]]:
    """Who called whom for one request, beginning with what the fewest other requests ran."""
    ran = log.get(number) or {}
    if not ran:
        return []
    others = [other for at, other in log.items() if at not in wanted]
    order = {key: (sum(key in other for other in others), at) for at, key in enumerate(ran)}
    fewest = min(order.values())[0]
    rare = [key for key in ran if order[key][0] == fewest]
    called = {to for key in rare for to in ran[key]}
    todo = [key for key in rare if key not in called] or rare[:1]
    # one that calls nothing says more together with the function that called it
    todo = [key if ran[key] else next((caller for caller in ran if key in ran[caller]), key) for key in todo]
    todo.sort(key=lambda key: (not ran[key], order[key]))
    lines: list[dict[str, Any]] = []
    done: set[Key] = set()
    while todo and len(lines) < MAX_LINES:
        key = todo.pop(0)
        if key in done:
            continue
        done.add(key)
        calls = sorted(dict.fromkeys(ran[key]), key=lambda to: order[to][0])  # else as they were called
        lines.append({"function": key[1], "file": key[0], "calls": [name for _, name in calls[:MAX_CALLS]], "more": len(calls[MAX_CALLS:])})
        todo += [to for to in calls if ran[to] and order[to][0] == fewest]
    return lines


def what_ran(old: Callable[[], AbstractContextManager[Any]], new: Callable[[], AbstractContextManager[Any]], files: Mapping[str, str],
             person: Callable[[Any], Callable[[int], Any]], count: int, wanted: Sequence[int]) -> dict[int, dict[str, Any]]:
    """For each request in ``wanted``: {"old": lines, "new": lines}. Both apps do the same requests once more.

    ``old`` and ``new`` start an app that keeps a list; ``person(app)`` gives what sends it request 1, 2, ..."""
    def follow(start: Callable[[], AbstractContextManager[Any]], known: set[Key] | None) -> dict[int, Ran]:
        log: dict[int, Ran] = {}
        with start() as app:
            ask = person(app)
            app.ran()  # what ran while it started
            for number in range(1, max(max(wanted), min(count, AT_LEAST)) + 1):
                ask(number)
                told = app.ran()
                if told is None:
                    break
                log[number] = _read(told, known)
        return log

    def safely(start: Callable[[], AbstractContextManager[Any]], known: set[Key] | None) -> dict[int, Ran]:
        try:
            return follow(start, known)
        except Exception:  # a hint that cannot be given must not cost the result it belongs to
            return {}

    with ThreadPoolExecutor(max_workers=2) as pool:
        logs = [pool.submit(safely, old, None), pool.submit(safely, new, _written(files))]
        was, now = (log.result() for log in logs)
    return {number: {"old": _lines(was, number, wanted), "new": _lines(now, number, wanted)} for number in wanted}


def said(ran: Mapping[str, Any] | None) -> list[str]:
    """The lines of a report: ``update_profile (app.py) → get_name, get_age``."""
    out = []
    for side, name in (("new", "New code ran:"), ("old", "Old code ran:")):
        for at, line in enumerate((ran or {}).get(side) or []):
            out.append(f"{name if not at else '':<13} {line['function']} ({line['file']})"
                       + (f" → {', '.join(line['calls'])}" if line["calls"] else "") + (f" and {line['more']} more" if line["more"] else ""))
    return out


def address(method: str, path: str, legacy: Path) -> str:
    """A recorded address without what could be somebody's data: only words that the old app's own addresses have."""
    words: set[str] = set()
    for file in legacy.rglob("*"):
        if file.suffix in SOURCES and "node_modules" not in file.parts and file.is_file() and file.stat().st_size < 1_000_000:
            text = file.read_text(encoding="utf-8", errors="ignore")
            words.update(re.findall(r"(?<=/)[A-Za-z][\w-]*", text), re.findall(r"[A-Za-z][\w-]*(?=/)", text))
    place, asked, _ = path.partition("?")
    return f"{method} " + "/".join(part if not part or part in words else "…" for part in place.split("/")) + ("?…" if asked else "")
