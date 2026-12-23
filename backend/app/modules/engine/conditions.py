"""Condition expressions with three-value logic.

A condition expression is JSON. The rules engine uses it to decide if a rule applies.
The forms are:

- {"all": [x, ...]} and {"any": [x, ...]}: a list that is not empty.
- {"not": x}
- {"eq": ["fact", v]}, {"lt": ["fact", n]}, {"gt": ["fact", n]}
- {"in": ["fact", [v, ...]]}
- {"exists": "fact"}

A value v is a string, a finite number, or a bool. A bool is not a number.
The functions are pure. They use no database.
"""

import math
from dataclasses import dataclass, field
from typing import Any, Literal

from app.errors import AppError

MAX_DEPTH = 10
MAX_PARTS = 200
# A longer list in `in` uses much CPU time.
MAX_IN_ITEMS = 200
MAX_FACT_NAME = 200

Value = Literal["true", "false", "unknown"]
FactKind = Literal["text", "number", "bool"]

_NOT: dict[Value, Value] = {"true": "false", "false": "true", "unknown": "unknown"}
_LEAF_OPS = {"eq", "in", "lt", "gt", "exists"}
_LIST_OPS = {"all", "any"}


@dataclass(frozen=True)
class TraceStep:
    """The result of one comparison.

    `path` is the place of the comparison in the expression, for example `all[1].not`.
    The path of an expression that is one comparison is an empty string.
    `expected` is the value in the expression. `exists` has no such value.
    `reason` is `fact_missing` or `type_mismatch` when the value is `unknown`. Else it is None.
    """

    path: str
    op: str
    fact: str
    value: Value
    reason: str | None = None
    expected: Any = None


@dataclass
class Outcome:
    """The result of `evaluate`.

    `missing` lists each fact that the check could not find, also when another part of the
    expression decides the value. For example, `all` can be false and `missing` can stay filled.
    """

    value: Value
    missing: set[str] = field(default_factory=set)
    trace: list[TraceStep] = field(default_factory=list)


def _is_number(value: Any) -> bool:
    """Return True for an int or a finite float. An int is always finite, also when it is large."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _is_scalar(value: Any) -> bool:
    return isinstance(value, str | bool) or _is_number(value)


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "other"


def _valid_fact(fact: Any) -> bool:
    """Return True for a string, a bool, an int, or a finite float."""
    return _is_scalar(fact)


def _fail(path: str, reason: str) -> AppError:
    place = f"at '{path}'" if path else "at the top"
    return AppError(
        422, "invalid_condition", f"The condition is not valid {place}: {reason}.", {"path": path}
    )


def _child(path: str, step: str) -> str:
    return f"{path}.{step}" if path else step


def validate_expr(expr: Any) -> None:
    """Raise AppError(422, "invalid_condition") if the expression is not valid.

    The error has the field `path` in `extra`. The limits are depth 10, 200 parts, and 200 values
    in one `in` list.
    """
    _validate(expr, "", 1, [0])


def _validate(expr: Any, path: str, depth: int, count: list[int]) -> None:
    if depth > MAX_DEPTH:
        raise _fail(path, f"the depth is more than {MAX_DEPTH}")
    count[0] += 1
    if count[0] > MAX_PARTS:
        raise _fail(path, f"there are more than {MAX_PARTS} parts")
    if not isinstance(expr, dict) or len(expr) != 1:
        raise _fail(path, "an expression must be an object with one operator")
    ((op, arg),) = expr.items()
    if op in _LIST_OPS:
        if not isinstance(arg, list) or not arg:
            raise _fail(path, f"'{op}' needs a list that is not empty")
        for index, item in enumerate(arg):
            _validate(item, _child(path, f"{op}[{index}]"), depth + 1, count)
    elif op == "not":
        _validate(arg, _child(path, "not"), depth + 1, count)
    elif op == "exists":
        _check_fact(arg, path)
    elif op in _LEAF_OPS:
        if not isinstance(arg, list) or len(arg) != 2:
            raise _fail(path, f"'{op}' needs a list of a fact name and a value")
        _check_fact(arg[0], path)
        if op in ("lt", "gt"):
            if not _is_number(arg[1]):
                raise _fail(path, f"'{op}' needs a finite number")
        elif op == "eq":
            if not _is_scalar(arg[1]):
                raise _fail(path, "'eq' needs a string, a finite number, or a bool")
        elif not isinstance(arg[1], list) or not 0 < len(arg[1]) <= MAX_IN_ITEMS:
            raise _fail(path, f"'in' needs a list of 1 to {MAX_IN_ITEMS} values")
        elif not all(_is_scalar(item) for item in arg[1]):
            raise _fail(path, "'in' needs a list of strings, finite numbers, or bools")
    else:
        raise _fail(path, f"the operator '{op}' is not known")


def used_kinds(expr: dict[str, Any]) -> list[tuple[str, FactKind]]:
    """Give each fact and the kind of each value that a valid expression compares with it.

    `exists` needs no kind.
    """
    ((op, arg),) = expr.items()
    if op in _LIST_OPS:
        return [pair for item in arg for pair in used_kinds(item)]
    if op == "not":
        return used_kinds(arg)
    if op == "exists":
        return []
    name, wanted = arg
    found: list[tuple[str, FactKind]] = []
    for value in wanted if op == "in" else [wanted]:
        if isinstance(value, bool):
            found.append((name, "bool"))
        else:
            found.append((name, "text" if isinstance(value, str) else "number"))
    return found


def fact_kinds(expr: dict[str, Any]) -> dict[str, FactKind]:
    """Give the kind that a valid expression needs for each fact. The first value decides."""
    found: dict[str, FactKind] = {}
    for name, kind in used_kinds(expr):
        found.setdefault(name, kind)
    return found


def _check_fact(name: Any, path: str) -> None:
    if not isinstance(name, str) or not name:
        raise _fail(path, "a fact name must be a string that is not empty")
    if len(name) > MAX_FACT_NAME:
        raise _fail(path, f"a fact name has more than {MAX_FACT_NAME} characters")


def evaluate(expr: Any, facts: dict[str, Any]) -> Outcome:
    """Find the value of an expression for the facts: true, false, or unknown.

    Raise AppError only when the expression is not valid. A fact never causes an error.
    A missing fact, or a fact with the value None, gives `unknown`.
    `lt` and `gt` give `unknown` when the fact is not a finite number.
    `eq` gives `unknown` (reason `type_mismatch`) when the fact has another kind than the value.
    `in` gives `true` when an item is equal. Else it gives `false` if an item has the kind of
    the fact, and `unknown` (reason `type_mismatch`) if no item has it.
    A fact that is a list, an object, NaN, or infinity gives `unknown` for `eq` and `in`.
    True is not equal to 1.
    `all` and `any` check each part, so that `missing` and `trace` are complete.
    """
    validate_expr(expr)
    outcome = Outcome("unknown")
    outcome.value = _eval(expr, facts, "", outcome)
    return outcome


def _eval(expr: dict[str, Any], facts: dict[str, Any], path: str, outcome: Outcome) -> Value:
    ((op, arg),) = expr.items()
    if op in _LIST_OPS:
        values = [
            _eval(item, facts, _child(path, f"{op}[{index}]"), outcome)
            for index, item in enumerate(arg)
        ]
        decisive: Value = "false" if op == "all" else "true"
        if decisive in values:
            return decisive
        if "unknown" in values:
            return "unknown"
        return "true" if op == "all" else "false"
    if op == "not":
        inner = _eval(arg, facts, _child(path, "not"), outcome)
        return _NOT[inner]
    if op == "exists":
        value: Value = "true" if facts.get(arg) is not None else "false"
        outcome.trace.append(TraceStep(path, op, arg, value))
        return value
    name, wanted = arg
    fact = facts.get(name)
    reason: str | None = None
    if fact is None:
        value, reason = "unknown", "fact_missing"
        outcome.missing.add(name)
    elif op in ("eq", "in") and not _valid_fact(fact):
        value, reason = "unknown", "type_mismatch"
    elif op == "eq":
        if _kind(fact) != _kind(wanted):
            value, reason = "unknown", "type_mismatch"
        else:
            value = "true" if fact == wanted else "false"
    elif op == "in":
        same_kind = [item for item in wanted if _kind(item) == _kind(fact)]
        if any(fact == item for item in same_kind):
            value = "true"
        elif same_kind:
            value = "false"
        else:
            value, reason = "unknown", "type_mismatch"
    elif not _is_number(fact):
        value, reason = "unknown", "type_mismatch"
    elif op == "lt":
        value = "true" if fact < wanted else "false"
    else:
        value = "true" if fact > wanted else "false"
    outcome.trace.append(TraceStep(path, op, name, value, reason, wanted))
    return value
