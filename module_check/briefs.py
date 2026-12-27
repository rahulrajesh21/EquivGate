"""The brief for one task: what a generator must port, the interface to keep and the legacy source."""

from __future__ import annotations

import json
from typing import Any

from module_check.tasks import Task

WRITE_AS_FILES = "Write each as a complete Python file at exactly that path, relative to your working folder."


def render_brief(task: Task, legacy_sources: dict[str, str], rules: list[dict[str, Any]]) -> str:
    """What a generator needs to port one task. ``rules``: the approved rules to apply (Loop 2 only)."""
    contract = task.contract
    parts = [f"## Task {task.id}: {task.title}",
             f"You own exactly these files: {list(task.owned_files)}. {WRITE_AS_FILES}"]
    if task.is_entry:
        parts.append(f"Entry point: {contract['signature']}. {contract.get('note', '')}")
    if contract.get("app"):
        app = contract["app"]
        parts.append(
            f"This task connects the frontend to the Python backend. {contract['note']}\n"
            f"The verifier sends these browser requests to handle_request and compares status, Content-Type, body "
            f"and the database rows after each with the legacy server: {', '.join(app['routes_checked'])}.")
    language = contract.get("language", "python")
    if language != "python" and not contract.get("app"):
        parts.append(
            f"The legacy code is {language}; you write its Python translation. Translate values like this: "
            "BigDecimal or a decimal string -> decimal.Decimal with the same scale (quantize where the legacy code "
            "sets a scale); int/long -> int; double -> float; String -> str; null/undefined -> None; Map or a plain "
            "object -> dict with the same keys; List/array -> list; the database handle -> the sqlite3.Connection "
            "you are given (same SQL, same rows written). Where the legacy code throws, raise an exception. "
            "Call other modules with the same arguments, in the same order, as the legacy code does: the verifier "
            "checks every call one module makes into another.")
    if contract.get("functions") and not task.is_entry:
        parts.append("Keep this interface (same names, parameters, return types, Decimal scale and exceptions):\n"
                     + "\n".join(f"- {f['signature']}" + (f" -> {f['returns']}" if f.get("returns") else "")
                                 + (f"   (legacy: {f['legacy_signature']})"
                                    if f.get("legacy_signature") and f["legacy_signature"] != f["signature"] else "")
                                 for f in contract["functions"]))
    if contract.get("constants"):
        parts.append(f"Keep these constants with the same values: {contract['constants']}.")
    used = {k: v for k, v in (contract.get("imported_by") or {}).items()}
    if used:
        parts.append(f"Other modules import from this one: {json.dumps(used)}.")
    if contract.get("module_map"):
        naming = ("each keeps its legacy names" if contract.get("language", "python") == "python"
                  else "functions use snake_case and UPPER_CASE constants keep their name, matching each module's interface")
        parts.append(f"Module map (import other modules ONLY by their modern name; {naming}):\n"
                     + "\n".join(f"- legacy {e['legacy']} -> `{e['module']}` ({e['modern']})" for e in contract["module_map"]))
    for rel, source in legacy_sources.items():
        fence = {"java": "java", "javascript": "javascript"}.get(language, "python")
        parts.append(f"### Legacy source: {rel}\n```{fence}\n{source}\n```")
    if rules:
        parts.append(
            "## Approved rule change (compliance approved it for this run)\n"
            "Your module was DONE, but the approved rules change what it must do. Change only what the rules need: "
            "the verifier now compares against the legacy system run with the rule parameters below, and everything "
            "else must stay exactly as it is. Apply the rules as defaults; no environment variables or flags.\n"
            + "\n".join(f"- {r['id']}: {r['title']}. {r.get('hint', '')} Parameters: {json.dumps(r.get('params') or {})}"
                        for r in rules)
        )
    return "\n\n".join(parts)
