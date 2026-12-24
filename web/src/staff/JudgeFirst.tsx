import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { Loading } from "../components/Loading";
import { AreaField } from "./ForgeParts";
import { useAction, useStored } from "./hooks";
import { ErrorText } from "./PageParts";
import { PART_TEXTS } from "./review";
import { hasCode, useStaffRequest, useStaffUser } from "./session";

/** The page has an old state of the item when the server refuses a judgement with one of these. */
const OLD = ["already_judged", "judgement_not_needed", "not_open"];

interface JudgeFirstProps {
  /** The review item that takes the judgement. */
  reviewId: string;
  /** Load the item again. The server then gives its text. */
  onLoad: () => void;
}

/** The judgement of the source verses. The text of the item shows only after it (R5). */
export function JudgeFirst({ reviewId, onLoad }: JudgeFirstProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  // The text stays in the tab after an error and after a new login.
  const [text, setText, clear] = useStored(`jg.judge.${me.id}.${reviewId}`, () => "");
  const [missing, setMissing] = useState(false);
  const [old, setOld] = useState(false);
  const [saved, setSaved] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const action = useAction({
    already_judged: "knowledge.judgedBefore",
    judgement_not_needed: "knowledge.notNeeded",
    not_open: "staff.review.closedNow",
    ...PART_TEXTS,
    author_cannot_approve: "staff.review.hadPart",
    forbidden: "staff.review.role",
  });

  function record(event: FormEvent) {
    event.preventDefault();
    setMissing(!text.trim());
    if (!text.trim()) {
      form.current?.querySelector("textarea")?.focus();
      return;
    }
    void action.run(async () => {
      try {
        const body = JSON.stringify({ judgement: text.trim() });
        await request(`/api/v1/review/${reviewId}/judgement`, { method: "POST", body });
      } catch (error) {
        setOld(OLD.some((code) => hasCode(error, code)));
        throw error;
      }
      clear();
      setSaved(true);
      onLoad();
    });
  }

  if (saved) return <Loading />;
  return (
    <form ref={form} className="staff-decide" onSubmit={record}>
      <p>{t("staff.review.sourceFirst")}</p>
      <AreaField
        label={t("staff.review.judgement")}
        readOnly={action.busy}
        maxLength={2000}
        value={text}
        error={missing ? t("staff.review.needsJudgement") : null}
        onChange={(event) => setText(event.target.value)}
      />
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <div className="staff-actions">
        <button type="submit" className="button-primary" aria-busy={action.busy}>
          {t("staff.review.recordJudgement")}
        </button>
        {old ? (
          <button type="button" className="button-secondary" onClick={onLoad}>
            {t("knowledge.loadAgain")}
          </button>
        ) : null}
      </div>
    </form>
  );
}

/** A link to the review item that takes the judgement. */
export function JudgeLink({ reviewId, text, newTab }: { reviewId: string | null; text: string; newTab?: boolean }) {
  const { t } = useTranslation();
  return (
    <Link
      className="staff-link"
      to={`/staff/review?item=${reviewId}`}
      {...(newTab ? { target: "_blank", rel: "noreferrer" } : {})}
    >
      {t(text)}
    </Link>
  );
}
