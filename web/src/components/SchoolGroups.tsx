import { useId } from "react";
import { useTranslation } from "react-i18next";
import type { Conflict, EngineAnswer, LineName, RuleResult } from "../api/engine";
import { ProcedureSteps } from "../reader/ProcedureSteps";
import { LabelMark } from "./LabelMark";
import { RuleLines, RuleLink, RuleMarks } from "./RuleLines";
import { answerLabel, computedStatement, isRemoved, isStated, ruleHandle, useRuleText } from "./ruleText";
import "./SchoolGroups.css";

const ADVICE_LINES: LineName[] = ["do", "do_not", "how", "exception"];
// The reader must see the condition, because the application did not check it.
const READING_LINES: LineName[] = ["condition", "exception", "do", "do_not", "how", "what", "why"];

interface AdviceProps {
  answer: EngineAnswer;
  result: RuleResult;
  names: LineName[];
  questionOf: (fact: string) => string;
}

const readingId = (code: string) => `reading-${code}`;

function Advice({ answer, result, names, questionOf }: AdviceProps) {
  const { t } = useTranslation();
  const computed = computedStatement(answer, result);
  return (
    <div className="advice" id={result.outcome === "shown_only" ? readingId(result.code) : undefined}>
      <h5 className="advice-name">
        {result.label} <RuleLink rule={result} />
      </h5>
      <div className="mark-row">
        <RuleMarks result={result} />
      </div>
      {computed ? (
        <div>
          <p className="advice-result">{computed.text}</p>
          <LabelMark label={computed.label} />
        </div>
      ) : null}
      <RuleLines
        result={result}
        // The steps tell what to do, so an advice line with no text does not show beside them.
        names={result.steps.length > 0 && result.outcome === "applies" ? names.filter((name) => isStated(result, name)) : names}
        labelOf={(name) => answerLabel(answer, result, name)}
      />
      <ProcedureSteps result={result} questionOf={questionOf} />
      {result.exceptions.length > 0 ? (
        <p>{t("answer.exceptionRules", { codes: result.exceptions.join(", ") })}</p>
      ) : null}
    </div>
  );
}

/** A rule that the application did not check. Its advice shows only in the rules to read. */
function UncheckedRule({ result }: { result: RuleResult }) {
  const { t } = useTranslation();
  return (
    <div className="advice">
      <h5 className="advice-name">{result.label}</h5>
      <div className="mark-row">
        <RuleMarks result={result} />
      </div>
      <p>{t("answer.notChecked")}</p>
      <a className="rule-link" href={`#${readingId(result.code)}`}>
        {t("answer.goToReading", { rule: ruleHandle(result) })}
      </a>
    </div>
  );
}

interface Pair extends Conflict {
  school: string;
}

/** Tell which rules do not agree. The API gives each pair two times. */
function Disagreement({ text, pairs }: { text: string; pairs: Pair[] }) {
  const { t } = useTranslation();
  const show = useRuleText();
  const shown = pairs.filter(
    (pair, index) =>
      !pairs.slice(0, index).some((old) => old.rule === pair.other_rule && old.other_rule === pair.rule),
  );
  if (shown.length === 0) return null;
  return (
    <div className="disagreement">
      <p className="disagreement-title">{text}</p>
      <ul>
        {shown.map((pair) => (
          <li key={`${pair.rule} ${pair.other_rule}`}>
            {t("answer.pair", {
              rule: pair.rule,
              school: show(pair.school),
              otherRule: pair.other_rule,
              otherSchool: show(pair.other_school),
            })}
          </li>
        ))}
      </ul>
    </div>
  );
}

interface SchoolGroupsProps {
  answer: EngineAnswer;
  /** The rules that the application applied, or the rules that it only shows. */
  outcome: "applies" | "shown_only";
  /** Give the question of a fact. */
  questionOf: (fact: string) => string;
}

/** One group for each school. Two schools stand side by side, and none is merged. */
export function SchoolGroups({ answer, outcome, questionOf }: SchoolGroupsProps) {
  const { t } = useTranslation();
  const show = useRuleText();
  const id = useId();
  const reading = outcome === "shown_only";
  const codesOf = (outcomes: string[]) =>
    new Set(
      answer.groups
        .flatMap(({ results }) => results)
        .filter((result) => outcomes.includes(result.outcome) && !isRemoved(result))
        .map(({ code }) => code),
    );
  const codes = codesOf([outcome]);
  if (codes.size === 0) return null;
  // A pair with a rule that applies and a rule to read shows in the two sections.
  const others = codesOf(["applies", "shown_only"]);
  const pairs = answer.groups
    .flatMap(({ school, conflicts_with }) => conflicts_with.map((pair) => ({ ...pair, school })))
    .filter(
      ({ rule, other_rule }) =>
        others.has(rule) && others.has(other_rule) && (codes.has(rule) || codes.has(other_rule)),
    );
  const inConflict = new Set(pairs.flatMap(({ rule, other_rule }) => [rule, other_rule]));
  // In "What to do", a rule to read stands beside the rule that it does not agree with.
  const isShown = (result: RuleResult) =>
    !isRemoved(result) &&
    (result.outcome === outcome ||
      (!reading && result.outcome === "shown_only" && inConflict.has(result.code)));
  const groups = answer.groups
    .map((group) => ({ ...group, results: group.results.filter(isShown) }))
    .filter(({ results }) => results.length > 0);
  const inSchool = pairs.filter((pair) => pair.school === pair.other_school);
  return (
    <section className="answer-part" aria-labelledby={id}>
      <h3 id={id}>{t(reading ? "answer.reading" : "answer.advice")}</h3>
      {reading ? <p className="reading-help">{t("answer.readingHelp")}</p> : null}
      <Disagreement
        text={t("answer.schoolsDisagree")}
        pairs={pairs.filter((pair) => pair.school !== pair.other_school)}
      />
      <Disagreement text={t("answer.rulesDisagree")} pairs={inSchool} />
      <div className="side-by-side">
        {groups.map(({ school, results }, index) => (
          <div key={school} role="group" aria-labelledby={`${id}-${index}`} className="school">
            <h4 id={`${id}-${index}`}>{t("answer.school", { school: show(school) })}</h4>
            <div className={inSchool.some((pair) => pair.school === school) ? "side-by-side" : "school-rules"}>
              {results.map((result) =>
                result.outcome === outcome ? (
                  <Advice
                    key={result.item_id}
                    answer={answer}
                    result={result}
                    names={reading ? READING_LINES : ADVICE_LINES}
                    questionOf={questionOf}
                  />
                ) : (
                  <UncheckedRule key={result.item_id} result={result} />
                ),
              )}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

/** The exceptions that are true, for example a danger. They come before each advice. */
export function FirstWarnings({ answer }: { answer: EngineAnswer }) {
  const { t } = useTranslation();
  const id = useId();
  const show = useRuleText();
  const excluded = answer.groups
    .flatMap(({ results }) => results)
    .filter((result) => result.excluded && !isRemoved(result) && isStated(result, "exception"));
  if (excluded.length === 0) return null;
  // Many rules can have the same exception text. It shows one time, with each rule that has it.
  const texts = [...new Set(excluded.map((result) => result.lines.exception!.text))];
  return (
    <div role="note" className="safe-box" aria-labelledby={id}>
      <h3 id={id}>{t("answer.readFirst")}</h3>
      {texts.map((text) => (
        <div key={text}>
          <p>{show(text)}</p>
          <ul className="warning-rules">
            {excluded
              .filter((result) => result.lines.exception!.text === text)
              .map((result) => (
                <li key={result.item_id} className="mark-row">
                  <RuleLink rule={result} />
                  <LabelMark
                    label={answerLabel(answer, result, "exception") ?? result.lines.exception!.label}
                  />
                  <RuleMarks result={result} />
                </li>
              ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
