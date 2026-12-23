import { useTranslation } from "react-i18next";
import type { AnswerLabel, LineName, RuleResult } from "../api/engine";
import { LabelMark, Mark } from "./LabelMark";
import { isSample, isStated, ruleHandle, useRuleText } from "./ruleText";
import "./RuleLines.css";

interface RuleLinesProps {
  result: RuleResult;
  names: readonly LineName[];
  /** Give the label of the answer for a line. Without it, the line shows its own label. */
  labelOf?: (name: LineName) => AnswerLabel | undefined;
}

/** Some lines of a rule. A line without a text shows "Not stated". */
export function RuleLines({ result, names, labelOf }: RuleLinesProps) {
  const { t } = useTranslation();
  const show = useRuleText();
  return (
    <dl className="rule-lines">
      {names.map((name) => {
        const line = result.lines[name];
        const passage = result.passages.find(({ item_id }) => item_id === line?.passage_item_id);
        const label = labelOf?.(name) ?? line?.label;
        return (
          <div key={name}>
            <dt>{t(`rule.lines.${name}`)}</dt>
            <dd>
              <span className="rule-line-text">{show(line?.text)}</span>
              {label && isStated(result, name) ? (
                <LabelMark label={label} reference={label === "TEXT" ? passage?.ref : undefined} />
              ) : null}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

/** The code of a rule. It opens the full rule below the answer. */
export function RuleLink({ rule }: { rule: RuleResult }) {
  return (
    <a className="rule-link" href={`#rule-${rule.code}`} translate="no">
      {ruleHandle(rule)}
    </a>
  );
}

/** The states of a rule that the reader must know. */
export function RuleMarks({ result }: { result: RuleResult }) {
  const { t } = useTranslation();
  return (
    <>
      {isSample(result.label) ? <Mark icon="info">{t("rule.sample")}</Mark> : null}
      {result.library === "personal" ? <Mark icon="person">{t("rule.personal")}</Mark> : null}
      {result.outcome === "shown_only" ? <Mark icon="text">{t("rule.readOnly")}</Mark> : null}
      {result.marks.map((mark) => (
        <Mark key={mark} icon="clock" tone="pending">
          {t(`rule.marks.${mark}`)}
        </Mark>
      ))}
    </>
  );
}
