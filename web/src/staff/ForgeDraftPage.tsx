import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useLocation, useParams } from "react-router";
import type { ForgeConflict, ForgeDraft, ForgeDraftRow } from "../api/forge";
import { Mark } from "../components/LabelMark";
import { SafetyNotice } from "../components/RuleEditor";
import { Loading } from "../components/Loading";
import { SelectField } from "./Fields";
import { DRAFTS, FORGE_ERRORS, STATE_MARKS, useForgeBase } from "./forge";
import { ForgeEditor } from "./ForgeEditor";
import { ForgeExpert } from "./ForgeExpert";
import type { ForgeState } from "./ForgePage";
import { Changes, Conflicts, DraftText, ModelNotice, Section, Texts, Verses } from "./ForgeParts";
import { useAction, useLoad, useRead } from "./hooks";
import { ConfirmButton, DateTime, DoneText, ErrorText } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { hasRole, isStaff, useStaffRequest, useStaffUser } from "./session";
import { LoadError } from "./StaffParts";

const STEPS = ["read", "claims", "rule", "conflicts", "expert", "decide"] as const;

/** The steps of the forge, with a state in words for each step. */
function Steps({ draft, compared }: { draft: ForgeDraft; compared: boolean }) {
  const { t } = useTranslation();
  const rule = draft.rule !== null;
  const done: Record<(typeof STEPS)[number], boolean> = {
    read: true,
    claims: draft.claims.length > 0 || rule,
    rule,
    conflicts: rule && compared,
    expert: draft.state === "expert_approved" || draft.state === "stored",
    decide: draft.state === "stored",
  };
  const now = STEPS.find((step) => !done[step]);
  return (
    <ol className="forge-steps" aria-label={t("forge.steps.title")}>
      {STEPS.map((step) => (
        <li key={step} aria-current={step === now ? "step" : undefined}>
          <span>{t(`forge.steps.${step}`)}</span>
          {done[step] ? (
            <Mark icon="check">{t("forge.steps.done")}</Mark>
          ) : step === now ? (
            <Mark icon="arrow">{t("forge.steps.now")}</Mark>
          ) : (
            <Mark icon="clock">{t("forge.steps.later")}</Mark>
          )}
        </li>
      ))}
    </ol>
  );
}

interface ChoicesProps {
  draft: ForgeDraft;
  /** Save the text of the editor. Give false if the user must correct a field first. */
  save?: () => Promise<boolean>;
  onDraft: (draft: ForgeDraft, notice: string | null) => void;
  onGone: () => void;
}

/** The four choices of the owner: store, edit, reject, or keep. */
function Choices({ draft, save, onDraft, onGone }: ChoicesProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  const id = useId();
  const [library, setLibrary] = useState("personal");
  const action = useAction(FORGE_ERRORS);
  const path = `${DRAFTS}/${draft.id}/decision`;
  const approved = draft.state === "expert_approved";
  const send = (body: object) =>
    request<ForgeDraft | null>(path, { method: "POST", body: JSON.stringify(body) });

  function choose(choice: "store" | "edit" | "keep") {
    void action.run(async () => {
      if (save && !(await save())) return;
      const answer = await send(choice === "store" ? { choice, library } : { choice });
      if (!answer) return;
      const changed = choice !== "edit" && approved && answer.state === "temp";
      onDraft(answer, changed ? "forge.contentChanged" : choice === "keep" ? "forge.kept" : null);
    });
  }

  return (
    <Section title={t("forge.decision")}>
      {approved && hasRole(me, ["developer", "superadmin"]) ? (
        <SelectField
          label={t("forge.library")}
          value={library}
          onChange={(event) => setLibrary(event.target.value)}
          options={["personal", "shared"].map((value) => ({ value, text: t(`forge.libraries.${value}`) }))}
        />
      ) : null}
      <p id={id} className="forge-text">
        {t(approved ? "forge.storeHelp" : "forge.storeNeeds")}
      </p>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <div className="staff-actions">
        <button
          type="button"
          className={approved ? "button-primary" : "button-secondary"}
          aria-disabled={!approved}
          aria-describedby={id}
          aria-busy={action.busy}
          onClick={() => {
            if (approved) choose("store");
          }}
        >
          {t("forge.choices.store")}
        </button>
        <button
          type="button"
          className="button-secondary"
          aria-busy={action.busy}
          onClick={() => {
            // A temporary draft is open for changes. Go to its first field.
            if (save) document.querySelector<HTMLElement>("[data-forge-name]")?.focus();
            else choose("edit");
          }}
        >
          {t("forge.choices.edit")}
        </button>
        <ConfirmButton
          label={t("forge.choices.reject")}
          question={t("forge.rejectQuestion")}
          confirmLabel={t("forge.delete")}
          onConfirm={async () => {
            await send({ choice: "reject" });
            onGone();
          }}
        />
        <button type="button" className="button-secondary" aria-busy={action.busy} onClick={() => choose("keep")}>
          {t("forge.choices.keep")}
        </button>
      </div>
    </Section>
  );
}

interface OwnerProps {
  draft: ForgeDraft;
  onDraft: (draft: ForgeDraft) => void;
  onGone: () => void;
}

// The part after "#" is only for the page: a new revision reads the list again.
const readConflicts = (request: ReturnType<typeof useStaffRequest>, key: string) =>
  request<ForgeConflict[]>(key.split("#")[0]);

function OwnerDraft({ draft, onDraft, onGone }: OwnerProps) {
  const { t } = useTranslation();
  const staff = isStaff(useStaffUser());
  const [notice, setNotice] = useState<string | null>(null);
  const status = useRef<HTMLDivElement>(null);
  const conflicts = useRead(
    draft.rule ? `${DRAFTS}/${draft.id}/conflicts#${draft.revision}` : null,
    readConflicts,
  );

  const choices = (save?: () => Promise<boolean>) => (
    <Choices
      draft={draft}
      save={save}
      onGone={onGone}
      onDraft={(next, text) => {
        onDraft(next);
        setNotice(text);
        // The buttons can go away, so the state of the draft gets the focus.
        status.current?.focus();
      }}
    />
  );

  return (
    <>
      <div ref={status} tabIndex={-1} className="staff-meta">
        <Mark {...STATE_MARKS[draft.state]}>{t(`forge.states.${draft.state}`)}</Mark>
        <span>{t(`staff.areas.${draft.area}`)}</span>
        {draft.state === "temp" ? (
          <span>
            {t("forge.expires")} <DateTime value={draft.expires_at} />
          </span>
        ) : null}
      </div>
      <Steps draft={draft} compared={conflicts.data !== undefined} />
      <DoneText>
        {notice ? t(notice) : null}
        {draft.state === "stored" ? t("forge.stored", { code: draft.node_code ?? t("notStated") }) : null}
        {draft.state === "expert_review" ? t("forge.withExpert") : null}
      </DoneText>
      {draft.state === "stored" ? (
        <Link className="staff-link" to={staff ? `/staff/knowledge?code=${draft.node_code}` : "/my-rules"}>
          {t("forge.openStored")}
        </Link>
      ) : null}
      <Changes draft={draft} />
      {draft.expert_note ? (
        <Section title={t("forge.expertNote")}>
          <p className="rule-line-text">{draft.expert_note}</p>
        </Section>
      ) : null}
      {draft.judgement ? (
        <Section title={t("forge.expertJudgement")}>
          <p className="rule-line-text">{draft.judgement}</p>
        </Section>
      ) : null}
      {draft.state === "temp" ? (
        <ForgeEditor
          draft={draft}
          conflicts={conflicts}
          onDraft={(next) => {
            onDraft(next);
            // An old message is not about the new state.
            setNotice(null);
          }}
          choices={choices}
        />
      ) : (
        <>
          <Verses draft={draft} />
          <DraftText draft={draft} />
          {draft.safety_flags.length > 0 ? <SafetyNotice flags={draft.safety_flags} /> : null}
          {draft.questions.length > 0 ? (
            <Section title={t("forge.questions")}>
              <Texts values={draft.questions} />
            </Section>
          ) : null}
          {draft.rule ? <Conflicts load={conflicts} /> : null}
          {draft.state === "stored" ? null : choices()}
        </>
      )}
    </>
  );
}

/** One draft. The owner writes it, and an expert of the area reads it. */
export function ForgeDraftPage() {
  const { t } = useTranslation();
  const { draftId = "" } = useParams();
  const base = useForgeBase();
  const state = useLocation().state as ForgeState | null;
  const me = useStaffUser();
  const expert = hasRole(me, ["expert"]);
  const load = useLoad<ForgeDraft>(`${DRAFTS}/${encodeURIComponent(draftId)}`);
  // The API does not tell the owner of a draft. The list of the user has only the drafts of the user.
  const own = useLoad<ForgeDraftRow[]>(expert ? DRAFTS : null);
  const [answer, setAnswer] = useState<ForgeDraft | null>(null);
  const [gone, setGone] = useState<string | null>(null);

  if (gone) return <Navigate to={base} replace state={{ done: gone } satisfies ForgeState} />;

  const back = (
    <Link className="staff-link" to={base}>
      {t("forge.back")}
    </Link>
  );
  const error = load.error ?? own.error;
  if (!load.data || (expert && !own.data)) {
    return (
      <>
        <PageTitle title={t("forge.title")} />
        {back}
        {error === undefined ? (
          <Loading />
        ) : (
          <LoadError
            error={error}
            onRetry={() => {
              load.reload();
              own.reload();
            }}
          />
        )}
      </>
    );
  }
  // An answer of an old step must not hide a newer draft.
  const read = load.data;
  const draft = answer?.id === read.id && answer.revision >= read.revision ? answer : read;
  if (expert && !own.data?.some(({ id }) => id === draft.id)) {
    return <ForgeExpert key={draft.id} draft={draft} back={back} onDraft={setAnswer} onDone={() => setGone("forge.decided")} />;
  }
  return (
    <>
      <PageTitle title={draft.label ?? t("notStated")} />
      {/* The field of the name has the mark in a temporary draft. */}
      {draft.state === "temp" ? null : <ModelNotice />}
      {back}
      <ErrorText>{state?.done ? t(state.done) : null}</ErrorText>
      <OwnerDraft key={draft.id} draft={draft} onDraft={setAnswer} onGone={() => setGone("forge.deleted")} />
    </>
  );
}
