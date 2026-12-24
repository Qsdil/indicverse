"""Arithmetic rules of the Lilavati type. This module has no verse text."""

from fractions import Fraction
from math import isqrt
from typing import Annotated

from pydantic import BaseModel, Field

from app.modules.engine.computable.registry import Coded, ComputedResult, Number, computable

NotNegative = Annotated[Number, Field(ge=0)]
Positive = Annotated[Number, Field(gt=0)]

# The number of parts of 1 in an approximate square root.
_PARTS = 10**6

# The text of each step, by its code. The codes are stable, because a client translates them.
_STEPS = {
    "multiply_result_by_wanted": "Multiply the known result by the wanted quantity: "
    "{known_result} x {wanted} = {product}.",
    "divide_by_known": "Divide by the known quantity: {product} / {known} = {value}.",
    "multiply_known_by_result": "Multiply the known quantity by the known result: "
    "{known} x {known_result} = {product}.",
    "divide_by_wanted": "Divide by the wanted quantity: {product} / {wanted} = {value}.",
    "multiply_result_by_two_wanted": "Multiply the known result by the wanted quantities: "
    "{known_result} x {wanted_a} x {wanted_b} = {product}.",
    "multiply_two_known": "Multiply the known quantities: {known_a} x {known_b} = {divisor}.",
    "divide": "Divide: {product} / {divisor} = {value}.",
    "simple_interest": "Multiply and divide by 100: {principal} x {rate} x {time} / 100 = {value}.",
    "last_term": "Find the last term: {first} + ({count} - 1) x {difference} = {last}.",
    "series_sum": "Multiply the number of terms by the mean of the two ends: "
    "{count} x ({first} + {last}) / 2 = {value}.",
    "triangle_area": "Multiply the base by the height and divide by 2: "
    "{base} x {height} / 2 = {value}.",
    "add_squares": "Add the squares of the two sides: "
    "{side_a} x {side_a} + {side_b} x {side_b} = {square}.",
    "exact_square_root": "The square root of {square} is exactly {root}.",
    "near_square_root": "The square root of {square} is approximately {root}. "
    "The true value is larger by less than 1/{parts}.",
}


def _step(code: str, **values: Fraction | int) -> Coded:
    return Coded(code=code, values={name: str(value) for name, value in values.items()})


def _result(value: Fraction, *steps: Coded) -> ComputedResult:
    """Make the text of each step from its code and its values."""
    texts = [_STEPS[step.code].format(**step.values) for step in steps]
    return ComputedResult(value, texts, list(steps))


class ThreeInputs(BaseModel):
    known_quantity: Number
    known_result: Number
    wanted_quantity: Number


@computable(
    id="lilavati.rule_of_three",
    version=1,
    inputs=ThreeInputs,
    unit_note="The two quantities have one unit. The answer has the unit of the known result.",
    unit_note_code="unit_of_known_result",
)
def rule_of_three(inputs: ThreeInputs) -> ComputedResult:
    a, b, c = inputs.known_quantity, inputs.known_result, inputs.wanted_quantity
    product = b * c
    value = product / a
    return _result(
        value,
        _step("multiply_result_by_wanted", known_result=b, wanted=c, product=product),
        _step("divide_by_known", product=product, known=a, value=value),
    )


@computable(
    id="lilavati.inverse_rule_of_three",
    version=1,
    inputs=ThreeInputs,
    unit_note="The two quantities have one unit. The answer has the unit of the known result.",
    unit_note_code="unit_of_known_result",
)
def inverse_rule_of_three(inputs: ThreeInputs) -> ComputedResult:
    a, b, c = inputs.known_quantity, inputs.known_result, inputs.wanted_quantity
    product = a * b
    value = product / c
    return _result(
        value,
        _step("multiply_known_by_result", known=a, known_result=b, product=product),
        _step("divide_by_wanted", product=product, wanted=c, value=value),
    )


class FiveInputs(BaseModel):
    known_a: Number
    known_b: Number
    known_result: Number
    wanted_a: Number
    wanted_b: Number


@computable(
    id="lilavati.rule_of_five",
    version=1,
    inputs=FiveInputs,
    unit_note="Each wanted quantity has the unit of its known quantity.",
    unit_note_code="unit_of_each_known",
)
def rule_of_five(inputs: FiveInputs) -> ComputedResult:
    top = inputs.known_result * inputs.wanted_a * inputs.wanted_b
    bottom = inputs.known_a * inputs.known_b
    value = top / bottom
    return _result(
        value,
        _step(
            "multiply_result_by_two_wanted",
            known_result=inputs.known_result,
            wanted_a=inputs.wanted_a,
            wanted_b=inputs.wanted_b,
            product=top,
        ),
        _step("multiply_two_known", known_a=inputs.known_a, known_b=inputs.known_b, divisor=bottom),
        _step("divide", product=top, divisor=bottom, value=value),
    )


class InterestInputs(BaseModel):
    principal: NotNegative
    rate_percent: NotNegative
    time: NotNegative


@computable(
    id="lilavati.simple_interest",
    version=1,
    inputs=InterestInputs,
    unit_note="The rate is in percent for one unit of time. The time uses the same unit.",
    unit_note_code="unit_of_rate_and_time",
)
def simple_interest(inputs: InterestInputs) -> ComputedResult:
    principal, rate, time = inputs.principal, inputs.rate_percent, inputs.time
    value = principal * rate * time / 100
    return _result(
        value, _step("simple_interest", principal=principal, rate=rate, time=time, value=value)
    )


class SeriesInputs(BaseModel):
    first: Number
    difference: Number
    count: Annotated[Positive, Field(multiple_of=1)]


@computable(
    id="lilavati.arithmetic_series_sum",
    version=1,
    inputs=SeriesInputs,
    unit_note="The difference and the sum have the unit of the first term.",
    unit_note_code="unit_of_first_term",
)
def arithmetic_series_sum(inputs: SeriesInputs) -> ComputedResult:
    first, difference, count = inputs.first, inputs.difference, inputs.count
    last = first + (count - 1) * difference
    value = count * (first + last) / 2
    return _result(
        value,
        _step("last_term", first=first, count=count, difference=difference, last=last),
        _step("series_sum", count=count, first=first, last=last, value=value),
    )


class TriangleInputs(BaseModel):
    base: Positive
    height: Positive


@computable(
    id="lilavati.triangle_area",
    version=1,
    inputs=TriangleInputs,
    unit_note="The base and the height have one unit. The area has the square of this unit.",
    unit_note_code="square_unit_of_sides",
)
def triangle_area(inputs: TriangleInputs) -> ComputedResult:
    value = inputs.base * inputs.height / 2
    return _result(
        value, _step("triangle_area", base=inputs.base, height=inputs.height, value=value)
    )


class SideInputs(BaseModel):
    side_a: Positive
    side_b: Positive


@computable(
    id="lilavati.hypotenuse",
    version=1,
    inputs=SideInputs,
    unit_note="The two sides of the right angle have one unit. The answer has this unit.",
    unit_note_code="unit_of_sides",
)
def hypotenuse(inputs: SideInputs) -> ComputedResult:
    a, b = inputs.side_a, inputs.side_b
    square = a * a + b * b
    step = _step("add_squares", side_a=a, side_b=b, square=square)
    exact = Fraction(isqrt(square.numerator), isqrt(square.denominator))
    if exact * exact == square:
        return _result(exact, step, _step("exact_square_root", square=square, root=exact))
    value = Fraction(isqrt(square.numerator * _PARTS**2 // square.denominator), _PARTS)
    return _result(value, step, _step("near_square_root", square=square, root=value, parts=_PARTS))
