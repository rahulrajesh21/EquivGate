"""Comparison spec: config, not code. Per output field or table column it says one of:

  exact                 values must be equal
  decimal(places=N)     equal after rounding both to N decimal places
  ignore                never compared
  unordered             lists equal as multisets
  normalise(NAME)       equal after a named normaliser (see NORMALISERS)

Fields not listed under `outputs.fields` are not compared. Table columns use `tables.default`
unless overridden per table under `tables.<name>.<column>`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

Comparator = Callable[[Any, Any], bool]

NORMALISERS: dict[str, Callable[[Any], Any]] = {
    "strip": lambda v: str(v).strip() if v is not None else v,
    "lower": lambda v: str(v).lower() if v is not None else v,
    "strip_timestamps": lambda v: re.sub(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?", "<ts>", str(v))
    if v is not None else v,
}


def _exact(a: Any, b: Any) -> bool:
    """Equal as data. Python's own == calls True and 1 the same, which whoever reads the output does not."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_exact(value, b[key]) for key, value in a.items())
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):  # a tuple comes back from the sandbox as a list
        return len(a) == len(b) and all(map(_exact, a, b))
    return a == b


def _decimal(places: int) -> Comparator:
    quantum = Decimal(1).scaleb(-places)

    def compare(a: Any, b: Any) -> bool:
        if a is None or b is None:
            return a is b
        if _exact(a, b):  # also numbers too large to round
            return True
        try:
            return Decimal(str(a)).quantize(quantum) == Decimal(str(b)).quantize(quantum)
        except InvalidOperation:
            return False

    return compare


def _unordered(a: Any, b: Any) -> bool:
    if not isinstance(a, list) or not isinstance(b, list):
        return a == b
    key = lambda v: json.dumps(v, sort_keys=True, default=str)  # noqa: E731
    return sorted(map(key, a)) == sorted(map(key, b))


def parse_comparator(spec: str) -> Comparator:
    spec = spec.strip()
    if spec == "exact":
        return _exact
    if spec == "ignore":
        return lambda a, b: True
    if spec == "unordered":
        return _unordered
    if m := re.fullmatch(r"decimal\(\s*places\s*=\s*(\d+)\s*\)", spec):
        return _decimal(int(m.group(1)))
    if m := re.fullmatch(r"normali[sz]e\(\s*(\w+)\s*\)", spec):
        fn = NORMALISERS.get(m.group(1))
        if fn is None:
            raise ValueError(f"Unknown normaliser '{m.group(1)}'. Known: {sorted(NORMALISERS)}")
        return lambda a, b: fn(a) == fn(b)
    raise ValueError(f"Unknown comparison '{spec}'")


def _to_decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value)) if value is not None else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


@dataclass
class ComparisonSpec:
    output_fields: dict[str, Comparator]
    drift_field: str | None = None
    table_default: Comparator = field(default_factory=lambda: parse_comparator("exact"))
    table_columns: dict[str, dict[str, Comparator]] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "ComparisonSpec":
        outputs = config.get("outputs") or {}
        tables = dict(config.get("tables") or {})
        default = parse_comparator(str(tables.pop("default", "exact")))
        return cls(
            output_fields={name: parse_comparator(str(spec)) for name, spec in (outputs.get("fields") or {}).items()},
            drift_field=outputs.get("drift_field"),
            table_default=default,
            table_columns={t: {c: parse_comparator(str(s)) for c, s in cols.items()} for t, cols in tables.items()},
        )

    def differing_fields(self, expected: dict[str, Any], actual: dict[str, Any]) -> set[str]:
        return {name for name, same in self.output_fields.items() if not same(expected.get(name), actual.get(name))}

    def drift(self, expected: dict[str, Any] | None, actual: dict[str, Any] | None) -> Decimal:
        if not self.drift_field:
            return Decimal(0)
        return abs(_to_decimal((expected or {}).get(self.drift_field)) - _to_decimal((actual or {}).get(self.drift_field)))

    def rows_equal(self, table: str, expected: dict[str, Any] | None, actual: dict[str, Any] | None) -> bool:
        if expected is None or actual is None:
            return expected is actual
        overrides = self.table_columns.get(table, {})
        columns = set(expected) | set(actual)
        return all(overrides.get(c, self.table_default)(expected.get(c), actual.get(c)) for c in columns)
