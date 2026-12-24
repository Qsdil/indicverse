import { useId, useRef } from "react";
import { useTranslation } from "react-i18next";
import type { FactKind, FactValue } from "../api/engine";
import { SelectField, TextField } from "../staff/Fields";
import {
  changeOp,
  emptyCheck,
  emptyValue,
  GROUP_OPS,
  height,
  isGroup,
  LEAF_OPS,
  MAX_DEPTH,
  MAX_VALUES,
  onlyLeaf,
  usedValues,
  writeCondition,
  writeValue,
  type Condition,
  type ConditionDraft,
  type GroupOp,
  type LeafDraft,
  type LeafOp,
  type ValueDraft,
} from "./conditions";
import "./RuleEditor.css";

const KINDS: FactKind[] = ["text", "number", "bool"];
// The same number as MAX_FACT_NAME in backend/app/modules/engine/conditions.py.
const MAX_FACT_NAME = 200;

interface ValueFieldProps {
  label: string;
  value: ValueDraft;
  /** The id of the error text, if the value is not correct. */
  errorId?: string;
  onChange: (value: ValueDraft) => void;
}

function ValueField({ label, value, errorId, onChange }: ValueFieldProps) {
  const { t } = useTranslation();
  const invalid = { "aria-invalid": errorId !== undefined, "aria-describedby": errorId };
  if (value.kind === "bool") {
    return (
      <SelectField
        label={label}
        value={value.entry}
        onChange={(event) => onChange({ ...value, entry: event.target.value })}
        options={[
          { value: "", text: t("staff.choose") },
          { value: "yes", text: t("ask.facts.yes") },
          { value: "no", text: t("ask.facts.no") },
        ]}
        {...invalid}
      />
    );
  }
  return (
    <TextField
      label={label}
      optional={false}
      value={value.entry}
      inputMode={value.kind === "number" ? "decimal" : undefined}
      autoComplete="off"
      onChange={(event) => onChange({ ...value, entry: event.target.value })}
      {...invalid}
    />
  );
}

interface LeafProps {
  draft: LeafDraft;
  factList: string;
  showErrors: boolean;
  onChange: (draft: LeafDraft) => void;
}

function Leaf({ draft, factList, showErrors, onChange }: LeafProps) {
  const { t } = useTranslation();
  const errorId = useId();
  const addValue = useRef<HTMLButtonElement>(null);
  const { op, fact } = draft;
  const values = usedValues(draft);
  const isNumber = op === "lt" || op === "gt";
  const wrong = showErrors && !writeCondition(draft).ok;
  const errorOf = (value: ValueDraft) => (wrong && writeValue(value) === undefined ? errorId : undefined);
  const noFact = wrong && fact.trim() === "";
  // The values that the check does not use stay.
  const setValues = (next: ValueDraft[]) =>
    onChange({ ...draft, values: [...next, ...draft.values.slice(values.length)] });
  const put = (index: number, value: ValueDraft) =>
    setValues(values.map((old, place) => (place === index ? value : old)));
  return (
    <>
      <div className="condition-fields">
        <TextField
          label={t("condition.fact")}
          optional={false}
          list={factList}
          maxLength={MAX_FACT_NAME}
          autoComplete="off"
          spellCheck={false}
          value={fact}
          aria-invalid={noFact}
          aria-describedby={noFact ? errorId : undefined}
          onChange={(event) => onChange({ ...draft, fact: event.target.value })}
        />
        {op === "exists" || isNumber ? null : (
          <SelectField
            label={t("condition.kind")}
            value={values[0].kind}
            onChange={(event) => {
              const kind = event.target.value as FactKind;
              // A text can also be a number. A "Yes" is not a text of the user.
              setValues(
                values.map((value) =>
                  kind === "bool" || value.kind === "bool" ? emptyValue(kind) : { ...value, kind },
                ),
              );
            }}
            options={KINDS.map((value) => ({ value, text: t(`condition.kinds.${value}`) }))}
          />
        )}
        {op === "exists"
          ? null
          : values.map((value, index) => (
              <ValueField
                key={index}
                label={op === "in" ? t("condition.valueNumber", { number: index + 1 }) : t("condition.value")}
                value={value}
                errorId={errorOf(value)}
                onChange={(next) => put(index, next)}
              />
            ))}
      </div>
      {op === "in" ? (
        <div className="staff-actions">
          <button
            ref={addValue}
            type="button"
            className="button-secondary"
            disabled={values.length >= MAX_VALUES}
            onClick={() => setValues([...values, emptyValue(values[0].kind)])}
          >
            {t("condition.addValue")}
          </button>
          {values.length > 1 ? (
            <button
              type="button"
              className="button-secondary"
              onClick={() => {
                if (values.length === 2) addValue.current?.focus();
                setValues(values.slice(0, -1));
              }}
            >
              {t("condition.removeValue", { number: values.length })}
            </button>
          ) : null}
        </div>
      ) : null}
      {wrong ? (
        <p id={errorId} className="staff-error">
          {t("condition.incomplete")}
        </p>
      ) : null}
    </>
  );
}

interface NodeProps {
  draft: ConditionDraft;
  depth: number;
  factList: string;
  showErrors: boolean;
  onChange: (draft: ConditionDraft) => void;
  onRemove?: () => void;
}

function ConditionNode({ draft, depth, factList, showErrors, onChange, onRemove }: NodeProps) {
  const { t } = useTranslation();
  const add = useRef<HTMLButtonElement>(null);
  // A change must not remove a check of the user, and it must not pass the limit of the engine.
  const canWrap = depth + height(draft) <= MAX_DEPTH;
  const canUnwrap = onlyLeaf(draft) !== null;
  const isPossible = (op: GroupOp | LeafOp) => {
    if (!(GROUP_OPS as readonly string[]).includes(op)) return canUnwrap;
    return canWrap || (isGroup(draft) && (op !== "not" || draft.items.length === 1));
  };
  const items = isGroup(draft) ? draft.items : [];
  const setItems = (next: ConditionDraft[]) => {
    if (isGroup(draft)) onChange({ ...draft, items: next });
  };
  return (
    <>
      <SelectField
        label={t("condition.op")}
        value={draft.op}
        data-op={draft.op}
        onChange={(event) => onChange(changeOp(draft, event.target.value as GroupOp | LeafOp))}
        options={[...LEAF_OPS, ...GROUP_OPS].map((op) => ({
          value: op,
          text: t(`condition.ops.${op}`),
          disabled: !isPossible(op),
        }))}
      />
      {isGroup(draft) ? (
        <div className="condition-items">
          {items.map((item, index) => (
            <div key={index} role="group" aria-label={t("condition.number", { number: index + 1 })} className="condition-node">
              <ConditionNode
                draft={item}
                depth={depth + 1}
                factList={factList}
                showErrors={showErrors}
                onChange={(next) => setItems(items.map((old, place) => (place === index ? next : old)))}
                onRemove={
                  items.length > 1
                    ? () => {
                        add.current?.focus();
                        setItems(items.filter((_, place) => place !== index));
                      }
                    : undefined
                }
              />
            </div>
          ))}
          {draft.op === "not" ? null : (
            <button ref={add} type="button" className="button-secondary" onClick={() => setItems([...items, emptyCheck()])}>
              {t("condition.add")}
            </button>
          )}
        </div>
      ) : (
        <Leaf draft={draft} factList={factList} showErrors={showErrors} onChange={onChange} />
      )}
      {onRemove ? (
        <button type="button" className="button-secondary" onClick={onRemove}>
          {t("condition.remove")}
        </button>
      ) : null}
    </>
  );
}

interface ConditionEditorProps {
  title: string;
  value: ConditionDraft | null;
  /** The names of known facts, as suggestions. */
  facts: string[];
  /** Mark each part that is not complete. */
  showErrors: boolean;
  onChange: (draft: ConditionDraft | null) => void;
}

/** A condition as a tree of controls. The user writes no code. */
export function ConditionEditor({ title, value, facts, showErrors, onChange }: ConditionEditorProps) {
  const { t } = useTranslation();
  const id = useId();
  const box = useRef<HTMLFieldSetElement>(null);
  return (
    <fieldset ref={box} className="condition" tabIndex={-1}>
      <legend>{title}</legend>
      <datalist id={id}>
        {facts.map((name) => (
          <option key={name} value={name} />
        ))}
      </datalist>
      {value === null ? (
        <>
          <p>{t("condition.none")}</p>
          <button
            type="button"
            className="button-secondary"
            aria-label={`${t("condition.add")}: ${title}`}
            onClick={() => {
              box.current?.focus();
              onChange(emptyCheck());
            }}
          >
            {t("condition.add")}
          </button>
        </>
      ) : (
        <ConditionNode
          draft={value}
          depth={1}
          factList={id}
          showErrors={showErrors}
          onChange={onChange}
          onRemove={() => {
            box.current?.focus();
            onChange(null);
          }}
        />
      )}
    </fieldset>
  );
}

/** A condition in words, for a person who only reads it. */
export function ConditionText({ value, nameOf = (fact) => fact }: { value: Condition; nameOf?: (fact: string) => string }) {
  const { t } = useTranslation();
  const show = (item: FactValue | FactValue[]): string => {
    if (Array.isArray(item)) return item.map(show).join(", ");
    return typeof item === "boolean" ? t(item ? "ask.facts.yes" : "ask.facts.no") : String(item);
  };
  if ("all" in value || "any" in value || "not" in value) {
    const op = "all" in value ? "all" : "any" in value ? "any" : "not";
    const items = "all" in value ? value.all : "any" in value ? value.any : [value.not];
    return (
      <>
        <span>{t(`condition.ops.${op}`)}:</span>
        <ul className="condition-text">
          {items.map((item, index) => (
            <li key={index}>
              <ConditionText value={item} nameOf={nameOf} />
            </li>
          ))}
        </ul>
      </>
    );
  }
  // A fact can have its question as the name.
  const start = (fact: string) => (nameOf(fact).endsWith("?") ? nameOf(fact) : `${nameOf(fact)}:`);
  if ("exists" in value) return <span>{`${start(value.exists)} ${t("trace.exists")}`}</span>;
  const [op, [fact, expected]] = Object.entries(value)[0] as [string, [string, FactValue | FactValue[]]];
  return <span>{`${start(fact)} ${t(`trace.${op}`, { value: show(expected) })}`}</span>;
}
