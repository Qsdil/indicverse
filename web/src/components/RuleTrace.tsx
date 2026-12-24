import { useTranslation } from "react-i18next";
import type { Computed, FactValue, RuleResult, TraceStep } from "../api/engine";
import { Mark, type IconName } from "./LabelMark";
import { textLang, useCodedText } from "./ruleText";
import "./RuleTrace.css";

const RESULT_ICONS: Record<TraceStep["value"], IconName> = {
  true: "check",
  false: "cross",
  unknown: "question",
};

/** Tell if the rule needs that the comparison is false. */
function isOpposite(path: string): boolean {
  return path.split(".").filter((part) => part.startsWith("not")).length % 2 === 1;
}

/** The steps and the unit of a calculation. */
export function Calculation({ computed }: { computed: Computed }) {
  const codedText = useCodedText();
  const unitCode = computed.unit_note_code;
  const unit = codedText(unitCode ? { code: unitCode, values: {} } : null, computed.unit_note);
  return (
    <>
      <ol>
        {computed.steps.map((english, index) => {
          const { text, lang } = codedText(computed.step_codes[index], english);
          return (
            <li key={index} lang={lang}>
              {text}
            </li>
          );
        })}
      </ol>
      <p lang={unit.lang}>{unit.text}</p>
    </>
  );
}

interface RuleTraceProps {
  result: RuleResult;
  /** Give the question of a fact. */
  questionOf: (fact: string) => string;
}

/** The check list of a rule: each fact, its comparison, and the result. Then the calculation. */
export function RuleTrace({ result, questionOf }: RuleTraceProps) {
  const { t } = useTranslation();
  const { trace, computed } = result;

  function show(value: FactValue | FactValue[] | null): string {
    if (Array.isArray(value)) return value.map(show).join(", ");
    if (value === null) return t("notStated");
    if (typeof value === "boolean") return t(value ? "ask.facts.yes" : "ask.facts.no");
    return String(value);
  }

  return (
    <>
      {trace.length === 0 ? (
        <p>{t("trace.none")}</p>
      ) : (
        <table className="rule-trace">
          <caption>{t("trace.title")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("trace.fact")}</th>
              <th scope="col">{t("trace.comparison")}</th>
              <th scope="col">{t("trace.result")}</th>
            </tr>
          </thead>
          <tbody>
            {trace.map((step) => (
              <tr key={`${step.part} ${step.path}`}>
                <th scope="row">
                  <span lang={textLang(questionOf(step.fact))}>{questionOf(step.fact)}</span>
                  <span className="rule-trace-more">{t("trace.given", { value: show(step.given) })}</span>
                </th>
                <td>
                  {t(`trace.${step.op}`, { value: show(step.expected) })}
                  {isOpposite(step.path) ? (
                    <span className="rule-trace-more">{t("trace.opposite")}</span>
                  ) : null}
                  {step.part === "exception" ? (
                    <span className="rule-trace-more">{t("trace.exception")}</span>
                  ) : null}
                </td>
                <td>
                  <Mark icon={RESULT_ICONS[step.value]}>{t(`trace.${step.value}`)}</Mark>
                  {step.reason ? (
                    <span className="rule-trace-more">{t(`trace.${step.reason}`)}</span>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {computed ? (
        <div className="rule-computed">
          <p className="rule-trace-title">{t("trace.computed")}</p>
          <Calculation computed={computed} />
        </div>
      ) : null}
    </>
  );
}
