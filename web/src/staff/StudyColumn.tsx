import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import type { ItemDetail, KnowledgeItem } from "../api/knowledge";
import type { StudyPassage, StudyQuestion, StudySection } from "../api/study";
import { LabelMark } from "../components/LabelMark";
import { Loading } from "../components/Loading";
import { RefHandle } from "../components/RefHandle";
import { passageIds, refOf } from "../components/ruleData";
import { DataView } from "../components/RuleEditor";
import { NoteField, SelectField } from "./Fields";
import { AreaField, ModelNotice } from "./ForgeParts";
import { useAction, useAll, useKeepFocus, useLoad, useStored, useVerses } from "./hooks";
import { JudgeLink } from "./JudgeFirst";
import { Badge, ErrorText } from "./PageParts";
import { ProposalEditor } from "./ProposalEditor";
import { isApprover, needsJudgement, PART_TEXTS, reasonKey, STATE_ICONS } from "./review";
import { errorKey, hasCode, hasRole, useStaffRequest, useStaffUser } from "./session";
import { JudgeItem, StudyDecision, useReviewItem } from "./StudyDecision";
import { StudyLinkCard } from "./StudyLinkCard";
import type { Study } from "./StudyRuns";
import { Writers } from "./Writers";

const ANSWER_ICONS = { open: "pending", approved: "ok", corrected: "ok", rejected: "closed" } as const;

function Block({ title, ref, children }: { title: string; ref?: Ref<HTMLHeadingElement>; children: ReactNode }) {
  return (
    <div className="staff-study-block">
      <h4 ref={ref} tabIndex={-1}>
        {title}
      </h4>
      {children}
    </div>
  );
}

function StudyVerses({ passages }: { passages: StudyPassage[] }) {
  const { t } = useTranslation();
  return passages.map(({ item_id, ref, text, translation }) => (
    <div key={item_id} className="staff-source">
      <RefHandle code={ref} />
      <p className="staff-verse" lang="sa">
        {text}
      </p>
      <p>{translation ?? t("notStated")}</p>
    </div>
  ));
}

function LoadError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="staff-part-error">
      <ErrorText>{t(errorKey(error))}</ErrorText>
      <button type="button" className="button-secondary" onClick={onRetry}>
        {t("staff.retry")}
      </button>
    </div>
  );
}

/** Give the focus to an element after a control goes away. An undefined state has no data yet. */
function useFocusAfter<T extends HTMLElement>(state: unknown) {
  const target = useRef<T>(null);
  const last = useRef(state);
  useEffect(() => {
    const isChange = last.current !== undefined && last.current !== state;
    if (isChange && document.activeElement === document.body) target.current?.focus();
    last.current = state;
  }, [state]);
  return target;
}

interface AnswerProps {
  question: StudyQuestion;
  passages: StudyPassage[];
  /** The approved items, for the sources of an APPROVED answer. */
  items: KnowledgeItem[] | undefined;
  onSection: (section: StudySection) => void;
  onReload: () => void;
}

function Answer({ question: row, passages, items, onSection, onReload }: AnswerProps) {
  const { t } = useTranslation();
  const id = useId();
  const me = useStaffUser();
  const request = useStaffRequest();
  // Null: the person does not correct the answer now.
  const [answer, setAnswer, clear] = useStored<string | null>(`jg.study.answer.${me.id}.${row.id}`, () => null);
  const [missing, setMissing] = useState(false);
  const field = useRef<HTMLFormElement>(null);
  const focus = useRef(false);
  const card = useFocusAfter<HTMLLIElement>(`${row.status} ${answer === null}`);
  const action = useAction({
    ...PART_TEXTS,
    author_cannot_approve: "staff.review.hadPart",
    forbidden: "staff.review.role",
    judgement_required: "forge.judgeFirst",
  });
  useKeepFocus(action.busy);
  const isOpen = answer !== null;
  useEffect(() => {
    if (isOpen && focus.current) field.current?.querySelector("textarea")?.focus();
    focus.current = false;
  }, [isOpen]);

  function decide(decision: "approve" | "correct" | "reject", text?: string) {
    void action.run(async () => {
      const body = JSON.stringify({ decision, answer: text });
      try {
        const next = await request<StudySection>(`/api/v1/study-questions/${row.id}/decision`, { method: "POST", body });
        setAnswer(null);
        clear();
        onSection(next);
      } catch (error) {
        if (hasCode(error, "judgement_required")) onReload();
        throw error;
      }
    });
  }

  function correct(event: FormEvent) {
    event.preventDefault();
    const text = answer?.trim() ?? "";
    setMissing(!text);
    if (text) decide("correct", text);
    else field.current?.querySelector("textarea")?.focus();
  }

  const approved = row.label === "APPROVED" ? row.source_item_ids : [];
  return (
    <li ref={card} tabIndex={-1} aria-labelledby={id}>
      <p className="staff-muted">{t(`staff.study.kinds.${row.kind}`, { defaultValue: row.kind })}</p>
      <p>
        <strong id={id}>{row.question}</strong>
      </p>
      <p>{row.answer}</p>
      <p className="staff-meta">
        <LabelMark
          label={row.label}
          reference={row.label === "PAGE" ? row.source_item_ids.map((one) => refOf(passages, one)).join(", ") : undefined}
        />
        {approved.map((one) => {
          const code = items?.find(({ item_id }) => item_id === one)?.code;
          return code ? (
            <Link key={one} className="staff-link" to={`/staff/knowledge?code=${encodeURIComponent(code)}`}>
              {code}
            </Link>
          ) : null;
        })}
        {/* The label APPROVED is about the source, so an open answer must tell that it waits. */}
        <Badge kind={ANSWER_ICONS[row.status]}>{t(`staff.study.answerStates.${row.status}`)}</Badge>
      </p>
      {row.label === "RECALLED" ? <p>{t("staff.study.recalled")}</p> : null}
      {row.correction ? (
        <>
          <p>
            <strong>{t("staff.study.correction")}</strong>
          </p>
          <p>{row.correction}</p>
        </>
      ) : null}
      {row.can_decide && row.status === "open" ? (
        answer === null ? (
          <div className="staff-actions">
            {(["approve", "reject"] as const).map((decision) => (
              <button
                key={decision}
                type="button"
                className="button-secondary"
                aria-describedby={id}
                aria-busy={action.busy}
                onClick={() => decide(decision)}
              >
                {t(`staff.study.answer.${decision}`)}
              </button>
            ))}
            <button
              type="button"
              className="button-secondary"
              aria-describedby={id}
              onClick={() => {
                focus.current = true;
                setAnswer("");
              }}
            >
              {t("staff.study.answer.correct")}
            </button>
          </div>
        ) : (
          <form ref={field} className="staff-decide" onSubmit={correct}>
            <p>{t("staff.study.answerRule")}</p>
            <AreaField
              label={t("staff.study.answer.yours")}
              readOnly={action.busy}
              value={answer}
              error={missing ? t("staff.study.answer.missing") : null}
              onChange={(event) => setAnswer(event.target.value)}
            />
            <div className="staff-actions">
              <button type="submit" className="button-primary" aria-busy={action.busy}>
                {t("staff.study.answer.save")}
              </button>
              <button
                type="button"
                className="button-secondary"
                onClick={() => {
                  setAnswer(null);
                  clear();
                }}
              >
                {t("staff.cancel")}
              </button>
            </div>
          </form>
        )
      ) : null}
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </li>
  );
}

interface ProposalProps {
  proposal: StudySection["proposals"][number];
  section: StudySection;
  onSection: (section: StudySection) => void;
  onReload: () => void;
}

function ProposalWriters({ code }: { code: string }) {
  return <Writers load={useLoad<ItemDetail>(`/api/v1/knowledge/${encodeURIComponent(code)}`)} />;
}

/** One claim, rule, or procedure that the model proposes. */
function Proposal({ proposal, section, onSection, onReload }: ProposalProps) {
  const { t } = useTranslation();
  const id = useId();
  const me = useStaffUser();
  const { kind, code, version, status, label, data, doubts, review_item_id, review_status } = proposal;
  // A procedure over two sections also names the verses of the section before.
  const other = useVerses(
    passageIds(data ?? {}).filter((one) => !section.passages.some(({ item_id }) => item_id === one)),
  );
  const passages = [...section.passages, ...(other.data ?? [])];
  const review = useReviewItem(data ? review_item_id : null);
  // The server gives the text of a proposal with no source verse, but the judgement still comes first.
  const waits = review.data !== undefined && needsJudgement(me, review.data);
  // Without the review, the page cannot tell if the reader must judge first. So it hides the text.
  const isRead = review_item_id === null || review.data !== undefined;
  return (
    <li aria-labelledby={id}>
      <p className="staff-meta">
        <span id={id}>
          <RefHandle code={code} />
        </span>
        <span>{t(kind === "procedure" ? "ruleEdit.types.PROCEDURE" : `knowledge.types.${kind}`)}</span>
        <span>{t("staff.version", { version })}</span>
        <Badge kind={STATE_ICONS[status] ?? "plain"}>{t(`staff.states.${status}`)}</Badge>
      </p>
      {data && !isRead ? (
        review.error !== undefined ? <LoadError error={review.error} onRetry={review.reload} /> : <Loading />
      ) : null}
      {data && waits ? (
        <>
          <p>{t("knowledge.hiddenData")}</p>
          <JudgeLink reviewId={review_item_id} text="knowledge.judgeItem" />
        </>
      ) : null}
      {data && isRead && !waits ? (
        <>
          <p>
            <strong>{label}</strong>
          </p>
          <ModelNotice />
          <DataView type={kind === "claim" ? "claim" : "rule"} data={data} passages={passages} />
          {doubts.length > 0 ? (
            <>
              <p>
                <strong>{t("forge.doubts")}</strong>
              </p>
              <ul className="forge-texts">
                {doubts.map((doubt, index) => (
                  <li key={index}>{doubt}</li>
                ))}
              </ul>
            </>
          ) : null}
          <ProposalWriters key={version} code={code} />
          {review_item_id ? <StudyDecision key={review_item_id} review={review} onDecided={onReload} /> : null}
          {isApprover(me, section.area) && status === "draft" && review_status === "open" ? (
            <ProposalEditor
              proposal={proposal}
              data={data}
              passages={passages}
              onSection={onSection}
              onReload={onReload}
            />
          ) : null}
        </>
      ) : null}
    </li>
  );
}

/** Study a section again, with a comment. The old pass stays. */
function RepeatForm({ section, onRepeated }: { section: StudySection; onRepeated: () => void }) {
  const { t } = useTranslation();
  const id = useId();
  const me = useStaffUser();
  const request = useStaffRequest();
  const [comment, setComment, clear] = useStored(`jg.study.comment.${me.id}.${section.id}`, () => "");
  const action = useAction({
    comment_needed: "staff.study.error.comment",
    newer_pass: "staff.study.error.newerPass",
    not_studied: "staff.study.error.newerPass",
    run_active: "staff.study.error.active",
    judgement_required: "forge.judgeFirst",
    forbidden: "staff.review.role",
  });
  useKeepFocus(action.busy);

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const box = event.currentTarget.closest<HTMLElement>(".staff-study");
    void action.run(async () => {
      const body = JSON.stringify({ comment: comment.trim() || null });
      await request(`/api/v1/study-sections/${section.id}/repeat`, { method: "POST", body });
      clear();
      // This form goes away now.
      box?.focus();
      onRepeated();
    });
  }

  return (
    <form className="staff-decide" onSubmit={send}>
      <NoteField
        label={t("staff.study.comment")}
        aria-describedby={id}
        readOnly={action.busy}
        value={comment}
        onChange={(event) => setComment(event.target.value)}
      />
      <p id={id}>{t("staff.study.commentRule")}</p>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <div className="staff-actions">
        <button type="submit" className="button-secondary" aria-busy={action.busy}>
          {t("staff.study.repeat")}
        </button>
      </div>
    </form>
  );
}

interface TextsProps {
  section: StudySection;
  title: Ref<HTMLHeadingElement>;
  onSection: (section: StudySection) => void;
  onReload: () => void;
}

/** The text of the model: what it understood, its answers, its proposals, and its links. */
function Texts({ section, title, onSection, onReload }: TextsProps) {
  const { t } = useTranslation();
  const { understanding, questions, proposals, links, passages } = section;
  // The reason is the same for each answer.
  const refused = questions.find(({ status, can_decide }) => status === "open" && !can_decide);
  // The API gives only the ids of the approved items.
  const items = useAll<KnowledgeItem>(questions.some(({ label }) => label === "APPROVED") ? "/api/v1/knowledge?" : null);
  return (
    <>
      <Block title={t("staff.study.understanding")} ref={title}>
        <ModelNotice />
        {understanding.length === 0 ? <p>{t("notStated")}</p> : null}
        <ul className="staff-history">
          {understanding.map(({ text, label, passage_item_id }, index) => (
            <li key={index}>
              <p>{text}</p>
              <LabelMark label={label} reference={passage_item_id ? refOf(passages, passage_item_id) : undefined} />
            </li>
          ))}
        </ul>
      </Block>
      <Block title={t("staff.study.questions")}>
        <ModelNotice />
        {questions.length === 0 ? <p>{t("notStated")}</p> : null}
        {refused ? <p>{t(reasonKey(refused))}</p> : null}
        <ErrorText>{items.error !== undefined ? t(errorKey(items.error)) : null}</ErrorText>
        <ul className="staff-history">
          {questions.map((question) => (
            <Answer
              key={question.id}
              question={question}
              passages={passages}
              items={items.data}
              onSection={onSection}
              onReload={onReload}
            />
          ))}
        </ul>
      </Block>
      {proposals.length + links.length > 0 ? <p>{t("staff.study.secondPerson")}</p> : null}
      <Block title={t("staff.study.proposals")}>
        {proposals.length === 0 ? <p>{t("staff.study.noProposals")}</p> : null}
        <ul className="staff-history">
          {proposals.map((proposal) => (
            <Proposal
              key={proposal.id}
              proposal={proposal}
              section={section}
              onSection={onSection}
              onReload={onReload}
            />
          ))}
        </ul>
      </Block>
      <Block title={t("staff.study.links")}>
        {links.length === 0 ? <p>{t("staff.study.noLinks")}</p> : null}
        <ul className="staff-history">
          {links.map((link, index) => (
            <StudyLinkCard
              key={link.id}
              link={link}
              number={index + 1}
              onSection={onSection}
              onReload={onReload}
            />
          ))}
        </ul>
      </Block>
    </>
  );
}

/** One section of the study. A pass is one result of it. */
function Section({ id, onRepeated }: { id: string; onRepeated: () => void }) {
  const { t } = useTranslation();
  const me = useStaffUser();
  const [pass, setPass] = useState(id);
  const { data: section, error, reload, update } = useLoad<StudySection>(`/api/v1/study-sections/${pass}`);
  const waiting = section?.proposals.filter(({ judgement_needed }) => judgement_needed) ?? [];
  const first = waiting[0];
  // After a judgement, the next verses or the text of the model get the focus.
  const title = useFocusAfter<HTMLHeadingElement>(
    section && (section.judgement_needed ? (first?.id ?? "other") : "shown"),
  );

  const failed = error !== undefined ? <LoadError error={error} onRetry={reload} /> : null;
  if (!section) return failed ?? <Loading />;
  const { status, passes, passages, reference_removed } = section;
  const isNewest = section.pass_number === passes.at(-1)?.pass_number;
  const canRepeat = isApprover(me, section.area) || hasRole(me, ["developer"]);
  const isStudied = status === "done" || status === "failed";
  return (
    <>
      <p className="staff-meta">
        <span>{t("staff.study.model", { model: section.model })}</span>
        <span>{passages.map(({ ref }) => ref).join(", ")}</span>
      </p>
      {failed}
      {passes.length > 1 ? (
        <SelectField
          label={t("staff.study.pass")}
          value={pass}
          onChange={(event) => setPass(event.target.value)}
          options={passes.map((one) => ({ value: one.id, text: t("staff.study.passNumber", { number: one.pass_number }) }))}
        />
      ) : null}
      {status === "done" ? null : (
        <p>
          {t(`staff.study.states.${status}.${section.error ?? "none"}`, {
            defaultValue: t(`staff.study.states.${status}.none`),
          })}
        </p>
      )}
      {reference_removed ? (
        <p>{t("staff.study.removed")}</p>
      ) : section.judgement_needed ? (
        <Block title={t("staff.study.judge")} ref={title}>
          {first?.review_item_id ? (
            <>
              <p>{t("staff.study.waitingJudgement", { number: waiting.length })}</p>
              <RefHandle code={first.code} />
              <JudgeItem key={first.review_item_id} reviewId={first.review_item_id} onJudged={reload} />
            </>
          ) : (
            <>
              <StudyVerses passages={passages} />
              <p>{t("staff.study.otherPass")}</p>
            </>
          )}
        </Block>
      ) : (
        <>
          {section.comment ? (
            <p>
              <strong>{t("staff.study.commentOf")}</strong> {section.comment}
            </p>
          ) : null}
          {status === "done" ? (
            <Texts section={section} title={title} onSection={(next) => update(() => next)} onReload={reload} />
          ) : null}
          {isNewest && isStudied && canRepeat ? <RepeatForm section={section} onRepeated={onRepeated} /> : null}
        </>
      )}
    </>
  );
}

/** The study of one verse, next to its text. */
export function StudyColumn({ study, passageId }: { study: Study; passageId: string }) {
  const { t } = useTranslation();
  const { runs, run, detail, reload } = study;
  const row = detail.data?.sections.find(({ passage_item_ids }) => passage_item_ids.includes(passageId));
  return (
    <div className="staff-study" tabIndex={-1}>
      {run && row ? (
        // A new pass, or a new state of the section, is a new result.
        <Section
          key={`${row.id}:${row.status}`}
          id={row.id}
          onRepeated={reload}
        />
      ) : run && detail.data ? (
        <p>{t("staff.study.noSection")}</p>
      ) : runs.error !== undefined || detail.error !== undefined ? (
        <LoadError error={runs.error ?? detail.error} onRetry={reload} />
      ) : runs.data && !run ? (
        <p>{t("staff.study.none")}</p>
      ) : (
        <Loading />
      )}
    </div>
  );
}
