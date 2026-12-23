import itertools

import pytest

from app.errors import AppError
from app.modules.engine.conditions import evaluate, validate_expr


# One leaf for each value: "t" is true, "f" is false, "u" is unknown (the fact is missing).
@pytest.fixture(autouse=True)
def clean_rate_counters():
    """Replace the fixture of tests/conftest.py. These tests need no database."""
    yield


LEAVES = {
    "true": {"exists": "a"},
    "false": {"exists": "nothing"},
    "unknown": {"eq": ["gone", 1]},
}
FACTS = {"a": 1}
VALUES = ["true", "false", "unknown"]


def value_of(expr, facts=FACTS):
    return evaluate(expr, facts).value


def test_leaves_have_the_expected_values():
    for name, leaf in LEAVES.items():
        assert value_of(leaf) == name


def all_table():
    for pair in itertools.product(VALUES, repeat=2):
        if "false" in pair:
            yield pair, "false"
        elif "unknown" in pair:
            yield pair, "unknown"
        else:
            yield pair, "true"


@pytest.mark.parametrize(("pair", "expected"), list(all_table()))
def test_all_truth_table(pair, expected):
    expr = {"all": [LEAVES[pair[0]], LEAVES[pair[1]]]}
    assert value_of(expr) == expected


def any_table():
    for pair in itertools.product(VALUES, repeat=2):
        if "true" in pair:
            yield pair, "true"
        elif "unknown" in pair:
            yield pair, "unknown"
        else:
            yield pair, "false"


@pytest.mark.parametrize(("pair", "expected"), list(any_table()))
def test_any_truth_table(pair, expected):
    expr = {"any": [LEAVES[pair[0]], LEAVES[pair[1]]]}
    assert value_of(expr) == expected


@pytest.mark.parametrize(
    ("inner", "expected"), [("true", "false"), ("false", "true"), ("unknown", "unknown")]
)
def test_not_truth_table(inner, expected):
    assert value_of({"not": LEAVES[inner]}) == expected


def test_all_with_a_false_part_is_false_when_another_part_is_unknown():
    outcome = evaluate({"all": [LEAVES["unknown"], LEAVES["false"]]}, FACTS)
    assert outcome.value == "false"
    # The field "missing" lists each missing fact that the check found, also for a false result.
    assert outcome.missing == {"gone"}


def test_any_with_a_true_part_is_true_when_another_part_is_unknown():
    outcome = evaluate({"any": [LEAVES["unknown"], LEAVES["true"]]}, FACTS)
    assert outcome.value == "true"
    assert outcome.missing == {"gone"}


def test_missing_fact_gives_unknown():
    for expr in (
        {"eq": ["x", 1]},
        {"in": ["x", [1, 2]]},
        {"lt": ["x", 1]},
        {"gt": ["x", 1]},
    ):
        outcome = evaluate(expr, {})
        assert outcome.value == "unknown"
        assert outcome.missing == {"x"}
        assert outcome.trace[0].reason == "fact_missing"


def test_a_null_fact_is_a_missing_fact():
    outcome = evaluate({"eq": ["x", 1]}, {"x": None})
    assert outcome.value == "unknown"
    assert outcome.missing == {"x"}


def test_exists_is_never_unknown():
    assert value_of({"exists": "x"}, {}) == "false"
    assert value_of({"exists": "x"}, {"x": None}) == "false"
    assert value_of({"exists": "x"}, {"x": 0}) == "true"
    assert evaluate({"exists": "x"}, {}).missing == set()


def test_comparisons_give_the_expected_values():
    facts = {"n": 5, "s": "abc", "f": 2.5}
    assert value_of({"eq": ["s", "abc"]}, facts) == "true"
    assert value_of({"eq": ["s", "abd"]}, facts) == "false"
    assert value_of({"in": ["s", ["x", "abc"]]}, facts) == "true"
    assert value_of({"in": ["s", ["x", "y"]]}, facts) == "false"
    assert value_of({"lt": ["n", 6]}, facts) == "true"
    assert value_of({"lt": ["n", 5]}, facts) == "false"
    assert value_of({"gt": ["f", 2]}, facts) == "true"
    assert value_of({"gt": ["f", 2.5]}, facts) == "false"


def test_wrong_type_gives_unknown_with_reason():
    for fact in ("text", True, [1], {"a": 1}, float("nan"), float("inf")):
        outcome = evaluate({"lt": ["x", 5]}, {"x": fact})
        assert outcome.value == "unknown"
        assert outcome.missing == set()
        assert outcome.trace[0].reason == "type_mismatch"
        outcome = evaluate({"gt": ["x", 5]}, {"x": fact})
        assert outcome.value == "unknown"


def test_a_bool_is_not_a_number_and_true_is_not_one():
    assert value_of({"eq": ["x", 1]}, {"x": True}) == "unknown"
    assert value_of({"eq": ["x", True]}, {"x": 1}) == "unknown"
    assert value_of({"in": ["x", [1]]}, {"x": True}) == "unknown"
    assert value_of({"eq": ["x", True]}, {"x": True}) == "true"
    assert value_of({"in": ["x", [1, True]]}, {"x": True}) == "true"
    assert value_of({"in": ["x", [1, False]]}, {"x": True}) == "false"


def test_an_integer_equals_the_same_float():
    assert value_of({"eq": ["x", 1]}, {"x": 1.0}) == "true"


def test_evaluate_does_not_raise_for_odd_facts():
    odd = [[1], {"a": 1}, (1, 2), object(), b"x", float("nan")]
    for fact in odd:
        for expr in (
            {"eq": ["x", 1]},
            {"in": ["x", [1, "a"]]},
            {"lt": ["x", 1]},
            {"gt": ["x", 1]},
            {"exists": "x"},
        ):
            assert evaluate(expr, {"x": fact}).value in VALUES


def test_trace_lists_each_comparison():
    expr = {"all": [{"eq": ["a", 1]}, {"not": {"lt": ["b", 3]}}, {"exists": "c"}]}
    outcome = evaluate(expr, {"a": 1, "b": 2})
    assert [(step.path, step.op, step.fact, step.value) for step in outcome.trace] == [
        ("all[0]", "eq", "a", "true"),
        ("all[1].not", "lt", "b", "true"),
        ("all[2]", "exists", "c", "false"),
    ]
    assert outcome.value == "false"


def test_trace_of_a_single_leaf_has_an_empty_path():
    outcome = evaluate({"eq": ["a", 1]}, {"a": 1})
    assert outcome.trace[0].path == ""


def bad_path(expr):
    with pytest.raises(AppError) as caught:
        validate_expr(expr)
    assert caught.value.status == 422
    assert caught.value.code == "invalid_condition"
    return caught.value.extra["path"]


def test_valid_expressions_pass():
    validate_expr(
        {
            "all": [
                {"any": [{"eq": ["a", "x"]}, {"in": ["b", [1, "y", True]]}]},
                {"not": {"gt": ["c", 1.5]}},
            ]
        }
    )


def test_unknown_operator_is_rejected():
    assert bad_path({"xor": [1, 2]}) == ""
    assert bad_path({"all": [{"exists": "a"}, {"near": ["a", 1]}]}) == "all[1]"


@pytest.mark.parametrize(
    "expr",
    [
        [],
        "text",
        None,
        {},
        {"eq": ["a", 1], "lt": ["a", 2]},
        {"eq": ["a"]},
        {"eq": "a"},
        {"eq": ["", 1]},
        {"eq": [3, 1]},
        {"eq": ["a", None]},
        {"eq": ["a", [1]]},
        {"eq": ["a", float("nan")]},
        {"in": ["a", "abc"]},
        {"in": ["a", []]},
        {"in": ["a", [[1]]]},
        {"lt": ["a", "5"]},
        {"lt": ["a", True]},
        {"gt": ["a", float("inf")]},
        {"exists": 5},
        {"exists": ""},
        {"not": []},
        {"all": []},
        {"any": []},
        {"all": {"exists": "a"}},
    ],
)
def test_malformed_expressions_are_rejected(expr):
    bad_path(expr)


def test_the_path_shows_the_place_in_the_expression():
    assert bad_path({"all": [{"exists": "a"}, {"not": {"lt": ["a", "x"]}}]}) == "all[1].not"
    assert bad_path({"any": [{"all": []}]}) == "any[0]"


def test_deep_expression_is_rejected():
    ok = {"exists": "a"}
    for _ in range(9):
        ok = {"not": ok}
    validate_expr(ok)  # depth 10
    too_deep = {"not": ok}  # depth 11
    bad_path(too_deep)
    with pytest.raises(AppError):
        evaluate(too_deep, {})


def test_very_deep_expression_gives_the_error_not_a_recursion_error():
    expr = {"exists": "a"}
    for _ in range(50_000):
        expr = {"not": expr}
    bad_path(expr)


def test_expression_with_too_many_parts_is_rejected():
    leaf = {"exists": "a"}
    validate_expr({"all": [leaf] * 199})  # 200 parts
    bad_path({"all": [leaf] * 200})  # 201 parts


def test_evaluate_rejects_an_invalid_expression():
    with pytest.raises(AppError):
        evaluate({"xor": []}, {})


def test_wrong_type_in_eq_gives_unknown_so_that_not_does_not_apply():
    outcome = evaluate({"not": {"eq": ["age", 5]}}, {"age": "5"})
    assert outcome.value == "unknown"
    assert outcome.missing == set()
    assert outcome.trace[0].reason == "type_mismatch"
    assert value_of({"eq": ["age", "5"]}, {"age": 5}) == "unknown"


@pytest.mark.parametrize("fact", [[1], {"a": 1}, float("nan"), float("inf"), float("-inf")])
def test_an_invalid_fact_gives_unknown_in_eq_and_in(fact):
    for expr in ({"eq": ["x", 1]}, {"in": ["x", [1, 2]]}, {"eq": ["x", "a"]}):
        outcome = evaluate(expr, {"x": fact})
        assert outcome.value == "unknown"
        assert outcome.trace[0].reason == "type_mismatch"


def test_in_with_a_wrong_type_fact():
    # An equal item gives true. No equal item and an item of the same kind gives false.
    assert value_of({"in": ["x", [1, "a"]]}, {"x": "a"}) == "true"
    assert value_of({"in": ["x", [1, "a"]]}, {"x": "b"}) == "false"
    # No item has the kind of the fact: unknown.
    outcome = evaluate({"in": ["x", [1, 2]]}, {"x": "1"})
    assert outcome.value == "unknown"
    assert outcome.trace[0].reason == "type_mismatch"


def test_a_very_large_integer_does_not_raise():
    big = 10**400
    assert value_of({"lt": ["x", 5]}, {"x": big}) == "false"
    assert value_of({"gt": ["x", 5]}, {"x": big}) == "true"
    assert value_of({"gt": ["x", 1.5]}, {"x": big}) == "true"
    assert value_of({"lt": ["x", 1.5]}, {"x": -big}) == "true"
    assert value_of({"eq": ["x", big]}, {"x": big}) == "true"
    assert value_of({"eq": ["x", 1.5]}, {"x": big}) == "false"
    assert value_of({"in": ["x", [1, big]]}, {"x": big}) == "true"
    assert value_of({"lt": ["x", big]}, {"x": 5}) == "true"
    assert value_of({"gt": ["x", big]}, {"x": 2.5}) == "false"
    assert value_of({"eq": ["x", big]}, {"x": 1.5}) == "false"


def test_a_very_large_integer_is_a_valid_value():
    big = 10**400
    validate_expr({"lt": ["x", big]})
    validate_expr({"eq": ["x", big]})
    validate_expr({"in": ["x", [big, 1]]})


def test_a_long_in_list_is_rejected():
    validate_expr({"in": ["fact", list(range(200))]})
    with pytest.raises(AppError) as error:
        validate_expr({"in": ["fact", list(range(201))]})
    assert error.value.code == "invalid_condition"


def test_the_trace_has_the_expected_value():
    expr = {"all": [{"gt": ["age", 18]}, {"in": ["role", ["a", "b"]]}, {"exists": "age"}]}
    assert [step.expected for step in evaluate(expr, {}).trace] == [18, ["a", "b"], None]
