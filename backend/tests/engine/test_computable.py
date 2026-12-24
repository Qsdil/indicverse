from fractions import Fraction as F

import pytest
from pydantic import BaseModel

from app.errors import AppError
from app.modules.engine.computable import (
    ComputedResult,
    computable,
    get_computable,
    run_computable,
)


@pytest.fixture(autouse=True)
def clean_rate_counters():
    """Replace the fixture of tests/conftest.py. These tests need no database."""
    yield


CASES = {
    "rule_of_three": [
        ({"known_quantity": 5, "known_result": 100, "wanted_quantity": 8}, F(160)),
        ({"known_quantity": "5/2", "known_result": "3/7", "wanted_quantity": 9}, F(54, 35)),
        ({"known_quantity": "0.5", "known_result": 3, "wanted_quantity": 0}, F(0)),
    ],
    "inverse_rule_of_three": [
        ({"known_quantity": 16, "known_result": 10, "wanted_quantity": 20}, F(8)),
        ({"known_quantity": 3, "known_result": 7, "wanted_quantity": 2}, F(21, 2)),
        ({"known_quantity": 10, "known_result": 100, "wanted_quantity": 8}, F(125)),
    ],
    "rule_of_five": [
        (
            {"known_a": 1, "known_b": 100, "known_result": 5, "wanted_a": 12, "wanted_b": 16},
            F(48, 5),
        ),
        ({"known_a": 2, "known_b": 3, "known_result": 6, "wanted_a": 4, "wanted_b": 5}, F(20)),
        ({"known_a": 7, "known_b": 1, "known_result": 1, "wanted_a": 1, "wanted_b": 1}, F(1, 7)),
    ],
    "simple_interest": [
        ({"principal": 1000, "rate_percent": 5, "time": 2}, F(100)),
        ({"principal": 100, "rate_percent": "2.5", "time": "1/2"}, F(5, 4)),
        ({"principal": 500, "rate_percent": 0, "time": 3}, F(0)),
    ],
    "arithmetic_series_sum": [
        ({"first": 1, "difference": 1, "count": 100}, F(5050)),
        ({"first": 4, "difference": 5, "count": 7}, F(133)),
        ({"first": 10, "difference": -3, "count": 4}, F(22)),
    ],
    "triangle_area": [
        ({"base": 14, "height": 12}, F(84)),
        ({"base": 5, "height": 3}, F(15, 2)),
        ({"base": "1/3", "height": "1/5"}, F(1, 30)),
    ],
    "hypotenuse": [
        ({"side_a": 3, "side_b": 4}, F(5)),
        ({"side_a": "3/5", "side_b": "4/5"}, F(1)),
        ({"side_a": 1, "side_b": 1}, F(1414213, 1000000)),
    ],
}


def _run(name, facts):
    return run_computable(f"lilavati.{name}", 1, facts)


@pytest.mark.parametrize(
    "name, facts, value",
    [(name, facts, value) for name, cases in CASES.items() for facts, value in cases],
)
def test_known_results(name, facts, value):
    result = _run(name, facts)
    assert isinstance(result, ComputedResult)
    assert type(result.value) is F
    assert result.value == value
    assert result.steps


@pytest.mark.parametrize("name", CASES)
def test_each_step_has_a_code_with_its_values(name):
    assert get_computable(f"lilavati.{name}").unit_note_code
    for facts, _ in CASES[name]:
        result = _run(name, facts)
        assert len(result.step_codes) == len(result.steps)
        for text, step in zip(result.steps, result.step_codes, strict=True):
            assert step.code and step.values
            assert all(value in text for value in step.values.values())


def test_an_exact_root_and_a_near_root_have_different_codes():
    near = _run("hypotenuse", {"side_a": 1, "side_b": 1}).step_codes[-1]
    exact = _run("hypotenuse", {"side_a": 3, "side_b": 4}).step_codes[-1]
    assert (near.code, near.values["root"]) == ("near_square_root", "1414213/1000000")
    assert (exact.code, exact.values["root"]) == ("exact_square_root", "5")


def test_an_approximation_is_stated():
    assert "approximately" in _run("hypotenuse", {"side_a": 1, "side_b": 1}).steps[-1]
    assert "exactly" in _run("hypotenuse", {"side_a": 3, "side_b": 4}).steps[-1]


def test_a_float_fact_has_the_value_that_it_shows():
    assert _run("triangle_area", {"base": 0.1, "height": 2}).value == F(1, 10)


@pytest.mark.parametrize(
    "name, facts",
    [
        ("rule_of_three", {"known_quantity": 0, "known_result": 1, "wanted_quantity": 1}),
        ("inverse_rule_of_three", {"known_quantity": 1, "known_result": 1, "wanted_quantity": 0}),
        (
            "rule_of_five",
            {"known_a": 1, "known_b": "0/3", "known_result": 1, "wanted_a": 1, "wanted_b": 1},
        ),
    ],
)
def test_zero_divisor_gives_clear_error(name, facts):
    with pytest.raises(AppError, match="must not be zero") as error:
        _run(name, facts)
    assert error.value.status == 422


@pytest.mark.parametrize(
    "value",
    [
        "1e1000000000",
        "9" * 100_000,
        10**100,
        "1/0",
        "1/" + "9" * 50,
        1e300,
        float("nan"),
        float("inf"),
        True,
        "five",
        [1],
    ],
)
def test_a_bad_number_is_refused(value):
    with pytest.raises(AppError) as error:
        _run("triangle_area", {"base": value, "height": 2})
    assert (error.value.status, error.value.code) == (422, "computable_bad_input")


@pytest.mark.parametrize(
    "name, facts",
    [
        ("triangle_area", {"base": -1, "height": 2}),
        ("hypotenuse", {"side_a": 0, "side_b": 2}),
        ("arithmetic_series_sum", {"first": 1, "difference": 1, "count": "5/2"}),
        ("arithmetic_series_sum", {"first": 1, "difference": 1, "count": 0}),
        ("simple_interest", {"principal": -1, "rate_percent": 1, "time": 1}),
    ],
)
def test_a_value_out_of_range_is_refused(name, facts):
    with pytest.raises(AppError):
        _run(name, facts)


@pytest.mark.parametrize("empty", [None, "", "Not stated"])
def test_missing_input_is_listed(empty):
    facts = {"known_quantity": 5, "wanted_quantity": empty, "other": 1}
    assert _run("rule_of_three", facts) == ["known_result", "wanted_quantity"]


@pytest.mark.parametrize(
    "rule_id, version", [("lilavati.unknown", 1), ("lilavati.rule_of_three", 2)]
)
def test_an_unknown_rule_is_not_found(rule_id, version):
    with pytest.raises(AppError) as error:
        run_computable(rule_id, version, {})
    assert (error.value.status, error.value.code) == (409, "computable_not_found")


def test_same_id_and_version_cannot_register_two_times():
    class Inputs(BaseModel):
        pass

    register = computable(
        id="lilavati.rule_of_three", version=1, inputs=Inputs, unit_note="x", unit_note_code="x"
    )
    with pytest.raises(ValueError, match="registered"):
        register(lambda inputs: ComputedResult(F(0), []))


def test_an_error_names_the_wrong_inputs():
    for facts, fields in (
        ({"base": "five", "height": 2}, ["base"]),
        ({"base": -1, "height": "x"}, ["base", "height"]),
    ):
        with pytest.raises(AppError) as error:
            _run("triangle_area", facts)
        assert error.value.extra == {"fields": fields}


def test_a_zero_divisor_names_all_the_inputs():
    facts = {"known_quantity": 0, "known_result": 1, "wanted_quantity": 2}
    with pytest.raises(AppError) as error:
        _run("rule_of_three", facts)
    assert error.value.extra == {"fields": list(facts)}


def test_a_reference_has_an_id_and_a_version():
    rule = get_computable("lilavati.triangle_area")
    assert (rule.id, rule.version, rule.input_names) == (
        "lilavati.triangle_area",
        1,
        ["base", "height"],
    )
    assert "square" in rule.unit_note
    assert get_computable("lilavati.triangle_area@1") == rule
    for unknown in ("lilavati.triangle_area@2", "lilavati.triangle_area@x", "other", "@1", ""):
        assert get_computable(unknown) is None
