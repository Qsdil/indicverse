import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { STUDY_LINK_TYPES, type StudyLink, type StudyPassage, type StudySection } from "../api/study";
import { RefHandle } from "../components/RefHandle";
import { SelectField } from "./Fields";
import { ModelNotice } from "./ForgeParts";
import { useAction, useKeepFocus } from "./hooks";
import { JudgeFirst } from "./JudgeFirst";
import { Badge, ErrorText, Stated } from "./PageParts";
import { canJudge, PART_TEXTS, reasonKey, STATE_ICONS } from "./review";
import { hasCode, useStaffRequest } from "./session";
import { StudyDecision, useReviewItem } from "./StudyDecision";

const LINK_ICONS = { open: "pending", proposed: "pending", accepted: "ok", rejected: "closed", replaced: "closed" } as const;

function Verse({ passage }: { passage: StudyPassage }) {
  const { t } = useTranslation();
  return (
    <div className="staff-source">
      <RefHandle code={passage.ref} />
      <p className="staff-verse" lang="sa">
        {passage.text}
      </p>
      <p>{passage.translation ?? t("notStated")}</p>
    </div>
  );
}

/** The verses of the two books, side by side if there is space. */
function Pair({ link }: { link: StudyLink }) {
  return (
    <div className="staff-study-pair">
      {link.from_passage ? <Verse passage={link.from_passage} /> : null}
      {link.to_passage ? <Verse passage={link.to_passage} /> : null}
    </div>
  );
}

/** The exact words of one book that prove the link, and the school of its item. */
function Words({ passage, words, school }: { passage: StudyPassage | null; words: string | null; school: string | null }) {
  const { t } = useTranslation();
  return (
    <div>
      {passage ? <RefHandle code={passage.ref} /> : null}
      <p>{words ? <q>{words}</q> : <Stated value={null} />}</p>
      <p className="staff-muted">
        {t("staff.review.school")} <Stated value={school} />
      </p>
    </div>
  );
}

interface CardProps {
  link: StudyLink;
  number: number;
  onSection: (section: StudySection) => void;
  onReload: () => void;
}

/** The decision on a relation that has no review yet. The server never releases a link here. */
function OpenLink({ link, onSection, onReload }: Pick<CardProps, "link" | "onSection" | "onReload">) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const [type, setType] = useState("");
  const [missing, setMissing] = useState(false);
  const action = useAction({
    ...PART_TEXTS,
    author_cannot_approve: "staff.review.hadPart",
    forbidden: "staff.review.role",
    judgement_required: "forge.judgeFirst",
    already_decided: "staff.study.error.linkDecided",
    link_exists: "staff.study.error.linkExists",
    not_active: "staff.study.error.notActive",
    update_exists: "staff.study.error.updateExists",
    evidence_rejected: "staff.study.error.evidence",
    passage_not_released: "staff.study.error.notReleased",
  });
  useKeepFocus(action.busy);
  const needsType = link.kind === "link";

  function decide(decision: "accept" | "reject") {
    const noType = decision === "accept" && needsType && !type;
    setMissing(noType);
    if (noType) return;
    void action.run(async () => {
      try {
        const body = JSON.stringify({ decision, type: decision === "accept" && needsType ? type : undefined });
        onSection(await request<StudySection>(`/api/v1/study-links/${link.id}/decision`, { method: "POST", body }));
      } catch (error) {
        if (hasCode(error, "already_decided") || hasCode(error, "judgement_required")) onReload();
        throw error;
      }
    });
  }

  return (
    <div className="staff-decide">
      {needsType ? (
        <>
          <p>{t("staff.study.typeRule")}</p>
          <SelectField
            choose
            label={t("staff.study.type")}
            value={type}
            aria-invalid={missing}
            onChange={(event) => setType(event.target.value)}
            options={STUDY_LINK_TYPES.map((value) => ({ value, text: t(`knowledge.linkTypes.${value}`) }))}
          />
          <ErrorText>{missing ? t("staff.study.needsType") : null}</ErrorText>
        </>
      ) : null}
      <div className="staff-actions">
        <button type="button" className="button-primary" aria-busy={action.busy} onClick={() => decide("accept")}>
          {t(needsType ? "staff.study.propose" : "staff.study.acceptSame")}
        </button>
        <button type="button" className="button-secondary" aria-busy={action.busy} onClick={() => decide("reject")}>
          {t("staff.study.rejectLink")}
        </button>
      </div>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </div>
  );
}

function LinkDecision({ reviewId, onDecided }: { reviewId: string; onDecided: () => void }) {
  return <StudyDecision review={useReviewItem(reviewId)} onDecided={onDecided} />;
}

/** One relation to an item of a different book. */
export function StudyLinkCard({ link, number, onSection, onReload }: CardProps) {
  const { t } = useTranslation();
  const { kind, status, link_status, type, from_item, to_item, from_passage, to_passage, review_item_id } = link;
  const label = t("staff.study.link", { number });
  if (link.judgement_needed) {
    return (
      <li aria-label={label}>
        <strong>{label}</strong>
        <Pair link={link} />
        {!canJudge(link) ? (
          <p>{t(reasonKey(link))}</p>
        ) : review_item_id ? (
          <JudgeFirst reviewId={review_item_id} onLoad={onReload} />
        ) : null}
      </li>
    );
  }
  return (
    <li aria-label={label}>
      <p className="staff-meta">
        <strong>{label}</strong>
        {/* After the proposal, only the draft link tells if a person approved it. */}
        {link_status ? (
          <Badge kind={STATE_ICONS[link_status] ?? "plain"}>{t(`staff.states.${link_status}`)}</Badge>
        ) : (
          <Badge kind={LINK_ICONS[status]}>{t(`staff.study.linkStates.${status}`)}</Badge>
        )}
      </p>
      {to_item ? (
        <p>
          {kind === "same_item"
            ? t("staff.study.same", { code: to_item.code })
            : type
              ? `${from_item?.code ?? t("notStated")} ${t(`knowledge.linkTypes.${type}`)} ${to_item.code}`
              : t("staff.study.notSure", { from: from_item?.code ?? t("notStated"), to: to_item.code })}
        </p>
      ) : null}
      {to_item ? <p className="staff-muted">{to_item.label}</p> : null}
      <ModelNotice />
      <p>
        <Stated value={link.reason} />
      </p>
      {kind === "link" ? (
        <>
          <p>
            <strong>{t("staff.study.words")}</strong>
          </p>
          <div className="staff-study-pair">
            <Words passage={from_passage} words={link.words_from} school={link.school_from} />
            <Words passage={to_passage} words={link.words_to} school={link.school_to} />
          </div>
          <details className="staff-panel">
            <summary>{t("staff.study.showVerses")}</summary>
            <Pair link={link} />
          </details>
        </>
      ) : null}
      <p className="staff-muted">
        {t("staff.study.model", { model: link.model })} · {t("staff.study.agree", { number: link.models_agree })}
      </p>
      {status === "accepted" && kind === "same_item" ? (
        <Link className="staff-link" to="/staff/updates">
          {t("staff.pages.updates")}
        </Link>
      ) : null}
      {review_item_id ? (
        <LinkDecision reviewId={review_item_id} onDecided={onReload} />
      ) : status !== "open" ? null : link.can_decide ? (
        <OpenLink link={link} onSection={onSection} onReload={onReload} />
      ) : (
        <p>{t(reasonKey(link))}</p>
      )}
    </li>
  );
}
