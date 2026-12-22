"""Arithmetic rules of the Lilavati type. This module has no verse text."""

from fractions import Fraction
from math import isqrt
from typing import Annotated

from pydantic import BaseModel, Field

from app.modules.engine.computable.registry import ComputedResult, Number, computable

NotNegative = Annotated[Number, Field(ge=0)]
Positive = Annotated[Number, Field(gt=0)]

# The number of parts of 1 in an approximate square root.
_PARTS = 10**6


class ThreeInputs(BaseModel):
    known_quantity: Number
    known_result: Number
    wanted_quantity: Number


@computable(
    id="lilavati.rule_of_three",
    version=1,
    inputs=ThreeInputs,
    unit_note="The two quantities have one unit. The answer has the unit of the known result.",
)
def rule_of_three(inputs: ThreeInputs) -> ComputedResult:
    a, b, c = inputs.known_quantity, inputs.known_result, inputs.wanted_quantity
    product = b * c
    value = product / a
    return ComputedResult(
        value,
        [
            f"Multiply the known result by the wanted quantity: {b} x {c} = {product}.",
            f"Divide by the known quantity: {product} / {a} = {value}.",
        ],
    )


@computable(
    id="lilavati.inverse_rule_of_three",
    version=1,
    inputs=ThreeInputs,
    unit_note="The two quantities have one unit. The answer has the unit of the known result.",
)
def inverse_rule_of_three(inputs: ThreeInputs) -> ComputedResult:
    a, b, c = inputs.known_quantity, inputs.known_result, inputs.wanted_quantity
    product = a * b
    value = product / c
    return ComputedResult(
        value,
        [
            f"Multiply the known quantity by the known result: {a} x {b} = {product}.",
            f"Divide by the wanted quantity: {product} / {c} = {value}.",
        ],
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
)
def rule_of_five(inputs: FiveInputs) -> ComputedResult:
    top = inputs.known_result * inputs.wanted_a * inputs.wanted_b
    bottom = inputs.known_a * inputs.known_b
    value = top / bottom
    return ComputedResult(
        value,
        [
            f"Multiply the known result by the wanted quantities: {inputs.known_result} x "
            f"{inputs.wanted_a} x {inputs.wanted_b} = {top}.",
            f"Multiply the known quantities: {inputs.known_a} x {inputs.known_b} = {bottom}.",
            f"Divide: {top} / {bottom} = {value}.",
        ],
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
)
def simple_interest(inputs: InterestInputs) -> ComputedResult:
    principal, rate, time = inputs.principal, inputs.rate_percent, inputs.time
    value = principal * rate * time / 100
    return ComputedResult(
        value,
        [f"Multiply and divide by 100: {principal} x {rate} x {time} / 100 = {value}."],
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
)
def arithmetic_series_sum(inputs: SeriesInputs) -> ComputedResult:
    first, difference, count = inputs.first, inputs.difference, inputs.count
    last = first + (count - 1) * difference
    value = count * (first + last) / 2
    return ComputedResult(
        value,
        [
            f"Find the last term: {first} + ({count} - 1) x {difference} = {last}.",
            f"Multiply the number of terms by the mean of the two ends: "
            f"{count} x ({first} + {last}) / 2 = {value}.",
        ],
    )


class TriangleInputs(BaseModel):
    base: Positive
    height: Positive


@computable(
    id="lilavati.triangle_area",
    version=1,
    inputs=TriangleInputs,
    unit_note="The base and the height have one unit. The area has the square of this unit.",
)
def triangle_area(inputs: TriangleInputs) -> ComputedResult:
    value = inputs.base * inputs.height / 2
    return ComputedResult(
        value,
        [
            f"Multiply the base by the height and divide by 2: "
            f"{inputs.base} x {inputs.height} / 2 = {value}."
        ],
    )


class SideInputs(BaseModel):
    side_a: Positive
    side_b: Positive


@computable(
    id="lilavati.hypotenuse",
    version=1,
    inputs=SideInputs,
    unit_note="The two sides of the right angle have one unit. The answer has this unit.",
)
def hypotenuse(inputs: SideInputs) -> ComputedResult:
    a, b = inputs.side_a, inputs.side_b
    square = a * a + b * b
    step = f"Add the squares of the two sides: {a} x {a} + {b} x {b} = {square}."
    exact = Fraction(isqrt(square.numerator), isqrt(square.denominator))
    if exact * exact == square:
        return ComputedResult(exact, [step, f"The square root of {square} is exactly {exact}."])
    value = Fraction(isqrt(square.numerator * _PARTS**2 // square.denominator), _PARTS)
    note = (
        f"The square root of {square} is approximately {value}. "
        f"The true value is larger by less than 1/{_PARTS}."
    )
    return ComputedResult(value, [step, note])
