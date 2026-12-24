import { useTranslation } from "react-i18next";
import type { AnswerStep, RuleLine, RuleResult } from "../api/engine";
import { LabelMark, Mark } from "../components/LabelMark";
import { ProcedureList } from "../components/ProcedureList";
import { passageAnchor, textLang, useCodedText } from "../components/ruleText";
import { Calculation } from "../components/RuleTrace";

/** The fixed text of each procedure. It comes from the answer. */
export function ProcedureCaution({ text }: { text: string }) {
  return (
    <div role="note" className="safe-box">
      <p>
        <strong lang={textLang(text)}>{text}</strong>
      </p>
    </div>
  );
}

/**
 * Give the ids of the steps that the facts select with a decision. Start at the first step, and
 * obey each next step one time. A step that only follows in the list is not a selection.
 */
function selectedSteps(steps: AnswerStep[]): Set<string> {
  const selected = new Set<string>();
  const visited = new Set<string>();
  let step: AnswerStep | undefined = steps[0];
  while (step && !visited.has(step.id)) {
    const { id, next, next_step }: AnswerStep = step;
    visited.add(id);
    if (next_step !== null && next.length > 0) selected.add(next_step);
    step = steps.find((other) => other.id === next_step);
  }
  return selected;
}

interface ProcedureStepsProps {
  result: RuleResult;
  /** Give the question of a fact. */
  questionOf: (fact: string) => string;
}

/** A procedure of an answer: the caution, the purpose, the materials, and then the steps. */
export function ProcedureSteps({ result, questionOf }: ProcedureStepsProps) {
  const { t } = useTranslation();
  const codedText = useCodedText(questionOf);
  const { code, caution, purpose, materials, steps, passages } = result;
  if (steps.length === 0) return null;
  const selected = selectedSteps(steps);
  const idOf = (stepId: string) => `step-${code}-${stepId}`;

  function labelOf({ label, passage_item_id }: RuleLine) {
    const passage = passages.find(({ item_id }) => item_id === passage_item_id);
    return (
      <span className="mark-row">
        <LabelMark label={label} />
        {passage ? (
          <a className="rule-link" href={`#${passageAnchor(code, passage.item_id)}`}>
            {t("steps.openVerse", { ref: passage.ref })}
          </a>
        ) : null}
      </span>
    );
  }

  return (
    <>
      {caution ? <ProcedureCaution text={caution} /> : null}
      <ProcedureList
        purpose={purpose}
        materials={materials}
        steps={steps}
        labelOf={labelOf}
        idOf={idOf}
        nameOf={questionOf}
      >
        {({ id, computed, note, note_code, next, next_step }) => {
          const noteText = codedText(note_code, note ?? "");
          return (
            <>
              {selected.has(id) ? <Mark icon="check">{t("steps.selected")}</Mark> : null}
              {computed ? (
                <div className="rule-computed">
                  <p>
                    <strong>{t("steps.calculation", { value: computed.value })}</strong>
                  </p>
                  <Calculation computed={computed} />
                </div>
              ) : null}
              {note ? <p lang={noteText.lang}>{noteText.text}</p> : null}
              {next_step !== null && next.length > 0 ? (
                <p>
                  <a className="rule-link" href={`#${idOf(next_step)}`}>
                    {t("steps.next", { number: steps.findIndex((step) => step.id === next_step) + 1 })}
                  </a>
                </p>
              ) : null}
            </>
          );
        }}
      </ProcedureList>
    </>
  );
}
