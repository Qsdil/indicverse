import { useTranslation } from "react-i18next";
import type { AnswerLabel, Coded, EngineAnswer, LineName, RuleResult, Statement } from "../api/engine";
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

/**
 * Give the function that shows an engine text in the language of the page. `nameOf` gives the name
 * of a fact. A text with no known code stays in English, for example in an old answer.
 */
export function useCodedText(nameOf: (fact: string) => string = (fact) => fact) {
  const { t, i18n } = useTranslation();
  return (coded: Coded | null | undefined, english: string): { text: string; lang?: "en" } => {
    if (!coded || !i18n.exists(`coded.${coded.code}`)) return { text: english, lang: "en" };
    const values = Object.entries(coded.values).map(([name, value]) => {
      if (!Array.isArray(value)) return [name, value];
      const names = value.map((one) => (name === "parts" ? t(`rule.lines.${one}`) : nameOf(one)));
      return [name, names.join(", ")];
    });
    return { text: t(`coded.${coded.code}`, Object.fromEntries(values) as Record<string, string>) };
  };
}

/** Give the function that names a line by its place, for example "steps.heat.why". */
export function useLineName() {
  const { t } = useTranslation();
  return (line: string): string => {
    if (line === "purpose") return t("steps.purpose");
    const material = /^materials\.(\d+)$/.exec(line);
    if (material) return t("steps.material", { number: material[1] });
    const step = /^steps\.([^.]+)\.(.+)$/.exec(line);
    if (step) {
      return t("steps.lineOf", { id: step[1], name: t(`steps.lines.${step[2]}`, { defaultValue: step[2] }) });
    }
    return t(`rule.lines.${line}`, { defaultValue: line });
  };
}

/** Give the language of an API text that has no language field, from most of its letters. */
export function textLang(text: string): "en" | "hi" {
  const hindi = text.match(/[\u0900-\u097f]/g)?.length ?? 0;
  return hindi > (text.match(/[a-z]/gi)?.length ?? 0) ? "hi" : "en";
}

export function ruleHandle({ code, version }: { code: string; version: number }): string {
  return `${code} v${version}`;
}

/** Give the id of the element that shows a verse of a rule. */
export const passageAnchor = (code: string, passageId: string) => `passage-${code}-${passageId}`;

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
