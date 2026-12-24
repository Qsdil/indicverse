import { useEffect, useEffectEvent, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import { CONNECTIONS, type Connection, type ForgeConflict, type ForgeDraft } from "../api/forge";
import { EMPTY_LINE } from "../components/ruleData";
import { RuleEditor, SafetyNotice } from "../components/RuleEditor";
import { LineField } from "../components/RuleFields";
import { SelectField, TextField } from "./Fields";
import { beforeSteps, DRAFTS, FORGE_ERRORS, hasOwnRule, readEdit, statedTexts, writeEdit, type Edit, type StepKind } from "./forge";
import { Conflicts, DraftText, ModelNotice, Progress, Section, TextList, Verses } from "./ForgeParts";
import { PROCEDURE, useAction, useKeepFocus, useRefusal, type Load } from "./hooks";
import { LeaveWarning, useKept } from "./LeaveWarning";
import { ConfirmButton, DoneText, ErrorText } from "./PageParts";
import { useStaffRequest, useStaffUser } from "./session";

// The limits of EditBody and QuestionsBody in backend/app/modules/forge/routes.py.
const MAX_LABEL = 500;
const MAX_NOTES = 50;
const MAX_QUESTIONS = 20;

/** The part of the page that shows the error of its action. */
type Place = StepKind | "save" | "ask";

/** The time between two reads of a draft while a step of the language model runs. */
const READ_AGAIN_MS = 3000;

/**
 * Tell if the step can run now, or if it ended without an answer for this page. The web server
 * stops a request after 120 s, but the step continues, and the draft tells its state.
 */
const noAnswer = (error: unknown) =>
  !(error instanceof ApiError) ||
  error.code === "llm_step_runs" ||
  (error.status >= 500 && error.code !== "llm_unavailable");

const same = (one: unknown, two: unknown) => JSON.stringify(one) === JSON.stringify(two);

interface EditorProps {
  draft: ForgeDraft;
  conflicts: Load<ForgeConflict[]>;
  /** Give the new draft of an answer to the page. */
  onDraft: (draft: ForgeDraft) => void;
  /** The choices of the user. They save the text first. */
  choices: (save: () => Promise<boolean>) => ReactNode;
}

/** The parts of a temporary draft. The owner can change each of them. */
export function ForgeEditor({ draft, conflicts, onDraft, choices }: EditorProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  const path = `${DRAFTS}/${draft.id}`;
  // The key has the user, so a different user of the tab does not get the text.
  const { kept, keep } = useKept<{ edit: Edit; revision: number | null }>(`jg.forge.${me.id}.${draft.id}`);
  const [edit, setEdit] = useState<Edit>(() => kept?.edit ?? readEdit(draft));
  // True if the server has a newer draft than the text of the user. A second read must tell it again.
  const [behind, setBehind] = useState(kept !== null && kept.revision !== draft.revision);
  const [showErrors, setShowErrors] = useState(false);
  const [byHand, setByHand] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  // A step that this page started, until its answer arrives.
  const [asked, setAsked] = useState<{ kind: StepKind; start: number } | null>(null);
  const [reads, setReads] = useState(0);
  const [place, setPlace] = useState<Place>("save");
  // The save of a choice does not use the action of this component.
  const [saving, setSaving] = useState(false);
  const action = useAction(FORGE_ERRORS);
  const { setError } = action;
  const running = draft.llm_step;
  const job = asked ?? (running && { kind: running.step, start: Date.parse(running.since) });
  // The answer replaces the text, so the user must not write during a request.
  const waiting = action.busy || saving;
  const locked = waiting || job !== null;
  useKeepFocus(locked);
  const { box, stepErrors, sendDraft, refuse } = useRefusal<HTMLDivElement>(locked);

  const set = (change: Partial<Edit>) => {
    setDone(null);
    setEdit((old) => ({ ...old, ...change }));
  };
  // The server keeps the questions only when the owner sends the draft to an expert.
  const unsaved = !same({ ...edit, questions: [] }, { ...readEdit(draft), questions: [] });
  const dirty = unsaved || !same(statedTexts(edit.questions), draft.questions);
  const showRule = byHand || draft.rule !== null || hasOwnRule(edit);
  const replacesRule = showRule || edit.doubts.length > 0 || edit.counter_cases.length > 0;

  /** Show the draft that a read gave. The text that the user did not save stays. */
  function show(read: ForgeDraft): boolean {
    onDraft(read);
    if (!unsaved) setEdit((old) => ({ ...readEdit(read), questions: old.questions }));
    const newer = unsaved && (behind || read.revision !== draft.revision);
    setBehind(newer);
    return newer;
  }

  const readStep = useEffectEvent((read: ForgeDraft) => {
    if (read.llm_step) onDraft(read);
    else {
      const newer = show(read);
      setDone(read.llm_error ? null : newer ? "forge.readKeptOld" : "forge.job.ended");
    }
  });

  // This page does not wait for an answer, for example after a reload. So it reads the draft again.
  const reading = running !== null && asked === null;
  useEffect(() => {
    if (!reading) return;
    let active = true;
    const timer = setTimeout(() => {
      request<ForgeDraft>(path)
        .then((read) => {
          if (active) readStep(read);
        })
        // The next read can be good.
        .catch(() => {})
        .finally(() => {
          if (active) setReads((old) => old + 1);
        });
    }, READ_AGAIN_MS);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [reading, reads, path, request]);

  /** Save the changes. Give false if the user must correct a field first. */
  async function save(text = edit): Promise<boolean> {
    setDone(null);
    const { body, wrong } = writeEdit(text, draft);
    setShowErrors(wrong);
    if (wrong) {
      setPlace("save");
      refuse();
      setError("forge.wrongFields");
      return false;
    }
    if (!unsaved) return true;
    setSaving(true);
    try {
      const saved = await sendDraft(text.rule, () =>
        request<ForgeDraft>(path, { method: "PUT", body: JSON.stringify(body) }),
      );
      onDraft(saved);
      setEdit((old) => ({ ...readEdit(saved), questions: old.questions }));
      setBehind(false);
    } finally {
      setSaving(false);
    }
    return true;
  }

  function saveNow() {
    setPlace("save");
    // `run` removes the old error first, so `save` sets the new one inside it.
    void action.run(async () => {
      if (await save()) setDone("forge.saved");
    });
  }

  async function write(kind: StepKind, procedure = false) {
    setPlace(kind);
    await action.run(async () => {
      const text = procedure ? beforeSteps(edit, draft) : edit;
      // The page must show the steps if the save refuses one of them.
      if (text.rule.rule?.rule_type === PROCEDURE) setEdit(text);
      if (!(await save(text))) return;
      setAsked({ kind, start: Date.now() });
      try {
        let answer: ForgeDraft;
        try {
          answer = await request<ForgeDraft>(`${path}/${kind}${procedure ? `?rule_type=${PROCEDURE}` : ""}`, { method: "POST" });
        } catch (error) {
          if (!noAnswer(error)) throw error;
          answer = await request<ForgeDraft>(path);
        }
        onDraft(answer);
        if (answer.llm_step) return;
        // The page saved the text of the user before the step.
        setEdit((old) => ({ ...readEdit(answer), questions: old.questions }));
        if (!answer.llm_error) setDone("forge.job.done");
      } finally {
        setAsked(null);
      }
    });
  }

  function readAgain() {
    void action.run(async () => {
      const newer = show(await request<ForgeDraft>(path));
      setDone(unsaved ? (newer ? "forge.readKeptOld" : "forge.readKept") : "forge.read");
    });
  }

  function ask() {
    setPlace("ask");
    void action.run(async () => {
      const questions = statedTexts(edit.questions);
      if (questions.length === 0) {
        setError("forge.needsQuestion");
        return;
      }
      if (!(await save())) return;
      onDraft(
        await request<ForgeDraft>(`${path}/ask-expert`, { method: "POST", body: JSON.stringify({ questions }) }),
      );
    });
  }

  const modelButton = (kind: StepKind, replaces: boolean, procedure = false) =>
    replaces ? (
      <ConfirmButton
        // A new text closes the question.
        key={`replace-${draft.revision}-${procedure}`}
        label={t(`forge.write.${procedure ? "procedure" : kind}`)}
        // The server does not replace the steps that the draft has.
        question={t(procedure && edit.rule.rule?.procedure?.steps.length ? "forge.replacesNotSteps" : "forge.replaces")}
        confirmLabel={t("forge.replace")}
        onConfirm={() => {
          void write(kind, procedure);
          return Promise.resolve();
        }}
      />
    ) : (
      <button
        key={`write-${procedure}`}
        type="button"
        className="button-secondary"
        aria-busy={action.busy}
        onClick={() => void write(kind, procedure)}
      >
        {t(`forge.write.${procedure ? "procedure" : kind}`)}
      </button>
    );
  const progress = (kind: StepKind) => (job?.kind === kind ? <Progress kind={kind} start={job.start} /> : null);

  const problem = (here: Place) =>
    action.error && place === here ? (
      <div className="staff-part-error">
        <ErrorText>{t(action.error)}</ErrorText>
        {action.error === "forge.wrongFields" || action.error === "forge.needsQuestion" ? null : (
          <button type="button" className="button-secondary" onClick={readAgain}>
            {t("forge.readAgain")}
          </button>
        )}
      </div>
    ) : null;

  return (
    <div ref={box}>
      <LeaveWarning dirty={dirty} keep={() => keep({ edit, revision: behind ? null : draft.revision })} />
      {kept ? (
        <p className="forge-text">
          {t(kept.revision === draft.revision ? "forge.restored" : "forge.restoredOld")}
        </p>
      ) : null}
      {behind && unsaved ? (
        <section className="rule-notice" aria-label={t("forge.newerDraft")}>
          <h2>{t("forge.newerDraft")}</h2>
          <p>{t("forge.newerHelp")}</p>
          <ModelNotice />
          <p>
            <strong>{draft.label}</strong>
          </p>
          <DraftText draft={draft} />
        </section>
      ) : null}
      {draft.llm_error && !job && !action.error ? (
        <ErrorText>{t(FORGE_ERRORS[draft.llm_error as keyof typeof FORGE_ERRORS] ?? "staff.server")}</ErrorText>
      ) : null}
      <fieldset className="forge-editor" disabled={locked}>
        <Section title={t("forge.nameTitle")}>
          <ModelNotice />
          <TextField
            label={t("forge.name")}
            optional={false}
            maxLength={MAX_LABEL}
            data-forge-name
            value={edit.label}
            aria-invalid={showErrors && !edit.label.trim()}
            onChange={(event) => set({ label: event.target.value })}
          />
        </Section>
      </fieldset>
      <Verses draft={draft} />
      <Section title={t("forge.claims")}>
        <ModelNotice />
        {progress("claims")}
        {problem("claims")}
        <fieldset className="forge-editor" disabled={locked}>
          {modelButton("claims", statedTexts(edit.claims.map(({ text }) => text)).length > 0)}
          <SelectField
            label={t("forge.connection")}
            value={edit.connection}
            onChange={(event) => set({ connection: event.target.value as Connection | "" })}
            options={[
              // The API cannot remove a stored connection.
              ...(draft.connection ? [] : [{ value: "", text: t("notStated") }]),
              ...CONNECTIONS.map((value) => ({ value, text: t(`forge.connections.${value}`) })),
            ]}
          />
          {edit.claims.map((claim, index) => (
            <LineField
              key={index}
              name={t("forge.claim", { number: index + 1 })}
              line={claim}
              passages={draft.passages}
              showErrors={showErrors}
              onChange={(line) => set({ claims: edit.claims.map((old, place) => (place === index ? line : old)) })}
            />
          ))}
          <button
            type="button"
            className="button-secondary"
            disabled={edit.claims.length >= MAX_NOTES}
            onClick={() => set({ claims: [...edit.claims, EMPTY_LINE] })}
          >
            {t("forge.addClaim")}
          </button>
        </fieldset>
      </Section>
      <Section title={t("forge.rule")}>
        <ModelNotice />
        {progress("rule")}
        {problem("rule")}
        <fieldset className="forge-editor" disabled={locked}>
          {modelButton("rule", replacesRule)}
          {modelButton("rule", replacesRule, true)}
          {showRule || draft.safety_flags.length > 0 ? (
            <SafetyNotice flags={draft.rule || draft.safety_flags.length > 0 ? draft.safety_flags : undefined} />
          ) : null}
          {showRule ? (
            <>
              <p className="forge-text">{t("forge.notStatedHelp")}</p>
              <RuleEditor
                draft={edit.rule}
                passages={draft.passages}
                showErrors={showErrors}
                stepErrors={stepErrors}
                onChange={(rule) => set({ rule })}
              />
            </>
          ) : (
            <button
              type="button"
              className="button-secondary"
              onClick={(event) => {
                // This button goes away, so the title gets the focus.
                event.currentTarget.closest("section")?.querySelector("h2")?.focus();
                setByHand(true);
              }}
            >
              {t("forge.byHand")}
            </button>
          )}
        </fieldset>
      </Section>
      <fieldset className="forge-editor" disabled={locked}>
        <Section title={t("forge.doubts")}>
          <ModelNotice />
          <TextList
            name="forge.doubt"
            add="forge.addDoubt"
            max={MAX_NOTES}
            values={edit.doubts}
            onChange={(doubts) => set({ doubts })}
          />
          <h3>{t("forge.counterCases")}</h3>
          <TextList
            name="forge.counterCase"
            add="forge.addCounterCase"
            max={MAX_NOTES}
            values={edit.counter_cases}
            onChange={(counter_cases) => set({ counter_cases })}
          />
        </Section>
        <div className="staff-part">
          <DoneText>{waiting && !job ? t("forge.saving") : done ? t(done) : null}</DoneText>
          {problem("save")}
          <button type="button" className="button-primary" aria-busy={action.busy} onClick={saveNow}>
            {t("forge.save")}
          </button>
        </div>
        {draft.rule ? <Conflicts load={conflicts} /> : null}
        <Section title={t("forge.askExpert")}>
          <p className="forge-text">{t(draft.rule ? "forge.askHelp" : "forge.error.noRule")}</p>
          {draft.rule ? (
            <>
              <TextList
                name="forge.question"
                add="forge.addQuestion"
                max={MAX_QUESTIONS}
                values={edit.questions}
                onChange={(questions) => set({ questions })}
              />
              {problem("ask")}
              <button type="button" className="button-primary" aria-busy={action.busy} onClick={ask}>
                {t("forge.sendExpert")}
              </button>
            </>
          ) : null}
        </Section>
        {choices(save)}
      </fieldset>
    </div>
  );
}
