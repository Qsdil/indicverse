import { useId, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { STEP_LINES, type ProcedureStep, type RuleLine } from "../api/engine";
import { NOT_STATED } from "../api/types";
import { ConditionText } from "./ConditionEditor";
import { useRuleText } from "./ruleText";
import "./ProcedureList.css";
import "./RuleLines.css";

const OTHER_LINES = STEP_LINES.filter((name) => name !== "action");

interface ProcedureListProps<Step extends ProcedureStep> {
  purpose: RuleLine | null | undefined;
  materials: RuleLine[];
  steps: Step[];
  /** Give the label of a line that has a text. */
  labelOf: (line: RuleLine) => ReactNode;
  /** Give more data about a step. It shows below the action. */
  children?: (step: Step) => ReactNode;
  /** Give the id of the element of a step, for a link to it. */
  idOf?: (stepId: string) => string;
  /** Give the text for the name of a fact. */
  nameOf?: (fact: string) => string;
}

/** The purpose, the materials, and the steps of a procedure, only for reading. */
export function ProcedureList<Step extends ProcedureStep>({
  purpose,
  materials,
  steps,
  labelOf,
  children,
  idOf,
  nameOf,
}: ProcedureListProps<Step>) {
  const { t } = useTranslation();
  const show = useRuleText();
  const id = useId();
  const text = (line: RuleLine | null | undefined) => (
    <>
      <span className="rule-line-text">{show(line?.text)}</span>
      {line && line.text !== NOT_STATED ? labelOf(line) : null}
    </>
  );
  const numberOf = (stepId: string) => steps.findIndex((step) => step.id === stepId) + 1;
  return (
    <div className="procedure">
      <dl className="rule-lines">
        <div>
          <dt>{t("steps.purpose")}</dt>
          <dd>{text(purpose)}</dd>
        </div>
      </dl>
      <div>
        <p id={`${id}-materials`} className="procedure-title">
          {t("steps.materials")}
        </p>
        {materials.length === 0 ? (
          <p>{t("notStated")}</p>
        ) : (
          <ul aria-labelledby={`${id}-materials`}>
            {materials.map((material, index) => (
              <li key={index}>
                <div className="procedure-line">{text(material)}</div>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div>
        <p id={`${id}-steps`} className="procedure-title">
          {t("steps.title")}
        </p>
        <ol className="procedure-steps" aria-labelledby={`${id}-steps`}>
          {steps.map((step) => (
            <li key={step.id} id={idOf?.(step.id)} tabIndex={idOf ? -1 : undefined}>
              <div className="procedure-line procedure-action">{text(step.action)}</div>
              {children?.(step)}
              <dl className="rule-lines">
                {OTHER_LINES.map((name) => (
                  <div key={name}>
                    <dt>{t(`steps.lines.${name}`)}</dt>
                    <dd>{text(step[name])}</dd>
                  </div>
                ))}
                {step.next.length > 0 ? (
                  <div>
                    <dt>{t("steps.decisions")}</dt>
                    <dd>
                      <ul>
                        {step.next.map(({ condition_expr, go_to }, index) => (
                          <li key={index}>
                            <ConditionText value={condition_expr} nameOf={nameOf} />{" "}
                            <span className="procedure-then">{t("steps.then", { number: numberOf(go_to) })}</span>
                          </li>
                        ))}
                      </ul>
                    </dd>
                  </div>
                ) : null}
              </dl>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
