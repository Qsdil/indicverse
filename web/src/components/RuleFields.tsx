import { useId } from "react";
import { useTranslation } from "react-i18next";
import type { LineLabel, RuleLine } from "../api/engine";
import type { PassageRef } from "../api/knowledge";
import { SelectField } from "../staff/Fields";
import { LabelMark } from "./LabelMark";
import { needsPassage, refOf, type DataLine, type Lines } from "./ruleData";
import "./RuleEditor.css";

const LABELS: LineLabel[] = ["TEXT", "COMMENTATOR", "INFERENCE"];
// The maximum length of LineText in backend/app/modules/knowledge/types.py.
const MAX_LINE = 10_000;

interface LineFieldProps {
  name: string;
  line: RuleLine;
  passages: PassageRef[];
  showErrors: boolean;
  /** Why the text is not correct. */
  error?: string;
  onChange: (line: RuleLine) => void;
}

/** One line: its text, its label, and its verse. */
export function LineField({ name, line, passages, showErrors, error, onChange }: LineFieldProps) {
  const { t } = useTranslation();
  const id = useId();
  const wrong = showErrors && needsPassage(line);
  const passage = line.passage_item_id;
  const known = passage === null || passages.some(({ item_id }) => item_id === passage);
  const verses = known ? passages : [...passages, { item_id: passage, ref: passage }];
  return (
    <div role="group" aria-labelledby={id} className="line-field">
      <label id={id} htmlFor={`${id}-text`}>
        {name}
      </label>
      <textarea
        id={`${id}-text`}
        rows={2}
        maxLength={MAX_LINE}
        placeholder={t("notStated")}
        value={line.text}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-text-error` : undefined}
        onChange={(event) => onChange({ ...line, text: event.target.value })}
      />
      {error ? (
        <p id={`${id}-text-error`} className="staff-error">
          {error}
        </p>
      ) : null}
      <div className="line-source">
        <SelectField
          label={t("ruleEdit.label")}
          value={line.label}
          onChange={(event) => onChange({ ...line, label: event.target.value as LineLabel })}
          options={LABELS.map((value) => ({ value, text: t(`labels.${value}`) }))}
        />
        <SelectField
          label={t("ruleEdit.verse")}
          value={passage ?? ""}
          onChange={(event) => onChange({ ...line, passage_item_id: event.target.value || null })}
          options={[
            { value: "", text: t("ruleEdit.noVerse") },
            ...verses.map(({ item_id, ref }) => ({ value: item_id, text: ref })),
          ]}
          aria-invalid={wrong}
          aria-describedby={wrong ? `${id}-error` : undefined}
        />
        {line.text.trim() ? (
          <LabelMark
            label={line.label}
            reference={line.label === "TEXT" && passage !== null ? refOf(passages, passage) : undefined}
          />
        ) : null}
      </div>
      {wrong ? (
        <p id={`${id}-error`} className="staff-error">
          {t("ruleEdit.needsVerse")}
        </p>
      ) : null}
    </div>
  );
}

interface RuleFieldsProps {
  lines: Lines;
  /** The verses that a line can refer to. */
  passages: PassageRef[];
  showErrors: boolean;
  onChange: (lines: Lines) => void;
}

/** The lines of an item. A rule and a claim have 12 lines. */
export function RuleFields({ lines, passages, showErrors, onChange }: RuleFieldsProps) {
  const { t } = useTranslation();
  return (
    <div className="line-fields">
      {(Object.keys(lines) as DataLine[]).map((name) => (
        <LineField
          key={name}
          name={t(name === "note" ? "ruleEdit.noteLine" : `rule.lines.${name}`)}
          line={lines[name]!}
          passages={passages}
          showErrors={showErrors}
          onChange={(line) => onChange({ ...lines, [name]: line })}
        />
      ))}
    </div>
  );
}
