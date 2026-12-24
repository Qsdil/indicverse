import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { ItemData, PassageRef } from "../api/knowledge";
import type { StudyProposal, StudySection } from "../api/study";
import { readData, writeData, type DataDraft } from "../components/ruleData";
import { RuleEditor } from "../components/RuleEditor";
import { TextField } from "./Fields";
import { useAction, useKeepFocus, useRefusal, useStored } from "./hooks";
import { ErrorText } from "./PageParts";
import { hasCode, useStaffRequest, useStaffUser } from "./session";

interface ProposalEditorProps {
  proposal: StudyProposal;
  data: ItemData;
  /** A line can name only these verses. */
  passages: PassageRef[];
  onSection: (section: StudySection) => void;
  onReload: () => void;
}

interface Entry {
  draft: DataDraft;
  reason: string;
  /** The version that the user started with. */
  version: number;
}

/** Change an open proposal of the study. The person becomes an author, so a different one approves. */
export function ProposalEditor({ proposal, data, passages, onSection, onReload }: ProposalEditorProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  // The text stays in the tab after an error, a new login, or a change of the page. Null: closed.
  const [entry, setEntry, clear] = useStored<Entry | null>(`jg.study.${me.id}.${proposal.id}`, () => null);
  const [showErrors, setShowErrors] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const action = useAction({
    invalid_data: "knowledge.error.data",
    stale_version: "staff.study.error.stale",
    judgement_required: "forge.judgeFirst",
    not_open: "staff.review.closedNow",
    forbidden: "staff.review.role",
    unknown_computable: "ruleEdit.error.function",
    invalid_condition: "ruleEdit.error.condition",
    fact_kind_conflict: "ruleEdit.error.factKind",
    unknown_passage: "ruleEdit.error.passage",
  });
  const { box, stepErrors, sendDraft, refuse } = useRefusal<HTMLFormElement>(action.busy);
  useKeepFocus(action.busy);

  // The button and the form replace each other, so the focus goes to the new one.
  const isOpen = entry !== null;
  const wasOpen = useRef(isOpen);
  useEffect(() => {
    if (wasOpen.current !== isOpen) (isOpen ? box.current : button.current)?.focus();
    wasOpen.current = isOpen;
  }, [isOpen, box]);

  function close() {
    setEntry(null);
    clear();
  }

  if (!entry) {
    return (
      <button
        ref={button}
        type="button"
        className="button-secondary"
        onClick={() =>
          setEntry({
            draft: readData(proposal.kind === "claim" ? "claim" : "rule", data),
            reason: "",
            version: proposal.version,
          })
        }
      >
        {t("staff.study.change")}
      </button>
    );
  }
  const { draft, reason, version } = entry;

  function save(event: FormEvent) {
    event.preventDefault();
    // The parts that the page does not edit come from the version that shows above.
    const now = { ...draft, base: data };
    const { data: next, wrong } = writeData(now);
    setShowErrors(wrong);
    if (wrong) {
      action.setError("knowledge.error.fields");
      refuse();
      return;
    }
    void action.run(async () => {
      try {
        const body = JSON.stringify({ base_version: proposal.version, data: next, reason: reason.trim() || null });
        const path = `/api/v1/study-proposals/${proposal.id}`;
        const section = await sendDraft(now, () => request<StudySection>(path, { method: "PUT", body }));
        close();
        onSection(section);
      } catch (error) {
        if (["stale_version", "not_open", "judgement_required"].some((code) => hasCode(error, code))) onReload();
        throw error;
      }
    });
  }

  return (
    <form ref={box} tabIndex={-1} className="staff-entry" onSubmit={save} noValidate aria-label={t("staff.study.change")}>
      <p>{t("staff.study.changeRule")}</p>
      {proposal.version === version ? null : (
        <div className="rule-notice">
          <p>{t("staff.study.newer", { version: proposal.version })}</p>
        </div>
      )}
      <fieldset className="forge-editor" disabled={action.busy}>
        <RuleEditor
          withGroups
          draft={draft}
          passages={passages}
          showErrors={showErrors}
          stepErrors={stepErrors}
          onChange={(changed) => setEntry({ ...entry, draft: changed })}
        />
        <TextField
          label={t("staff.pageText.reason")}
          maxLength={2000}
          value={reason}
          onChange={(event) => setEntry({ ...entry, reason: event.target.value })}
        />
        <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
        <div className="staff-actions">
          <button type="submit" className="button-primary" aria-busy={action.busy}>
            {t("knowledge.save")}
          </button>
          <button type="button" className="button-secondary" onClick={close}>
            {t("staff.cancel")}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
