import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ForgeDraft } from "../api/forge";
import { SafetyNotice } from "../components/RuleEditor";
import { DRAFTS, FORGE_ERRORS } from "./forge";
import { AreaField, Changes, DraftText, ModelNotice, Section, Texts, Verses } from "./ForgeParts";
import { useAction } from "./hooks";
import { LeaveWarning, useKept } from "./LeaveWarning";
import { ErrorText } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { hasCode, useStaffRequest, useStaffUser } from "./session";

interface ExpertProps {
  draft: ForgeDraft;
  back: ReactNode;
  onDraft: (draft: ForgeDraft) => void;
  onDone: () => void;
}

interface Entry {
  judgement: string;
  note: string;
  /** The expert wrote a judgement of a draft with no source verse. */
  shown: boolean;
}

/**
 * The expert reads the verses first, and records a judgement. Only then the text of the draft
 * shows (R5). For a draft with no source verse, the server has no judgement and hides no text. The
 * page then keeps the same sequence (Ruling K83), and the judgement is the start of the note.
 */
export function ForgeExpert({ draft, back, onDraft, onDone }: ExpertProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  const { kept, keep } = useKept<Entry>(`jg.forge.expert.${me.id}.${draft.id}`);
  const [entry, setEntry] = useState<Entry>(kept ?? { judgement: "", note: "", shown: false });
  const { judgement, note } = entry;
  const set = (change: Partial<Entry>) => setEntry((old) => ({ ...old, ...change }));
  const shown = !draft.judgement_needed && (draft.judgement !== null || entry.shown);
  const [missing, setMissing] = useState(false);
  // The i18n key of what occurred after the last click.
  const [notice, setNotice] = useState<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const action = useAction(FORGE_ERRORS);
  const path = `${DRAFTS}/${draft.id}`;

  // The form or the text goes away, so the other one gets the focus.
  const wasShown = useRef(shown);
  useEffect(() => {
    if (shown === wasShown.current) return;
    wasShown.current = shown;
    if (shown) content.current?.focus();
    else form.current?.querySelector("textarea")?.focus();
  }, [shown]);

  const joined = (...texts: string[]) => texts.filter((text) => text.trim()).join("\n\n");

  function record(event: FormEvent) {
    event.preventDefault();
    setNotice(null);
    setMissing(!judgement.trim());
    if (!judgement.trim()) {
      form.current?.querySelector("textarea")?.focus();
      return;
    }
    if (!draft.judgement_needed) {
      setEntry({ judgement: "", note: joined(judgement, note), shown: true });
      return;
    }
    void action.run(async () => {
      const body = JSON.stringify({ judgement: judgement.trim() });
      try {
        onDraft(await request<ForgeDraft>(`${path}/judgement`, { method: "POST", body }));
        set({ judgement: "" });
      } catch (error) {
        const before = hasCode(error, "already_judged");
        if (!before && !hasCode(error, "judgement_not_needed")) throw error;
        onDraft(await request<ForgeDraft>(path));
        if (!before) return;
        set({ judgement: "", note: joined(note, judgement) });
        setNotice("forge.judgedBefore");
      }
    });
  }

  function decide(approve: boolean) {
    void action.run(async () => {
      setNotice(null);
      const body = JSON.stringify({ approve, note: note.trim() || null, revision: draft.revision });
      let current: ForgeDraft | null;
      try {
        // The answer is empty after a decision. A draft means that the content changed.
        current = await request<ForgeDraft | null>(`${path}/expert-decision`, { method: "POST", body });
      } catch (error) {
        if (!hasCode(error, "stale_version") && !hasCode(error, "judgement_required")) throw error;
        current = await request<ForgeDraft>(path);
      }
      if (!current) {
        onDone();
        return;
      }
      onDraft(current);
      setNotice(current.judgement_needed ? "forge.judgeFirst" : "forge.expertChanged");
      content.current?.focus();
    });
  }

  return (
    <>
      <PageTitle title={(shown && draft.label) || t("forge.review")} />
      {shown ? <ModelNotice /> : null}
      {back}
      <LeaveWarning dirty={joined(judgement, note) !== ""} keep={() => keep(entry)} />
      <ErrorText>{notice ? t(notice) : null}</ErrorText>
      {shown ? null : (
        <p className="forge-text">{t(draft.passages.length > 0 ? "forge.versesFirst" : "staff.review.judgeNoSource")}</p>
      )}
      <Verses draft={draft} />
      {shown ? (
        <>
          <div ref={content} tabIndex={-1}>
            <Changes draft={draft} />
            <Section title={t("forge.questions")}>
              <Texts values={draft.questions} />
            </Section>
            <DraftText draft={draft} />
            {draft.safety_flags.length > 0 ? <SafetyNotice flags={draft.safety_flags} /> : null}
          </div>
          {draft.judgement ? (
            <Section title={t("forge.judgement")}>
              <p className="rule-line-text">{draft.judgement}</p>
            </Section>
          ) : null}
          <Section title={t("forge.decision")}>
            <AreaField
              label={t("forge.note")}
              readOnly={action.busy}
              value={note}
              onChange={(event) => set({ note: event.target.value })}
            />
            <p className="forge-text">{t(draft.judgement ? "forge.noteHelp" : "forge.noteHelpNoSource")}</p>
            <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
            <div className="staff-actions">
              <button type="button" className="button-primary" aria-busy={action.busy} onClick={() => decide(true)}>
                {t("forge.approve")}
              </button>
              <button type="button" className="button-secondary" aria-busy={action.busy} onClick={() => decide(false)}>
                {t("forge.giveBack")}
              </button>
            </div>
          </Section>
        </>
      ) : (
        <form ref={form} className="staff-part" onSubmit={record}>
          <AreaField
            label={t("forge.judgement")}
            readOnly={action.busy}
            value={judgement}
            error={missing ? t("forge.needsJudgement") : null}
            onChange={(event) => set({ judgement: event.target.value })}
          />
          <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
          <button type="submit" className="button-primary" aria-busy={action.busy}>
            {t("forge.showDraft")}
          </button>
        </form>
      )}
    </>
  );
}
