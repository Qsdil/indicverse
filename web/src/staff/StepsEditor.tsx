import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { STEP_LINES, type StepLineName } from "../api/engine";
import type { PassageRef } from "../api/knowledge";
import { ConditionEditor } from "../components/ConditionEditor";
import { emptyCheck } from "../components/conditions";
import {
  EMPTY_LINE,
  emptyStep,
  isOpenBranch,
  needsAction,
  needsPassage,
  needsTarget,
  type BranchDraft,
  type ProcedureDraft,
  type StepDraft,
} from "../components/ruleData";
import { LineField } from "../components/RuleFields";
import { SelectField, TextField } from "./Fields";
import { LeaveQuestion } from "./LeaveWarning";
import { DoneText } from "./PageParts";
import type { StepError } from "./stepErrors";
import "./StepsEditor.css";

// The limits of RuleData and ProcedureStep in backend/app/modules/knowledge/types.py.
const MAX_STEPS = 100;
const MAX_MATERIALS = 100;
const MAX_BRANCHES = 50;
/** The part of an action that shows in the list of the steps. */
const MAX_NAME = 60;

const OTHER_LINES = STEP_LINES.filter((name) => name !== "action");
const isLine = (field: string): field is StepLineName => (STEP_LINES as readonly string[]).includes(field);

const hasText = ({ lines, computable_id, next }: StepDraft) =>
  Object.values(lines).some(({ text }) => text.trim()) || computable_id.trim() !== "" || next.length > 0;

/** Give an id that no step has. The user does not write it. */
function newId(steps: StepDraft[]): string {
  let number = steps.length + 1;
  while (steps.some(({ id }) => id === `step-${number}`)) number += 1;
  return `step-${number}`;
}

interface PartProps {
  passages: PassageRef[];
  /** The names of known facts, as suggestions. */
  facts: string[];
  /** Mark each part that is not complete. */
  showErrors: boolean;
}

interface BranchProps extends Omit<PartProps, "passages"> {
  branch: BranchDraft;
  steps: StepDraft[];
  /** The number of the decision and of its step. */
  number: number;
  stepNumber: number;
  refused: boolean;
  onChange: (branch: BranchDraft) => void;
  onRemove: () => void;
}

/** One decision after a step: a condition, and the step that follows if it is true. */
function Branch({ branch, steps, number, stepNumber, facts, showErrors, refused, onChange, onRemove }: BranchProps) {
  const { t } = useTranslation();
  const id = useId();
  const noTarget = needsTarget(branch, steps);
  const error = refused
    ? t("steps.error.decision", { number: stepNumber })
    : showErrors && noTarget
      ? t("steps.error.goTo")
      : null;
  return (
    <fieldset className="condition condition-node">
      <legend>{t("steps.decision", { number })}</legend>
      <ConditionEditor
        title={t("steps.condition")}
        value={branch.condition}
        facts={facts}
        showErrors={showErrors}
        onChange={(condition) => onChange({ ...branch, condition })}
      />
      {showErrors && branch.condition === null ? <p className="staff-error">{t("steps.error.condition")}</p> : null}
      <SelectField
        label={t("steps.goTo")}
        value={noTarget ? "" : branch.go_to}
        onChange={(event) => onChange({ ...branch, go_to: event.target.value })}
        options={[
          { value: "", text: t("staff.choose") },
          ...steps.map((step, index) => ({
            value: step.id,
            text: t("steps.stepText", {
              number: index + 1,
              text: step.lines.action.text.trim().slice(0, MAX_NAME) || t("notStated"),
            }),
          })),
        ]}
        aria-invalid={error !== null}
        aria-describedby={error ? `${id}-error` : undefined}
      />
      {error ? (
        <p id={`${id}-error`} className="staff-error">
          {error}
        </p>
      ) : null}
      <button type="button" className="button-secondary" onClick={onRemove}>
        {t("steps.removeDecision", { decision: number, number: stepNumber })}
      </button>
    </fieldset>
  );
}

interface StepFieldsProps extends PartProps {
  step: StepDraft;
  steps: StepDraft[];
  number: number;
  /** The errors of the server for this step. */
  errors: StepError[];
  open: boolean;
  onOpen: () => void;
  onChange: (step: StepDraft) => void;
  /** Move the focus to a part of this step. */
  onFocus: (part: string) => void;
}

/** The fields of one step. The action always shows. The other parts show after a click. */
function StepFields({ step, steps, number, errors, passages, facts, showErrors, open, onOpen, onChange, onFocus }: StepFieldsProps) {
  const { t } = useTranslation();
  const id = useId();
  const { lines, next } = step;
  const lineField = (name: StepLineName) => (
    <LineField
      key={name}
      name={t(`steps.lines.${name}`)}
      line={lines[name]}
      passages={passages}
      showErrors={showErrors}
      error={
        errors.some(({ field }) => field === name)
          ? t("steps.error.text", { number })
          : name === "action" && showErrors && needsAction(step)
            ? t("steps.error.action", { number })
            : undefined
      }
      onChange={(line) => onChange({ ...step, lines: { ...lines, [name]: line } })}
    />
  );
  const stated = [
    ...OTHER_LINES.filter((name) => lines[name].text.trim()).map((name) => t(`steps.lines.${name}`)),
    ...(step.computable_id.trim() ? [t("ruleEdit.function")] : []),
    ...(next.length > 0 ? [t("steps.decisions")] : []),
  ];
  const noFunction = errors.some(({ field }) => field === "computable_id");
  const setNext = (branches: BranchDraft[]) => onChange({ ...step, next: branches });
  return (
    <>
      <div className="line-fields" data-part="action">
        {lineField("action")}
      </div>
      <button type="button" className="button-secondary" aria-expanded={open} aria-controls={open ? id : undefined} onClick={onOpen}>
        {t("steps.more", { number })}
      </button>
      {open ? (
        <div id={id} className="line-fields">
          {OTHER_LINES.map(lineField)}
          <TextField
            label={t("ruleEdit.function")}
            maxLength={200}
            spellCheck={false}
            autoComplete="off"
            value={step.computable_id}
            onChange={(event) => onChange({ ...step, computable_id: event.target.value })}
            aria-invalid={noFunction}
            aria-describedby={noFunction ? `${id}-function` : undefined}
          />
          {noFunction ? (
            <p id={`${id}-function`} className="staff-error">
              {t("ruleEdit.error.function")}
            </p>
          ) : null}
          <div className="condition">
            <strong>{t("steps.decisions")}</strong>
            <p>{t("steps.help")}</p>
            {next.map((branch, index) => (
              <Branch
                key={index}
                branch={branch}
                steps={steps}
                number={index + 1}
                stepNumber={number}
                facts={facts}
                showErrors={showErrors}
                refused={errors.some(({ field, branch: place }) => field === "next" && place === index)}
                onChange={(changed) => setNext(next.map((old, place) => (place === index ? changed : old)))}
                onRemove={() => {
                  setNext(next.filter((_, place) => place !== index));
                  onFocus("decision");
                }}
              />
            ))}
            <button
              type="button"
              data-part="decision"
              className="button-secondary"
              disabled={next.length >= MAX_BRANCHES}
              onClick={() => setNext([...next, { condition: emptyCheck(), go_to: "" }])}
            >
              {t("steps.addDecision", { number })}
            </button>
          </div>
        </div>
      ) : stated.length > 0 ? (
        <p>{t("steps.stated", { parts: stated.join(", ") })}</p>
      ) : null}
    </>
  );
}

interface StepsEditorProps extends PartProps {
  value: ProcedureDraft;
  onChange: (value: ProcedureDraft) => void;
  /** The steps that the server refused. */
  errors: StepError[];
}

/** The purpose, the materials, and the steps of a procedure. */
export function StepsEditor({ value, onChange, errors, passages, facts, showErrors }: StepsEditorProps) {
  const { t } = useTranslation();
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const { purpose, materials, steps } = value;
  const [open, setOpen] = useState<string[]>([]);
  const [removing, setRemoving] = useState<string | null>(null);
  const [moved, setMoved] = useState<string | null>(null);
  // The places that can take the focus after a change. The first one that is possible gets it.
  const [focus, setFocus] = useState<string[]>([]);

  useEffect(() => {
    for (const place of focus) {
      const element = box.current?.querySelector<HTMLElement>(place);
      if (element) {
        element.focus();
        return;
      }
    }
  }, [focus]);

  const isWrong = (step: StepDraft) =>
    errors.some((error) => error.step === step && error.field !== "action") ||
    (showErrors &&
      (OTHER_LINES.some((name) => needsPassage(step.lines[name])) ||
        step.next.some((branch) => isOpenBranch(branch, steps))));
  // An error in a hidden part opens its step. The step stays open after the correction.
  const hidden = steps.filter((step) => !open.includes(step.id) && isWrong(step));
  if (hidden.length > 0) setOpen([...open, ...hidden.map((step) => step.id)]);

  const setSteps = (next: StepDraft[]) => onChange({ ...value, steps: next });
  const button = (stepId: string, part: string) => `[data-step="${stepId}"] [data-part="${part}"]:not(:disabled)`;

  function add() {
    const step = emptyStep(newId(steps));
    setMoved(null);
    setSteps([...steps, step]);
    setFocus([`[data-step="${step.id}"] [data-part="action"] textarea`]);
  }

  function move(index: number, by: 1 | -1) {
    const next = [...steps];
    const [step] = next.splice(index, 1);
    next.splice(index + by, 0, step);
    setSteps(next);
    setMoved(t("steps.moved", { number: index + by + 1, total: steps.length }));
    const parts = by === 1 ? ["down", "up"] : ["up", "down"];
    setFocus(parts.map((part) => button(step.id, part)));
  }

  function remove(index: number) {
    const { id: gone } = steps[index];
    const rest = steps.filter((_, place) => place !== index);
    // A decision for the removed step has no step now. The user must select a new one.
    const isGone = ({ go_to }: BranchDraft) => go_to === gone;
    setSteps(
      rest.map((step) =>
        step.next.some(isGone)
          ? { ...step, next: step.next.map((branch) => (isGone(branch) ? { ...branch, go_to: "" } : branch)) }
          : step,
      ),
    );
    setRemoving(null);
    setMoved(null);
    const near = rest[index] ?? rest.at(-1);
    setFocus(near ? [button(near.id, "remove")] : ['[data-part="add"]']);
  }

  const noStep = showErrors && steps.length === 0;
  return (
    <div ref={box} className="steps-editor">
      <LineField
        name={t("steps.purpose")}
        line={purpose}
        passages={passages}
        showErrors={showErrors}
        onChange={(line) => onChange({ ...value, purpose: line })}
      />
      <h3>{t("steps.materials")}</h3>
      {materials.map((material, index) => (
        <LineField
          key={index}
          name={t("steps.material", { number: index + 1 })}
          line={material}
          passages={passages}
          showErrors={showErrors}
          onChange={(line) => onChange({ ...value, materials: materials.map((old, place) => (place === index ? line : old)) })}
        />
      ))}
      <button
        type="button"
        className="button-secondary"
        disabled={materials.length >= MAX_MATERIALS}
        onClick={() => onChange({ ...value, materials: [...materials, EMPTY_LINE] })}
      >
        {t("steps.addMaterial")}
      </button>
      <h3>{t("steps.title")}</h3>
      {steps.map((step, index) => {
        const number = index + 1;
        return (
          <fieldset key={step.id} data-step={step.id} className="condition condition-node">
            <legend>
              {t("steps.step", { number })}{" "}
              <span className="staff-muted" translate="no">
                {step.id}
              </span>
            </legend>
            <StepFields
              step={step}
              steps={steps}
              number={number}
              // A field that the page does not show has its error at the action.
              errors={errors
                .filter((error) => error.step === step)
                .map((error) =>
                  isLine(error.field) || error.field === "computable_id" || error.branch !== null
                    ? error
                    : { ...error, field: "action" },
                )}
              passages={passages}
              facts={facts}
              showErrors={showErrors}
              open={open.includes(step.id)}
              onOpen={() =>
                setOpen(open.includes(step.id) ? open.filter((other) => other !== step.id) : [...open, step.id])
              }
              onChange={(changed) => setSteps(steps.map((old) => (old.id === step.id ? changed : old)))}
              onFocus={(part) => setFocus([button(step.id, part)])}
            />
            <div className="staff-actions">
              <button
                type="button"
                data-part="up"
                className="button-secondary"
                disabled={index === 0}
                onClick={() => move(index, -1)}
              >
                {t("steps.up", { number })}
              </button>
              <button
                type="button"
                data-part="down"
                className="button-secondary"
                disabled={number === steps.length}
                onClick={() => move(index, 1)}
              >
                {t("steps.down", { number })}
              </button>
              <button
                type="button"
                data-part="remove"
                className="button-danger"
                onClick={() => (hasText(step) ? setRemoving(step.id) : remove(index))}
              >
                {t("steps.remove", { number })}
              </button>
            </div>
            {removing === step.id ? (
              <LeaveQuestion
                title={t("steps.removeQuestion", { number })}
                stay={t("steps.keep")}
                leave={t("steps.removeIt")}
                onStay={() => {
                  setRemoving(null);
                  setFocus([button(step.id, "remove")]);
                }}
                onLeave={() => remove(index)}
              />
            ) : null}
          </fieldset>
        );
      })}
      <DoneText>{moved}</DoneText>
      {noStep ? (
        <p id={`${id}-none`} className="staff-error">
          {t("steps.error.noStep")}
        </p>
      ) : null}
      <button
        type="button"
        data-part="add"
        className="button-secondary"
        disabled={steps.length >= MAX_STEPS}
        aria-describedby={noStep ? `${id}-none` : undefined}
        onClick={add}
      >
        {t("steps.add")}
      </button>
    </div>
  );
}
