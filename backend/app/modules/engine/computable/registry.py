"""The registry of the computable rules. Each rule has an ID and a version."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ValidationError

from app.errors import AppError

# A larger number can stop the process, for example "1e1000000000".
MAX_DIGITS = 30
_LIMIT = 10**MAX_DIGITS
_DIGITS = rf"[0-9]{{1,{MAX_DIGITS}}}"
_NUMBER = re.compile(rf"-?{_DIGITS}(?:\.{_DIGITS}|/{_DIGITS})?")
_EMPTY = (None, "", "Not stated")


def _number(value: Any) -> Fraction:
    """Make an exact number. A float gives the number that it shows: 0.1 is 1/10."""
    if type(value) is float:
        value = str(value)
    if isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        try:
            return Fraction(value.strip())
        except ZeroDivisionError as error:
            raise ValueError("The divisor of the fraction is zero.") from error
    if type(value) in (int, Fraction) and max(abs(value.numerator), value.denominator) < _LIMIT:
        return Fraction(value)
    raise ValueError(f"Give a number with a maximum of {MAX_DIGITS} digits in each part.")


Number = Annotated[Fraction, BeforeValidator(_number)]


@dataclass(frozen=True)
class ComputedResult:
    value: Fraction
    steps: list[str]


@dataclass(frozen=True)
class _Rule:
    inputs: type[BaseModel]
    unit_note: str
    function: Callable[[Any], ComputedResult]


_RULES: dict[tuple[str, int], _Rule] = {}


def computable(
    *, id: str, version: int, inputs: type[BaseModel], unit_note: str
) -> Callable[[Callable[[Any], ComputedResult]], Callable[[Any], ComputedResult]]:
    """Register a function as the rule with this ID and version."""

    def register(function: Callable[[Any], ComputedResult]) -> Callable[[Any], ComputedResult]:
        if (id, version) in _RULES:
            raise ValueError(f"The rule {id} version {version} is already registered.")
        _RULES[(id, version)] = _Rule(inputs, unit_note, function)
        return function

    return register


def run_computable(id: str, version: int, facts: dict[str, Any]) -> ComputedResult | list[str]:
    """Run a rule with the facts. Give the names of the missing inputs, if there are some."""
    rule = _RULES.get((id, version))
    if rule is None:
        raise AppError(409, "computable_not_found", f"No rule {id} version {version} is known.")
    names = rule.inputs.model_fields
    given = {name: facts[name] for name in names if facts.get(name) not in _EMPTY}
    missing = [name for name in names if name not in given]
    if missing:
        return missing
    try:
        inputs = rule.inputs.model_validate(given)
    except ValidationError as error:
        # The message does not have the value, because it can be very long.
        fields = ", ".join(str(item["loc"][0]) for item in error.errors())
        raise AppError(422, "computable_bad_input", f"Incorrect value for: {fields}.") from error
    try:
        return rule.function(inputs)
    except ZeroDivisionError as error:
        raise AppError(422, "computable_bad_input", "A divisor must not be zero.") from error
