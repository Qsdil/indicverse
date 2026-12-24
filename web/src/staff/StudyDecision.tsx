import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Loading } from "../components/Loading";
import { NoteField } from "./Fields";
import { useAction, useKeepFocus, useLoad, type Load } from "./hooks";
import { JudgeFirst } from "./JudgeFirst";
import { ErrorText } from "./PageParts";
import { canJudge, PART_TEXTS, permission, reasonKey, type Decision, type ReviewItem } from "./review";
import { errorKey, hasCode, useStaffRequest } from "./session";
import { VerseList } from "./SourceVerses";

/** Errors that tell that the page has an old state. */
const OLD = ["not_open", "already_decided", "judgement_required"];

/** Read the review of a proposal or of a link. A null id reads nothing. */
export function useReviewItem(reviewId: string | null): Load<ReviewItem> {
  return useLoad<ReviewItem>(reviewId ? `/api/v1/review/${reviewId}` : null);
}

/** The verses of an item, and then the judgement of the reader (R5). */
export function JudgeItem({ reviewId, onJudged }: { reviewId: string; onJudged: () => void }) {
  const { t } = useTranslation();
  const { data, error } = useReviewItem(reviewId);
  if (error !== undefined) return <ErrorText>{t(errorKey(error))}</ErrorText>;
  if (!data) return <Loading />;
  return (
    <>
      <VerseList verses={data.sources.map(({ text_dev, ...verse }) => ({ ...verse, text: text_dev }))} />
      {canJudge(data) ? <JudgeFirst reviewId={reviewId} onLoad={onJudged} /> : <p>{t(reasonKey(data))}</p>}
    </>
  );
}

interface StudyDecisionProps {
  review: Load<ReviewItem>;
  /** Read the study again. */
  onDecided: () => void;
}

/** The decision on a proposal or on a link. It uses the same routes as the review queue. */
export function StudyDecision({ review, onDecided }: StudyDecisionProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const { data: item, error, reload, update } = review;
  const [note, setNote] = useState("");
  const [needsNote, setNeedsNote] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const action = useAction({
    ...PART_TEXTS,
    author_cannot_approve: "staff.review.hadPart",
    forbidden: "staff.review.role",
    not_open: "staff.review.closedNow",
    already_decided: "staff.review.decided",
    judgement_required: "forge.judgeFirst",
  });
  useKeepFocus(action.busy);

  // A decision removes its own button. Then the state of the review gets the focus.
  const allowed = item ? permission(item).allowed.length : 0;
  const before = useRef(allowed);
  useEffect(() => {
    if (allowed < before.current && document.activeElement === document.body) box.current?.focus();
    before.current = allowed;
  }, [allowed]);

  if (error !== undefined) return <ErrorText>{t(errorKey(error))}</ErrorText>;
  if (!item) return <Loading />;
  const { allowed: decisions, why } = permission(item);
  const count = new Set(
    item.approvals.filter(({ decision }) => decision === "approve").map(({ approver_id }) => approver_id),
  ).size;

  const { id } = item;

  function decide(decision: Decision) {
    const text = note.trim() || null;
    setNeedsNote(decision === "add_detail" && !text);
    if (decision === "add_detail" && !text) {
      box.current?.querySelector("textarea")?.focus();
      return;
    }
    void action.run(async () => {
      try {
        const body = JSON.stringify({ decision, note: text });
        const next = await request<ReviewItem>(`/api/v1/review/${id}/decision`, { method: "POST", body });
        update(() => next);
        setNote("");
        onDecided();
      } catch (cause) {
        if (OLD.some((code) => hasCode(cause, code))) {
          reload();
          onDecided();
        }
        throw cause;
      }
    });
  }

  return (
    <div ref={box} className="staff-decide" tabIndex={-1}>
      <p>{t("staff.review.approvals", { count, total: item.required_approvals })}</p>
      {item.risk === "high" ? <p>{t("staff.review.highRisk")}</p> : null}
      {why ? <p>{t(why)}</p> : null}
      {decisions.length > 0 ? (
        <>
          <NoteField
            label={t("staff.note")}
            readOnly={action.busy}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
          <ErrorText>{needsNote ? t("staff.review.needsNote") : null}</ErrorText>
          <div className="staff-actions" role="group" aria-label={t("staff.review.decision")}>
            {decisions.map((decision) => (
              <button
                key={decision}
                type="button"
                className={decision === "approve" ? "button-primary" : "button-secondary"}
                aria-busy={action.busy}
                onClick={() => decide(decision)}
              >
                {t(`staff.review.${decision}`)}
              </button>
            ))}
          </div>
        </>
      ) : null}
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </div>
  );
}
