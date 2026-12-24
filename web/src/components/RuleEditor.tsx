import { useId } from "react";
import { useTranslation } from "react-i18next";
import { RULE_LINES, type RuleLine } from "../api/engine";
import type { SafetyFlag } from "../api/forge";
import { RULE_TYPES, type ItemData, type PassageRef } from "../api/knowledge";
import { NOT_STATED } from "../api/types";
import { CheckField, SelectField, TextField } from "../staff/Fields";
import type { StepError } from "../staff/stepErrors";
import { StepsEditor } from "../staff/StepsEditor";
import { ConditionEditor, ConditionText } from "./ConditionEditor";
import { LabelMark, Mark } from "./LabelMark";
import { EMPTY_PROCEDURE, factNames, isProcedure, needsFunction, needsType, refOf, type DataDraft } from "./ruleData";
import { ProcedureList } from "./ProcedureList";
import { RuleFields } from "./RuleFields";
import { useLineName, useRuleText } from "./ruleText";
import "./RuleEditor.css";
import "./RuleLines.css";

interface SafetyNoticeProps {
  /** The flags of the saved text. Without them, the server did not examine a text. */
  flags?: SafetyFlag[];
}

/** Tell the author which lines stop the use of an item (Ruling K44). */
export function SafetyNotice({ flags }: SafetyNoticeProps) {
  const { t } = useTranslation();
  const lineName = useLineName();
  const nameOf = (line: string) => {
    if (line === "label") return t("ruleEdit.nameLine");
    if (line === "school") return t("ruleEdit.school");
    if (line === "rule") return t("ruleEdit.together");
    const fact = /^needed_facts\.(.*)$/.exec(line);
    return fact ? t("ruleEdit.factLine", { name: fact[1] }) : lineName(line);
  };
  return (
    <div className="rule-notice" role="note">
      <Mark icon="info">{t("ruleEdit.safetyTitle")}</Mark>
      <p>{t("ruleEdit.safety")}</p>
      {flags?.length ? (
        <>
          <p>{t("ruleEdit.safetyFound")}</p>
          <ul aria-label={t("ruleEdit.safetyList")}>
            {flags.map(({ line, topics }) => (
              <li key={line}>
                <strong>{nameOf(line)}:</strong>{" "}
                {topics.map((topic) => t(`ruleEdit.topics.${topic}`, { defaultValue: topic })).join(", ")}
              </li>
            ))}
          </ul>
        </>
      ) : flags ? (
        <p>{t("ruleEdit.safetyNone")}</p>
      ) : null}
    </div>
  );
}

interface RuleEditorProps {
  draft: DataDraft;
  passages: PassageRef[];
  showErrors: boolean;
  /** The Rule Forge gives the evidence groups itself. */
  withGroups?: boolean;
  /** The steps of a procedure that the server refused. */
  stepErrors: StepError[];
  onChange: (draft: DataDraft) => void;
}

/** The verses that support an item. The verses of one group are all necessary. */
function EvidenceGroups({ groups, passages, onChange }: {
  groups: string[][];
  passages: PassageRef[];
  onChange: (groups: string[][]) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div role="group" aria-labelledby={id} className="condition">
      <h3 id={id}>{t("ruleEdit.evidence")}</h3>
      <p>{t("ruleEdit.evidenceHelp")}</p>
      {groups.map((group, index) => (
        <fieldset key={index} className="staff-tags">
          <legend>{t("ruleEdit.group", { number: index + 1 })}</legend>
          {passages.length === 0 ? <p>{t("ruleEdit.noVerses")}</p> : null}
          {passages.map(({ item_id, ref }) => (
            <CheckField
              key={item_id}
              label={ref}
              checked={group.includes(item_id)}
              onChange={(event) => {
                const next = event.target.checked ? [...group, item_id] : group.filter((other) => other !== item_id);
                onChange(groups.map((old, place) => (place === index ? next : old)));
              }}
            />
          ))}
        </fieldset>
      ))}
      <button type="button" className="button-secondary" onClick={() => onChange([...groups, []])}>
        {t("ruleEdit.addGroup")}
      </button>
    </div>
  );
}

/** The fields of the data of an item: the lines, and the parts of a rule. */
export function RuleEditor({ draft, passages, showErrors, withGroups = false, stepErrors, onChange }: RuleEditorProps) {
  const { t } = useTranslation();
  const id = useId();
  const { rule, groups } = draft;
  const setRule = (change: Partial<NonNullable<typeof rule>>) => {
    if (rule) onChange({ ...draft, rule: { ...rule, ...change } });
  };
  const noType = showErrors && rule !== null && needsType(rule);
  const noFunction = showErrors && rule !== null && needsFunction(rule);
  // The same rules as `apply_rule` in backend/app/modules/engine/apply.py.
  const unused = rule?.rule_type === "INTERPRETIVE" && (rule.condition_expr !== null || rule.exception_expr !== null);
  const noCondition = rule?.rule_type === "CONDITIONAL" && rule.condition_expr === null;
  const unusedSteps = rule !== null && !isProcedure(rule) && rule.procedure !== undefined;
  return (
    <>
      {rule ? (
        <div className="staff-fields">
          <SelectField
            label={t("ruleEdit.type")}
            value={rule.rule_type}
            onChange={(event) => setRule({ rule_type: event.target.value })}
            options={[
              ...(rule.rule_type ? [] : [{ value: "", text: t("staff.choose") }]),
              ...RULE_TYPES.map((value) => ({ value, text: t(`ruleEdit.types.${value}`) })),
            ]}
            aria-invalid={noType}
            aria-describedby={noType ? `${id}-type` : undefined}
          />
          <TextField
            label={t("ruleEdit.school")}
            placeholder={t("notStated")}
            value={rule.school}
            onChange={(event) => setRule({ school: event.target.value })}
          />
          {rule.rule_type === "COMPUTABLE" ? (
            <TextField
              label={t("ruleEdit.function")}
              optional={false}
              maxLength={200}
              spellCheck={false}
              autoComplete="off"
              value={rule.computable_id}
              onChange={(event) => setRule({ computable_id: event.target.value })}
              aria-invalid={noFunction}
              aria-describedby={noFunction ? `${id}-type` : undefined}
            />
          ) : null}
          {noType || noFunction ? (
            <p id={`${id}-type`} className="staff-error">
              {t(noType ? "ruleEdit.needsType" : "ruleEdit.needsFunction")}
            </p>
          ) : null}
        </div>
      ) : null}
      <RuleFields
        lines={draft.lines}
        passages={passages}
        showErrors={showErrors}
        onChange={(lines) => onChange({ ...draft, lines })}
      />
      {rule ? (
        <>
          <div role="status">
            {unused || noCondition ? <p>{t(unused ? "ruleEdit.unusedChecks" : "ruleEdit.noCondition")}</p> : null}
            {unusedSteps ? <p>{t("ruleEdit.unusedSteps")}</p> : null}
          </div>
          <ConditionEditor
            title={t("ruleEdit.condition")}
            value={rule.condition_expr}
            facts={factNames(draft.base)}
            showErrors={showErrors}
            onChange={(condition_expr) => setRule({ condition_expr })}
          />
          <ConditionEditor
            title={t("ruleEdit.exception")}
            value={rule.exception_expr}
            facts={factNames(draft.base)}
            showErrors={showErrors}
            onChange={(exception_expr) => setRule({ exception_expr })}
          />
          {isProcedure(rule) ? (
            <StepsEditor
              value={rule.procedure ?? EMPTY_PROCEDURE}
              onChange={(procedure) => setRule({ procedure })}
              errors={stepErrors}
              passages={passages}
              facts={factNames(draft.base)}
              showErrors={showErrors}
            />
          ) : null}
        </>
      ) : null}
      {withGroups && groups ? (
        <EvidenceGroups groups={groups} passages={passages} onChange={(next) => onChange({ ...draft, groups: next })} />
      ) : null}
    </>
  );
}

/** The data of an item for a person who only reads it. Each line shows its label. */
export function DataView({ type, data, passages }: { type: string; data: ItemData; passages: PassageRef[] }) {
  const { t } = useTranslation();
  const show = useRuleText();
  const names = type === "rule" || type === "claim" ? RULE_LINES : (["note"] as const);
  const conditions = [
    { name: "ruleEdit.condition", value: data.condition_expr },
    { name: "ruleEdit.exception", value: data.exception_expr },
  ];
  const labelOf = ({ label, passage_item_id }: RuleLine) => (
    <LabelMark
      label={label}
      reference={label === "TEXT" && passage_item_id ? refOf(passages, passage_item_id) : undefined}
    />
  );
  return (
    <>
      <dl className="rule-lines">
        {type === "rule" ? (
          <>
            <div>
              <dt>{t("ruleEdit.type")}</dt>
              <dd>{data.rule_type ? t(`ruleEdit.types.${data.rule_type}`) : t("notStated")}</dd>
            </div>
            <div>
              <dt>{t("ruleEdit.school")}</dt>
              <dd>{show(data.school)}</dd>
            </div>
            {data.computable_id ? (
              <div>
                <dt>{t("ruleEdit.function")}</dt>
                <dd translate="no">{data.computable_id}</dd>
              </div>
            ) : null}
          </>
        ) : null}
        {names.map((name) => {
          const line = data[name];
          return (
            <div key={name}>
              <dt>{t(name === "note" ? "ruleEdit.noteLine" : `rule.lines.${name}`)}</dt>
              <dd>
                <span className="rule-line-text">{show(line?.text)}</span>
                {line && line.text !== NOT_STATED ? labelOf(line) : null}
              </dd>
            </div>
          );
        })}
        {type === "rule"
          ? conditions.map(({ name, value }) => (
              <div key={name}>
                <dt>{t(name)}</dt>
                <dd>{value ? <ConditionText value={value} /> : t("condition.none")}</dd>
              </div>
            ))
          : null}
        {type === "rule" ? (
          <div>
            <dt>{t("ruleEdit.facts")}</dt>
            <dd translate="no">{factNames(data).join(", ") || t("notStated")}</dd>
          </div>
        ) : null}
        {type === "rule" || type === "claim" ? (
          <div>
            <dt>{t("ruleEdit.evidence")}</dt>
            <dd>
              {(data.evidence_groups ?? [])
                .map((group) => group.map((id) => refOf(passages, id)).join(" + "))
                .join("; ") || t("notStated")}
            </dd>
          </div>
        ) : null}
      </dl>
      {type === "rule" && isProcedure(data) ? (
        <ProcedureList purpose={data.purpose} materials={data.materials ?? []} steps={data.steps ?? []} labelOf={labelOf}>
          {({ computable_id }) =>
            computable_id ? (
              <p>
                {t("ruleEdit.function")}: <span translate="no">{computable_id}</span>
              </p>
            ) : null
          }
        </ProcedureList>
      ) : null}
    </>
  );
}
