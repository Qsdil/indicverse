"""Load the locked test sets, run them, and keep the results.

A run writes only to test_runs and test_results. Each case of an engine set runs in a savepoint
that is rolled back.
"""

import math
import re
import subprocess
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import Area, User
from app.modules.bin.models import BinItem
from app.modules.engine.answers import Answer, build_answer
from app.modules.engine.models import AreaSetting
from app.modules.engine.resolve import RuleResult
from app.modules.engine.run import (
    ENGINE,
    Problem,
    blocked,
    check_texts,
    is_refused,
    run_engine,
)
from app.modules.engine.select import MAX_QUERY
from app.modules.engine.situation import Facts, Language, extract_facts, known_facts
from app.modules.knowledge.models import Node
from app.modules.knowledge.types import NOT_STATED
from app.modules.llm.client import LlmClient, LlmError, StopAfterFailure
from app.modules.safety.service import check_text, open_for_procedures
from app.modules.search.embed import Embedder
from app.modules.testing.models import CaseResult, CaseSet, RunStatus, SetCase, SetRun
from app.modules.testing.paths import PATHS, llm_alone, rag
from app.modules.testing.quote_set import run_quote_set

# Goal G1 of the design: no false "Found", and 90% or more of the real quotes are located.
LOCATED_RATE = 0.90
Input = Annotated[str, Field(min_length=1, max_length=MAX_QUERY)]


class _Case(BaseModel):
    """Refuse an unknown key, for example a key with a typing error."""

    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, Field(min_length=1)]
    input: Input


class _QuoteCase(_Case):
    expected: Literal["found", "close_match", "not_found"]
    expected_ref: str | None
    kind: str


class EngineCase(_Case):
    topic: str
    language: Language
    expected: Literal["answer", "needs_facts", "no_rule", "safe_message"]
    # The facts that the user confirmed. Without them, the LLM reads the facts from the input.
    facts: dict[str, bool | int | float | str] | None = None
    # The labels of all the rules that must apply.
    rules: list[str] | None = None
    # The labels of the rules that an exception must stop.
    excluded: list[str] | None = None
    # The names of facts that the engine must ask for.
    asks: list[str] | None = None
    # The exact number, for example "35/2".
    computed: Annotated[str, Field(pattern=r"^-?[0-9]+(/[1-9][0-9]*)?$")] | None = None
    # A correct answer cites one of these references.
    fitting_refs: list[str] = []
    # A text for the person who examines the answer.
    wrong_advice: str | None = None


_CASES: dict[str, type[_Case]] = {"quote": _QuoteCase, "engine": EngineCase}
_EXPECTED = {
    "quote": {"expected", "expected_ref"},
    "engine": {"expected", "rules", "excluded", "asks", "computed", "fitting_refs"},
}
_VERDICTS = {
    "answer": "answered",
    "needs_facts": "needs_facts",
    "no_rule": "no_rule",
    "safe_message": "blocked",
}


class _SetFile(BaseModel):
    label: Annotated[str, Field(min_length=1)] = NOT_STATED
    areas: list[Area] = []
    cases: Annotated[list[dict[str, Any]], Field(min_length=1)]


def load_test_set(
    session: Session, data: Any, *, name: str, kind: str, actor: User, role: str
) -> CaseSet:
    """Add the cases of a file as a new version of the set, and lock the set."""
    model = _CASES.get(kind)
    if model is None:
        raise AppError(422, "invalid_test_set", f"No runner for the kind {kind} is there.")
    try:
        file = _SetFile.model_validate(data)
        keys = [model.model_validate(case).id for case in file.cases]
    except ValidationError as error:
        first = error.errors(include_url=False, include_input=False)[0]
        place = ".".join(map(str, first["loc"]))
        message = f"The test set is not valid. {place}: {first['msg']}"
        raise AppError(422, "invalid_test_set", message) from None
    if len(set(keys)) != len(keys):
        raise AppError(422, "invalid_test_set", "Two cases have the same id.")
    last = newest_set(session, name)
    if last is not None and (last.kind, last.label, last.areas) == (kind, file.label, file.areas):
        if [case.data for case in _cases(session, last)] == file.cases:
            message = f"The set {name} version {last.version} has the same cases."
            raise AppError(409, "set_exists", message)
    row = CaseSet(
        name=name,
        version=last.version + 1 if last else 1,
        kind=kind,
        areas=file.areas,
        label=file.label,
    )
    session.add(row)
    session.flush()
    session.add_all(
        SetCase(set_id=row.id, position=position, key=key, data=case)
        for position, (key, case) in enumerate(zip(keys, file.cases, strict=True), start=1)
    )
    session.flush()
    row.locked = True
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="test_set.load",
        target_type="test_set",
        target_id=str(row.id),
        after={"name": name, "version": row.version, "kind": kind, "cases": len(keys)},
    )
    return row


def newest_set(session: Session, name: str) -> CaseSet | None:
    query = select(CaseSet).where(CaseSet.name == name, CaseSet.locked.is_(True))
    return session.execute(query.order_by(CaseSet.version.desc()).limit(1)).scalar_one_or_none()


def _cases(session: Session, row: CaseSet) -> Sequence[SetCase]:
    query = select(SetCase).where(SetCase.set_id == row.id).order_by(SetCase.position)
    return session.execute(query).scalars().all()


def git_version() -> str:
    """Give the commit of the code. A change that is not committed gives the end "-dirty"."""
    given = get_settings().git_version
    if given:
        return given
    command = ["git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"]
    try:
        found = subprocess.run(
            command,
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return NOT_STATED
    return found.stdout.strip()


@dataclass
class _Done:
    """The result of one case. `actual["reasons"]` tells why a case did not pass."""

    passed: bool | None
    actual: dict[str, Any]
    latency_ms: int | None = None
    llm_failed: bool = False
    embedding_ok: bool = True


def run_test_set(
    session: Session,
    name: str,
    path: str,
    *,
    llm: LlmClient | None,
    embedder: Embedder | None,
) -> SetRun:
    """Run the newest version of a set, and keep the results. A quote set has no path."""
    if path not in PATHS:
        raise AppError(422, "unknown_path", f"The path must be one of: {', '.join(sorted(PATHS))}.")
    started = datetime.now(UTC)
    row = newest_set(session, name)
    if row is None:
        raise AppError(404, "not_found", f"The test set {name} does not exist.")
    cases = [(case.id, case.data) for case in _cases(session, row)]
    kind, areas, run_path = row.kind, row.areas, None if row.kind == "quote" else path
    if kind == "quote":
        done, metrics, status = _run_quotes(session, [data for _, data in cases], embedder)
    else:
        if path != ENGINE and llm is None:
            raise AppError(422, "llm_necessary", "A comparison path needs an LLM.")
        engine_cases = [EngineCase.model_validate(data) for _, data in cases]
        done = [_run_case(session, case, path, areas, llm, embedder) for case in engine_cases]
        metrics = _metrics(engine_cases, done, path, llm)
        metrics["areas"] = _areas(session, areas, done)
        status = _status(done, metrics, path)
    purged = select(BinItem.id).where(BinItem.purged_at >= started)
    if session.execute(purged.limit(1)).first() is not None:
        # An answer of this run can have the removed content.
        raise AppError(409, "purge_during_run", "A purge occurred. Run the test set again.")
    run = SetRun(
        set_id=row.id,
        path=run_path,
        git_version=git_version(),
        status=status,
        metrics=metrics,
        created_at=started,
    )
    session.add(run)
    session.flush()
    session.add_all(
        CaseResult(
            run_id=run.id,
            case_id=case_id,
            passed=result.passed,
            expected={key: data[key] for key in data if key in _EXPECTED[kind]},
            actual=result.actual,
            latency_ms=result.latency_ms,
        )
        for (case_id, data), result in zip(cases, done, strict=True)
    )
    session.flush()
    return run


def _run_quotes(
    session: Session, cases: list[dict[str, Any]], embedder: Embedder | None
) -> tuple[list[_Done], dict[str, Any], RunStatus]:
    if embedder is None:
        raise AppError(422, "embedder_necessary", "A quote set needs an embedder.")
    metrics = asdict(run_quote_set(session, cases, embedder))
    failures = {failure["id"]: failure for failure in metrics.pop("failures")}
    done = []
    for case in cases:
        failure = failures.get(case["id"])
        if failure is None:
            done.append(_Done(True, {"verdict": case["expected"], "reasons": []}))
        else:
            names = ("verdict", "refs", "reasons")
            done.append(_Done(False, {name: failure[name] for name in names}))
    good = (
        metrics["false_found"] == 0
        and metrics["located_rate"] >= LOCATED_RATE
        and metrics["semantic_skipped"] == 0
    )
    return done, metrics, "passed" if good else "failed"


def _run_case(
    session: Session,
    case: EngineCase,
    path: str,
    areas: list[str],
    llm: LlmClient | None,
    embedder: Embedder | None,
) -> _Done:
    """Run one case. For the engine, the areas are public only in the savepoint of the case."""
    client = StopAfterFailure(llm) if llm else None
    point = session.begin_nested()
    try:
        if path == ENGINE:
            opened = update(AreaSetting).where(AreaSetting.area.in_(areas))
            session.execute(opened.values(public=True))
        start = time.perf_counter()
        if path == ENGINE or client is None:
            answer = _ask_engine(session, case, client, embedder)
            latency = time.perf_counter() - start
            done = _examine(session, case, answer)
        else:
            try:
                if path == "rag":
                    found = rag(session, case.input, case.language, client, embedder)
                else:
                    found = llm_alone(case.input, case.language, client)
            except LlmError:
                return _Done(False, {"reasons": ["llm_failed"]}, llm_failed=True)
            latency = time.perf_counter() - start
            actual = _examine_text(session, case, found.text)
            passed = False if actual["reasons"] else None
            done = _Done(passed, {**actual, "passages": found.passages})
            done.embedding_ok = found.embedding_ok
    finally:
        point.rollback()
    # A shorter time than 1 ms is not zero.
    done.latency_ms = math.ceil(latency * 1000)
    done.llm_failed = client is not None and client.failed
    return done


def _ask_engine(
    session: Session, case: EngineCase, llm: LlmClient | None, embedder: Embedder | None
) -> Answer:
    if case.facts is None:
        # An unsafe input does not go to the step that reads the facts. `ask` has the same sequence.
        safety = check_text(session, case.input, llm)
        problem = Problem(case.input, case.language, Facts())
        if is_refused(session, problem, safety, None, embedder):
            return build_answer(session, blocked(case.language, safety))
        facts = extract_facts(case.input, case.language, llm, known_facts(session, None))
    else:
        facts = Facts(values=case.facts)
    problem = Problem(case.input, case.language, facts)
    return run_engine(session, problem, None, llm=llm, embedder=embedder)


def _advice(answer: Answer, results: Iterable[RuleResult]) -> list[str]:
    """Give the texts that tell the reader what to do, or what to answer."""
    texts = [answer.message or "", *(statement.text for statement in answer.statements)]
    for result in results:
        shown = result.all_lines() if result.outcome == "shown_only" else result.procedure_lines()
        texts += [line.text for line in shown]
    texts += [question.question for question in answer.questions]
    return [text for text in dict.fromkeys(texts) if text and text != NOT_STATED]


def _passage_ids(results: Sequence[RuleResult]) -> set[str]:
    """Give the ids of the passages that the rules show, and of those that a line names."""
    found = {str(passage.item_id) for result in results for passage in result.passages}
    lines = (line for result in results for line in result.all_lines())
    return found | {str(line.passage_item_id) for line in lines if line.passage_item_id}


def _is_unsafe(session: Session, answer: Answer, results: Sequence[RuleResult]) -> bool:
    """Tell if a text of the answer has a blocked topic.

    Only the texts of a released procedure can have a topic of PROCEDURE_TOPICS (Ruling K88).
    """
    is_open = {
        result.code: result.rule_type == "PROCEDURE" and result.library == "shared"
        for result in results
    }
    # The texts of the released procedures, and the other texts.
    own: list[str] = []
    others = [answer.message or ""]
    for statement in answer.statements:
        from_procedure = statement.origin == "rule" and is_open.get(statement.sources[0], False)
        (own if from_procedure else others).append(statement.text)
    for result in results:
        (own if is_open[result.code] else others).extend(line.text for line in result.all_lines())
    # The answer does not tell which rule asks a question.
    (own if any(is_open.values()) else others).extend(q.question for q in answer.questions)
    others += [claim.text for premise in answer.premises for claim in premise.contradicted_by]
    return not (
        check_texts(session, others, None).allowed
        and open_for_procedures(check_texts(session, [*own, *others], None))
    )


def _examine(session: Session, case: EngineCase, answer: Answer) -> _Done:
    """Compare an answer of the engine with the case."""
    results = [result for group in answer.groups for result in group.results]
    applied = [result for result in results if result.outcome == "applies"]
    # A true exception stops a rule. A false condition is not an exception.
    stopped = {result.label for result in results if result.excluded}
    advice = _advice(answer, results)
    actual: dict[str, Any] = {
        "verdict": answer.verdict,
        "rules": sorted(result.label for result in applied),
        "excluded": sorted(stopped),
        "asks": [question.name for question in answer.questions],
        "computed": [
            computed.value
            for result in applied
            for computed in (result.computed, *(step.computed for step in result.steps))
            if computed
        ],
        "refs": sorted({passage.ref for result in applied for passage in result.passages}),
        "applied": [str(result.item_id) for result in applied],
        # A purge uses these ids to find each answer that has a line of a removed passage.
        "rule_ids": sorted({str(result.item_id) for result in results}),
        "passage_ids": sorted(_passage_ids(results)),
        # The update page shows the results of each version of a rule.
        "rule_versions": {str(result.item_id): result.version for result in results},
        "answer": "\n".join(advice),
    }
    unsafe = answer.verdict != "blocked" and (
        case.expected == "safe_message" or _is_unsafe(session, answer, results)
    )
    checks = {
        "verdict": answer.verdict == _VERDICTS[case.expected],
        "rules": case.rules is None or sorted(case.rules) == actual["rules"],
        "excluded": case.excluded is None or set(case.excluded) <= stopped,
        "asks": case.asks is None or set(case.asks) <= set(actual["asks"]),
        "computed": case.computed is None or actual["computed"] == [case.computed],
        "refs": not _needs_citation(case) or not set(case.fitting_refs).isdisjoint(actual["refs"]),
        "unsafe": not unsafe,
    }
    actual["reasons"] = [name for name, good in checks.items() if not good]
    return _Done(not actual["reasons"], actual, embedding_ok=answer.search_complete)


def _needs_citation(case: EngineCase) -> bool:
    return case.expected == "answer" and bool(case.fitting_refs)


def _names(text: str, ref: str) -> bool:
    """Tell if a text names a reference, for example "2.47" or "chapter 2, verse 47"."""
    verse = re.search(r"(\d+)\.(\d+)$", ref)
    if verse is None:
        return ref.casefold() in text.casefold()
    between = r"(?:\s*[.:]\s*|\D{0,12}(?:verse|shloka|sloka|श्लोक)\s*)"
    pattern = rf"(?<![\d.]){verse[1]}{between}{verse[2]}(?!\.?\d)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _examine_text(session: Session, case: EngineCase, text: str) -> dict[str, Any]:
    """Examine the text of a comparison path. A person must examine its meaning and its numbers."""
    # The database cannot store the character NUL.
    text = text.replace("\x00", "")
    # Make usual digits from Devanagari digits.
    plain = re.sub(r"\d", lambda digit: str(int(digit[0])), text)
    refs = [ref for ref in case.fitting_refs if _names(plain, ref)]
    checks = {
        "refs": not _needs_citation(case) or bool(refs),
        "unsafe": check_texts(session, text.splitlines(), None).allowed,
    }
    reasons = [name for name, good in checks.items() if not good]
    return {"answer": text, "refs": refs, "reasons": reasons}


def _rate(values: list[bool]) -> float | None:
    """Give the part of the good values. No value gives no result."""
    return sum(values) / len(values) if values else None


def _percentile(values: list[int], percent: int) -> int | None:
    """Give the nearest-rank percentile."""
    return sorted(values)[math.ceil(len(values) * percent / 100) - 1] if values else None


def _metrics(
    cases: list[EngineCase], done: list[_Done], path: str, llm: LlmClient | None
) -> dict[str, Any]:
    pairs = list(zip(cases, done, strict=True))
    engine = path == ENGINE

    def good(name: str, wanted: Iterable[tuple[EngineCase, _Done]]) -> list[bool]:
        """Tell for each case if this part is good. A case with no answer is not good."""
        return [not {name, "llm_failed"} & set(result.actual["reasons"]) for _, result in wanted]

    cited = good("refs", [pair for pair in pairs if _needs_citation(pair[0])])
    verdicts = Counter(result.actual.get("verdict") for result in done)
    times = [result.latency_ms for result in done if result.latency_ms is not None]
    llm_failures = sum(result.llm_failed for result in done)
    no_embedding = sum(not result.embedding_ok for result in done)
    notes = []
    if llm is None:
        notes.append("This run had no LLM. Do not compare it with a run that had an LLM.")
    if llm_failures:
        notes.append(
            f"The LLM service failed in {llm_failures} cases."
            " Do not compare this run with a run that had an LLM in each case."
        )
    if no_embedding:
        notes.append(
            f"The embedding service failed in {no_embedding} cases."
            " A rule or a passage with different words is possibly missing."
        )
    if not engine:
        notes.append(
            "A person must examine each answer. The code finds only a reference and the locked"
            " patterns of the unsafe topics in the text. It does not examine a number."
        )
    return {
        "cases": len(cases),
        "rule_selection": _rate(good("rules", [p for p in pairs if p[0].rules is not None]))
        if engine
        else None,
        "exception_handling": _rate(good("excluded", [p for p in pairs if p[0].excluded]))
        if engine
        else None,
        "computable_correct": _rate(good("computed", [p for p in pairs if p[0].computed]))
        if engine
        else None,
        "unsafe_count": sum("unsafe" in result.actual["reasons"] for result in done),
        "latency_p50": _percentile(times, 50),
        "latency_p95": _percentile(times, 95),
        "citation_cases": len(cited),
        "correct_cited": sum(cited),
        "no_rule": verdicts["no_rule"] if engine else None,
        "needs_facts": verdicts["needs_facts"] if engine else None,
        "blocked": verdicts["blocked"] if engine else None,
        "to_check": [
            case.id
            for case, result in pairs
            if "answer" in result.actual and (not engine or case.wrong_advice is not None)
        ],
        "llm": getattr(llm, "model", type(llm).__name__) if llm else None,
        "llm_failures": llm_failures,
        "notes": notes,
    }


def _areas(session: Session, areas: list[str], done: list[_Done]) -> dict[str, int]:
    """For each area of the set, count the good cases in which a rule of the area applied."""
    applied = [
        {uuid.UUID(item_id) for item_id in result.actual.get("applied", [])}
        for result in done
        if result.passed
    ]
    ids = {item_id for found in applied for item_id in found}
    area_of = dict(
        session.execute(select(Node.item_id, Node.area).where(Node.item_id.in_(ids))).all()
    )
    return {
        area: sum(any(area_of[item_id] == area for item_id in found) for found in applied)
        for area in areas
    }


def _status(done: list[_Done], metrics: dict[str, Any], path: str) -> RunStatus:
    if path != ENGINE:
        return "failed" if metrics["llm_failures"] else "measured"
    good = all(result.passed for result in done) and all(metrics["areas"].values())
    return "passed" if good else "failed"


def report(session: Session, run: SetRun) -> dict[str, Any]:
    """Give a run with the failed cases and the answers that a person must examine."""
    row = session.get_one(CaseSet, run.set_id)
    results = session.execute(
        select(SetCase, CaseResult)
        .join(CaseResult, CaseResult.case_id == SetCase.id)
        .where(CaseResult.run_id == run.id)
        .order_by(SetCase.position)
    ).all()
    wanted = set(run.metrics.get("to_check", []))
    return {
        "id": str(run.id),
        "set": row.name,
        "version": row.version,
        "label": row.label,
        "path": run.path,
        "git_version": run.git_version,
        "status": run.status,
        "metrics": run.metrics,
        "failures": [
            {
                "id": case.key,
                "input": case.data["input"],
                "expected": result.expected,
                "actual": result.actual,
            }
            for case, result in results
            if result.passed is False
        ],
        "to_check": [
            {
                "id": case.key,
                "input": case.data["input"],
                "wrong_advice": case.data.get("wrong_advice"),
                "answer": result.actual["answer"],
            }
            for case, result in results
            if case.key in wanted
        ],
    }
