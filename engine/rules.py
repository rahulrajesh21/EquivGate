"""Rules as data: registry entries that domain experts write and approvers sign off.

A rule says which cases it changes (`applies_when`), what the right answer becomes
(`expected_change`, computed by an oracle), any knock-on changes to other cases (`also_changes`),
which boundary values the holdout must test, and who may approve it.

Conditions are small expressions over case fields (for example "10 < days_late <= 20" in a domain's
config), evaluated by a restricted interpreter: comparisons, and/or/not, arithmetic, membership
and constants only. No calls, attributes or subscripts, so a rule file cannot run code.
"""

from __future__ import annotations

import ast
import hashlib
import json
import operator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml


class RuleConfigError(ValueError):
    pass


_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.Mod: operator.mod}
_CMPOPS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
           ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.In: lambda a, b: a in b,
           ast.NotIn: lambda a, b: a not in b}


class Condition:
    """A safe boolean expression over a case's fields."""

    def __init__(self, source: str) -> None:
        self.source = source
        try:
            self._tree = ast.parse(source, mode="eval").body
        except SyntaxError as exc:
            raise RuleConfigError(f"Invalid condition {source!r}: {exc}") from exc
        self.fields: set[str] = set()
        self._check(self._tree)

    def _check(self, node: ast.AST) -> None:
        if isinstance(node, ast.BoolOp | ast.Compare | ast.Constant | ast.Tuple | ast.List):
            pass
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not | ast.USub):
            pass
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            pass
        elif isinstance(node, ast.Name):
            self.fields.add(node.id)
        elif isinstance(node, ast.expr_context | ast.boolop | ast.cmpop | ast.operator | ast.unaryop):
            pass
        else:
            raise RuleConfigError(f"Condition {self.source!r} uses unsupported syntax: {type(node).__name__}")
        for child in ast.iter_child_nodes(node):
            self._check(child)

    def __call__(self, case: dict[str, Any]) -> bool:
        if any(f not in case for f in self.fields):
            return False
        return bool(self._eval(self._tree, case))

    def _eval(self, node: ast.AST, case: dict[str, Any]) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return case[node.id]
        if isinstance(node, ast.Tuple | ast.List):
            return tuple(self._eval(e, case) for e in node.elts)
        if isinstance(node, ast.UnaryOp):
            value = self._eval(node.operand, case)
            return (not value) if isinstance(node.op, ast.Not) else -value
        if isinstance(node, ast.BoolOp):
            values = (self._eval(v, case) for v in node.values)
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.BinOp):
            return _BINOPS[type(node.op)](self._eval(node.left, case), self._eval(node.right, case))
        if isinstance(node, ast.Compare):
            left = self._eval(node.left, case)
            for op, comparator in zip(node.ops, node.comparators):
                right = self._eval(comparator, case)
                if not _CMPOPS[type(op)](left, right):
                    return False
                left = right
            return True
        raise RuleConfigError(f"Unsupported node {type(node).__name__}")  # unreachable after _check


@dataclass(frozen=True)
class AlsoChange:
    when: Condition
    field: str
    from_value: Any
    to_value: Any


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    source: str
    applies_when: Condition
    oracle: str
    params: dict[str, Any]
    also_changes: tuple[AlsoChange, ...]
    boundary_field: str | None
    boundary_values: tuple[Any, ...]
    approver_role: str
    effective_from: date | None
    effective_date_field: str | None
    generator_hint: str
    raw: dict[str, Any]
    sha256: str

    def in_effect(self, case: dict[str, Any]) -> bool:
        if self.effective_from is None or not self.effective_date_field or self.effective_date_field not in case:
            return True
        return date.fromisoformat(str(case[self.effective_date_field])[:10]) >= self.effective_from

    def applies(self, case: dict[str, Any]) -> bool:
        return self.in_effect(case) and self.applies_when(case)

    def explains(self, case: dict[str, Any], expected: dict[str, Any] | None, actual: dict[str, Any] | None,
                 differing: set[str]) -> bool:
        """Does this rule account for the difference between expected and actual on this case?"""
        if self.applies(case):
            return True
        if not expected or not actual or not self.in_effect(case):
            return False
        return any(
            change.when(case)
            and differing == {change.field}
            and expected.get(change.field) == change.from_value
            and actual.get(change.field) == change.to_value
            for change in self.also_changes
        )

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "source": self.source, "applies_when": self.applies_when.source,
                "approver_role": self.approver_role, "generator_hint": self.generator_hint, "sha256": self.sha256}


def parse_rule(raw: dict[str, Any]) -> Rule:
    for key in ("id", "title", "applies_when", "approver_role"):
        if not raw.get(key):
            raise RuleConfigError(f"Rule is missing '{key}': {raw.get('id', raw)}")
    change = raw.get("expected_change") or {}
    boundary = raw.get("required_boundary_cases") or {}
    effective = raw.get("effective_from")
    return Rule(
        id=str(raw["id"]),
        title=str(raw["title"]),
        source=str(raw.get("source", "")),
        applies_when=Condition(str(raw["applies_when"])),
        oracle=str(change.get("oracle", "legacy_with_params")),
        params=dict(change.get("params") or {}),
        also_changes=tuple(
            AlsoChange(Condition(str(c["when"])), str(c["field"]), c.get("from"), c.get("to"))
            for c in raw.get("also_changes") or []
        ),
        boundary_field=boundary.get("field"),
        boundary_values=tuple(boundary.get("values") or []),
        approver_role=str(raw["approver_role"]),
        effective_from=effective if isinstance(effective, date) else (date.fromisoformat(effective) if effective else None),
        effective_date_field=raw.get("effective_date_field"),
        generator_hint=str(raw.get("generator_hint", "")).strip(),
        raw=raw,
        sha256=hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest(),
    )


def load_rules(rules_dir: Path) -> dict[str, Rule]:
    rules: dict[str, Rule] = {}
    for path in sorted(rules_dir.glob("*.yaml")) + sorted(rules_dir.glob("*.yml")):
        rule = parse_rule(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
        if rule.id in rules:
            raise RuleConfigError(f"Duplicate rule id {rule.id} in {path}")
        rules[rule.id] = rule
    return rules
