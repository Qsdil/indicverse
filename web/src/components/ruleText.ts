import { useTranslation } from "react-i18next";
import type { AnswerLabel, EngineAnswer, LineName, RuleResult, Statement } from "../api/engine";
import { NOT_STATED } from "../api/types";

// The API sends this text for a line whose passage a person removed.
const REFERENCE_REMOVED = "reference removed";

/** Give the function that shows a text of a rule. A source text stays unchanged. */
export function useRuleText() {
  const { t } = useTranslation();
  return (text: string | undefined): string => {
    if (text === undefined || text === NOT_STATED) return t("notStated");
    return text === REFERENCE_REMOVED ? t("rule.referenceRemoved") : text;
  };
}

export function isStated(result: RuleResult, name: LineName): boolean {
  const text = result.lines[name]?.text;
  return text !== undefined && text !== NOT_STATED;
}

/** The API has no field for a sample. The name of each sample rule tells it. */
export function isSample(label: string): boolean {
  return /\(sample\)/i.test(label);
}

/** Give the language of an API text that has no language field, from most of its letters. */
export function textLang(text: string): "en" | "hi" {
  const hindi = text.match(/[\u0900-\u097f]/g)?.length ?? 0;
  return hindi > (text.match(/[a-z]/gi)?.length ?? 0) ? "hi" : "en";
}

export function ruleHandle({ code, version }: { code: string; version: number }): string {
  return `${code} v${version}`;
}

export function isRemoved(result: RuleResult): boolean {
  return result.marks.includes("rule removed");
}

function ruleStatements(answer: EngineAnswer, result: RuleResult): Statement[] {
  return answer.statements.filter(
    ({ origin, sources }) => origin === "rule" && sources[0] === result.code,
  );
}

/** Give the label that the answer has for a line of a rule. */
export function answerLabel(
  answer: EngineAnswer,
  result: RuleResult,
  name: LineName,
): AnswerLabel | undefined {
  const text = result.lines[name]?.text;
  return ruleStatements(answer, result).find((statement) => statement.text === text)?.label;
}

/** Give the statement with the result of a calculation. It is not a line of the rule. */
export function computedStatement(answer: EngineAnswer, result: RuleResult): Statement | undefined {
  if (result.computed === null) return undefined;
  const lines = Object.values(result.lines).map(({ text }) => text);
  return ruleStatements(answer, result).find(({ text }) => !lines.includes(text));
}
