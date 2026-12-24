import { useEffect, useRef, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import type { EverydayQuestion, RuleQuestions as Questions } from "../api/questions";
import { LabelMark } from "../components/LabelMark";
import { SelectField } from "./Fields";
import { AreaField, ModelNotice } from "./ForgeParts";
import { useAction, useKeepFocus, useLoad, useRefusal, useStored } from "./hooks";
import { Badge, ErrorText, Part } from "./PageParts";
import { isApprover, STATE_ICONS } from "./review";
import { hasCode, useStaffRequest, useStaffUser } from "./session";
import { languageName } from "./values";

const LANGUAGES = ["en", "hi"] as const;
// MAX_QUESTIONS and MAX_LENGTH in backend/app/modules/questions/service.py.
const MAX_QUESTIONS = 20;
const MAX_LENGTH = 300;
const EMPTY: EverydayQuestion = { language: "en", text: "" };

const pathOf = (code: string) => `/api/v1/knowledge/${encodeURIComponent(code)}/questions`;

/** The questions of a rule. The label tells that they are not the text of a source. */
export function QuestionList({ questions }: { questions: EverydayQuestion[] }) {
  const { t } = useTranslation();
  return (
    <>
      <LabelMark label="INFERENCE" />
      <ModelNotice />
      <ul className="forge-texts" aria-label={t("staff.questions.title")}>
        {questions.map(({ language, text }, index) => (
          <li key={index} lang={language}>
            {text}
          </li>
        ))}
      </ul>
    </>
  );
}

interface Row extends EverydayQuestion {
  /** Why the server refused the question. */
  reason?: string;
}

/** The entry of the user. The version is the one that the user read. */
interface Entry {
  version: number | null;
  rows: Row[];
  /** The questions that a different person saved at the same time. */
  newer?: Questions;
}

/** The text of the editor. It stays in the tab until the save. Null: the editor is closed. */
function useEntry(code: string) {
  const me = useStaffUser();
  return useStored<Entry | null>(`jg.questions.${me.id}.${code}`, () => null);
}

interface EditorProps {
  code: string;
  version: number | null;
  questions: EverydayQuestion[];
  onSaved: (saved: Questions) => void;
}

/** Change or write the questions of a rule. A save makes a version that a different expert approves. */
export function QuestionsEditor({ code, version, questions, onSaved }: EditorProps) {
  const { t, i18n } = useTranslation();
  const request = useStaffRequest();
  const [entry, setEntry, clear] = useEntry(code);
  const action = useAction({
    stale_version: "staff.questions.stale",
    question_refused: "staff.questions.refused",
    rule_not_active: "staff.questions.notActive",
    forbidden: "staff.review.role",
  });
  const { box, refuse } = useRefusal<HTMLFormElement>(action.busy);
  const add = useRef<HTMLButtonElement>(null);
  const moved = useRef<"add" | "remove" | null>(null);
  useKeepFocus(action.busy);

  // A new question gets the focus. After a remove, its button is not there.
  const count = entry?.rows.length ?? 0;
  useEffect(() => {
    if (moved.current === "add") [...(box.current?.querySelectorAll("textarea") ?? [])].at(-1)?.focus();
    if (moved.current === "remove") add.current?.focus();
    moved.current = null;
  }, [count, box]);

  if (entry === null) {
    return (
      <button
        type="button"
        className="button-secondary"
        onClick={() => {
          moved.current = "add";
          setEntry({ version, rows: questions.length > 0 ? questions : [EMPTY] });
        }}
      >
        {t(version === null ? "staff.questions.write" : "staff.questions.change")}
      </button>
    );
  }

  const { rows, newer } = entry;
  const setRow = (index: number, change: Partial<Row>) =>
    setEntry({
      ...entry,
      rows: rows.map((row, place) => (place === index ? { ...row, reason: undefined, ...change } : row)),
    });

  function save(event: FormEvent) {
    event.preventDefault();
    // The server refuses a question by its position, so an empty row goes away first.
    const sent = rows.filter(({ text }) => text.trim());
    if (sent.length === 0) {
      action.setError("forge.needsQuestion");
      return;
    }
    const now: Entry = { ...entry, version: entry?.version ?? null, rows: sent };
    setEntry(now);
    void action.run(async () => {
      try {
        const body = JSON.stringify({
          base_version: now.version,
          questions: sent.map(({ language, text }) => ({ language, text: text.trim() })),
        });
        const saved = await request<Questions>(pathOf(code), { method: "PUT", body });
        setEntry(null);
        clear();
        onSaved(saved);
      } catch (error) {
        if (hasCode(error, "stale_version")) {
          const other = await request<Questions>(pathOf(code));
          setEntry({ ...now, version: other.version, newer: other });
        }
        if (error instanceof ApiError && error.code === "question_refused") {
          const { questions: found } = error.body as { questions: { position: number; reason: string }[] };
          const reasonAt = new Map(found.map(({ position, reason }) => [position, reason]));
          setEntry({ ...now, rows: sent.map((row, index) => ({ ...row, reason: reasonAt.get(index) })) });
          refuse();
        }
        throw error;
      }
    });
  }

  return (
    <form ref={box} className="staff-entry" onSubmit={save} noValidate>
      <p>{t("staff.questions.effect")}</p>
      {newer ? (
        <div className="rule-notice">
          <p>
            <strong>{t("staff.questions.newer", { version: newer.version })}</strong>
          </p>
          <QuestionList questions={newer.questions} />
        </div>
      ) : null}
      <fieldset className="forge-editor" disabled={action.busy}>
        {rows.map((row, index) => (
          <div key={index} className="staff-question">
            <AreaField
              label={t("staff.questions.one", { number: index + 1 })}
              lang={row.language}
              maxLength={MAX_LENGTH}
              value={row.text}
              error={row.reason ? t(`staff.questions.reasons.${row.reason}`, { defaultValue: row.reason }) : null}
              onChange={(event) => setRow(index, { text: event.target.value })}
            />
            <div className="staff-actions">
              <SelectField
                label={t("staff.questions.language", { number: index + 1 })}
                value={row.language}
                onChange={(event) => setRow(index, { language: event.target.value as Row["language"] })}
                options={LANGUAGES.map((value) => ({ value, text: languageName(value, i18n.language) }))}
              />
              <button
                type="button"
                className="button-secondary"
                onClick={() => {
                  moved.current = "remove";
                  setEntry({ ...entry, rows: rows.filter((_, place) => place !== index) });
                }}
              >
                {t("staff.questions.remove", { number: index + 1 })}
              </button>
            </div>
          </div>
        ))}
        <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
        <div className="staff-actions">
          <button
            ref={add}
            type="button"
            className="button-secondary"
            disabled={rows.length >= MAX_QUESTIONS}
            onClick={() => {
              moved.current = "add";
              setEntry({ ...entry, rows: [...rows, EMPTY] });
            }}
          >
            {t("staff.questions.add")}
          </button>
          <button type="submit" className="button-primary" aria-busy={action.busy}>
            {t("staff.questions.save")}
          </button>
          <button
            type="button"
            className="button-secondary"
            onClick={() => {
              setEntry(null);
              clear();
            }}
          >
            {t("staff.cancel")}
          </button>
        </div>
      </fieldset>
    </form>
  );
}

/** The everyday questions at their rule. Only approved questions show here. */
export function RuleQuestions({ code, area }: { code: string; area: string }) {
  const { t } = useTranslation();
  const me = useStaffUser();
  const load = useLoad<Questions>(pathOf(code));
  return (
    <Part title={t("staff.questions.title")} load={load}>
      {({ version, status, stale, used_version, review_item_id, review_status, questions }) => {
        const used = status === "approved" && !stale;
        return (
          <>
            {used ? (
              <>
                <p>{t("staff.questions.used")}</p>
                <QuestionList questions={questions} />
              </>
            ) : null}
            {version === null ? <p>{t("staff.questions.none")}</p> : null}
            {stale ? <p>{t("staff.questions.old")}</p> : null}
            {!used && version !== null && status !== null ? (
              <p className="staff-meta">
                <span>{t("staff.version", { version })}</span>
                <Badge kind={STATE_ICONS[status]}>{t(`staff.states.${status}`)}</Badge>
              </p>
            ) : null}
            {!used && used_version !== null ? (
              <p>{t("staff.questions.usedVersion", { version: used_version })}</p>
            ) : null}
            {review_item_id && review_status === "open" ? (
              <Link className="staff-link" to={`/staff/review?item=${review_item_id}`}>
                {t("staff.questions.openReview", { version })}
              </Link>
            ) : isApprover(me, area) ? (
              <QuestionsEditor code={code} version={version} questions={questions} onSaved={load.reload} />
            ) : null}
          </>
        );
      }}
    </Part>
  );
}
