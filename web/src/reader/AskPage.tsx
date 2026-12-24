import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { Asked, EngineAnswer, FactQuestion, Facts } from "../api/engine";
import { ApiError, apiFetch } from "../api/client";
import { FactForm, focusFirstFact } from "../components/FactForm";
import { PageTitle } from "../staff/PageTitle";
import { hasCode, useStaffSession } from "../staff/session";
import { AnswerSafety, AnswerView, SafeBox } from "./AnswerView";

// MAX_QUERY in backend/app/modules/engine/select.py.
const MAX_QUESTION = 2000;
const SAMPLES = ["exam", "anger", "duties"] as const;

type Step = "ask" | "facts";
interface StepError {
  step: Step;
  key: string;
  /** The user must log in again. */
  login: boolean;
}

function errorKey(error: unknown): string {
  if (!(error instanceof ApiError)) return "error.network";
  if (error.code === "path_off") return "ask.error.pathOff";
  if (error.code === "csrf") return "ask.error.sessionChanged";
  if (error.status === 401) return "ask.error.session";
  if (error.status === 404) return "ask.error.situation";
  if (error.status === 422) return "ask.error.invalid";
  return error.status === 429 ? "error.rateLimit" : "ask.error.server";
}

/**
 * Run one request at a time. An error stays on the page, so that the user keeps the entries.
 * The staff pages open the login page for a 401. Here, that would remove the question.
 */
function useSteps() {
  const { refresh } = useStaffSession();
  const active = useRef<{ step: Step; controller: AbortController } | null>(null);
  const [busy, setBusy] = useState<Step | null>(null);
  const [error, setError] = useState<StepError | null>(null);

  useEffect(
    () => () => {
      active.current?.controller.abort();
      active.current = null;
    },
    [],
  );

  async function run<T>(step: Step, path: string, body: unknown): Promise<T | null> {
    // A double click must not send the same request two times.
    if (active.current?.step === step) return null;
    active.current?.controller.abort();
    const current = { step, controller: new AbortController() };
    active.current = current;
    setBusy(step);
    const loginAgain = error?.login === true;
    setError(null);
    let result: T | null = null;
    let failed: StepError | null = null;
    try {
      // The user logged in again in a different tab. That session has a new CSRF token.
      if (loginAgain) await refresh();
      result = await apiFetch<T>(path, {
        method: "POST",
        body: JSON.stringify(body),
        signal: current.controller.signal,
      });
    } catch (cause) {
      failed = {
        step,
        key: errorKey(cause),
        login: cause instanceof ApiError && cause.status === 401,
      };
      // Do not send the request again, because the session can have a different user.
      if (hasCode(cause, "csrf")) await refresh().catch(() => {});
    }
    if (active.current !== current) return null;
    active.current = null;
    setBusy(null);
    setError(failed);
    return result;
  }

  return { busy, error, run };
}

interface Situation {
  asked: Asked;
  missing: FactQuestion[];
  known: FactQuestion[];
}

/** Put the facts that are not stated first. The facts that the last answer needs lead. */
function sortFacts(situation: Situation, facts: Facts, questions: FactQuestion[]): Situation {
  const all = new Map<string, FactQuestion>();
  for (const fact of [...questions, ...situation.missing, ...situation.known]) {
    if (!all.has(fact.name)) all.set(fact.name, fact);
  }
  const isKnown = ({ name }: FactQuestion) =>
    name in facts.values && !questions.some((question) => question.name === name);
  const list = [...all.values()];
  return { ...situation, missing: list.filter((fact) => !isKnown(fact)), known: list.filter(isKnown) };
}

function ErrorText({ error, step }: { error: StepError | null; step: Step }) {
  const { t } = useTranslation();
  if (error?.step !== step) return null;
  return (
    <div className="ask-error" role="alert">
      <p>{t(error.key)}</p>
      {error.login ? (
        <a href="/ask" target="_blank" rel="noopener">
          {t("ask.logIn")}
        </a>
      ) : null}
    </div>
  );
}

export function AskPage() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [question, setQuestion] = useState("");
  const [situation, setSituation] = useState<Situation | null>(null);
  const [answer, setAnswer] = useState<EngineAnswer | null>(null);
  const [changed, setChanged] = useState(false);
  // The question of the present facts and answer.
  const [askedText, setAskedText] = useState("");
  const factChanges = useRef(0);
  const { busy, error, run } = useSteps();
  const questionField = useRef<HTMLTextAreaElement>(null);
  const factsHeading = useRef<HTMLHeadingElement>(null);
  const factForm = useRef<HTMLFormElement>(null);
  const answerHeading = useRef<HTMLHeadingElement>(null);

  const text = question.trim();
  // Count code points, as the server does.
  const length = [...text].length;
  const tooLong = length > MAX_QUESTION;
  const asked = situation?.asked;

  // Each step moves the focus to its heading. So a screen reader reads the new part.
  useEffect(() => {
    if (answer) answerHeading.current?.focus();
    else if (asked) factsHeading.current?.focus();
  }, [asked, answer]);

  async function ask() {
    // Without a language, the server uses the language of the question.
    const language = i18n.language === "hi" ? { language: "hi" } : {};
    const found = await run<Asked>("ask", "/api/v1/ask", { query: text, ...language });
    if (!found) return;
    setChanged(false);
    setAskedText(text);
    setAnswer(found.answer);
    setSituation({ asked: found, missing: found.questions, known: found.known });
  }

  async function confirm(facts: Facts) {
    if (!situation) return;
    const path = `/api/v1/ask/${situation.asked.situation_id}/facts`;
    const changesAtSend = factChanges.current;
    const found = await run<EngineAnswer>("facts", path, facts);
    if (!found) return;
    // The user can change a fact while the request runs. This answer is then for the old facts.
    setChanged(factChanges.current !== changesAtSend);
    setAnswer(found);
    setSituation(sortFacts(situation, facts, found.questions));
  }

  const questionChanged = asked && text !== askedText ? t("ask.changed") : null;

  function questionOf(fact: string): string {
    const all = [...(answer?.questions ?? []), ...(situation?.missing ?? []), ...(situation?.known ?? [])];
    return all.find(({ name }) => name === fact)?.question ?? fact.replaceAll("_", " ");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void ask();
  }

  return (
    <main className="reader-page">
      <meta name="description" content={t("ask.description")} />
      <PageTitle title={t("ask.title")} />
      <p className="reader-text">{t("ask.intro")}</p>
      <form className="ask-form" onSubmit={submit}>
        <label htmlFor={`${id}-question`}>{t("ask.question")}</label>
        <p id={`${id}-hint`} className="reader-help">
          {t("ask.hint")}
        </p>
        <textarea
          ref={questionField}
          id={`${id}-question`}
          name="question"
          rows={4}
          autoComplete="off"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          aria-invalid={tooLong}
          aria-describedby={`${id}-hint ${id}-support ${id}-limit`}
        />
        <p id={`${id}-support`} className="support-line">
          {t("ask.support")}
        </p>
        <p id={`${id}-limit`} className="ask-limit" aria-live="polite">
          {tooLong ? t("ask.tooLong", { max: MAX_QUESTION }) : null}
        </p>
        <button
          type="submit"
          className="button-primary"
          disabled={length === 0 || tooLong}
          aria-busy={busy === "ask"}
        >
          {busy === "ask" ? t("ask.working") : t("ask.send")}
        </button>
        <ErrorText error={error} step="ask" />
      </form>
      {asked ? null : (
        <section className="ask-samples">
          <h2 id={`${id}-samples`}>{t("ask.samples")}</h2>
          <ul aria-labelledby={`${id}-samples`}>
            {SAMPLES.map((name) => (
              <li key={name}>
                <button
                  type="button"
                  className="button-secondary"
                  onClick={() => {
                    setQuestion(t(`ask.sample.${name}`));
                    questionField.current?.focus();
                  }}
                >
                  {t(`ask.sample.${name}`)}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <p role="status" className="ask-wait">
        {busy ? t("ask.wait") : null}
      </p>
      {asked?.care && !answer ? (
        <SafeBox language={asked.language} texts={[asked.care_message, asked.support]} />
      ) : null}
      {/* A new question hides the old answer. Its safety message stays until the new answer. */}
      {answer && busy === "ask" ? <AnswerSafety answer={answer} /> : null}
      {situation && situation.asked.situation_id !== null ? (
        // The old facts are not for the new question. They come back if its request fails.
        <section className="ask-facts" aria-labelledby={`${id}-facts`} hidden={busy === "ask"}>
          <h2 id={`${id}-facts`} ref={factsHeading} tabIndex={-1}>
            {t("ask.facts.title")}
          </h2>
          {questionChanged ? <p className="answer-message">{questionChanged}</p> : null}
          <p className="reader-text">{t("ask.facts.intro")}</p>
          {situation.asked.llm_available ? null : <p className="reader-text">{t("ask.facts.noLlm")}</p>}
          <FactForm
            key={situation.asked.situation_id}
            ref={factForm}
            facts={situation.asked.facts}
            missing={situation.missing}
            known={situation.known}
            busy={busy === "facts"}
            onChange={() => {
              factChanges.current += 1;
              setChanged(true);
            }}
            onConfirm={(facts) => void confirm(facts)}
          />
          <ErrorText error={error} step="facts" />
        </section>
      ) : null}
      {answer && busy !== "ask" ? (
        <AnswerView
          answer={answer}
          changed={questionChanged ?? (changed ? t("answer.changed") : null)}
          questionOf={questionOf}
          headingRef={answerHeading}
          onGoToFacts={() => focusFirstFact(factForm.current)}
        />
      ) : null}
    </main>
  );
}
