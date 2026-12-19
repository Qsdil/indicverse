import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, apiFetch } from "../api/client";
import {
  NOT_STATED,
  type InputScript,
  type QuoteCheckRequest,
  type QuoteCheckResponse,
  type QuoteResult,
  type UiLanguage,
  type Verdict,
} from "../api/types";
import { ComparisonTable } from "../components/ComparisonTable";
import { CopyCitation } from "../components/CopyCitation";
import { CreditsRow } from "../components/CreditsRow";
import { Nameboard } from "../components/Nameboard";
import { RefHandle } from "../components/RefHandle";
import { VerdictLine } from "../components/VerdictLine";
import "./QuoteChecker.css";

const MAX_TEXT = 1000;

type ErrorKind = "rateLimit" | "network" | "server";
type CheckState =
  | { status: "idle" | "loading" }
  | { status: "done"; response: QuoteCheckResponse }
  | { status: "error"; kind: ErrorKind };

function errorKind(error: unknown): ErrorKind {
  if (!(error instanceof ApiError)) return "network";
  return error.status === 429 ? "rateLimit" : "server";
}

function citationOf({ ref, edition, credits }: QuoteResult): string {
  const year = edition.year === null ? "" : `, ${edition.year}`;
  const translator = credits.translator === NOT_STATED ? "" : ` ${credits.translator}.`;
  return `${ref}, ${edition.title}${year}.${translator}`;
}

/** Run one check at a time. A new check cancels the check before it. */
function useQuoteCheck() {
  const [state, setState] = useState<CheckState>({ status: "idle" });
  const active = useRef<{ body: string; controller: AbortController } | null>(null);

  useEffect(
    () => () => {
      active.current?.controller.abort();
      active.current = null;
    },
    [],
  );

  async function check(request: QuoteCheckRequest) {
    const body = JSON.stringify(request);
    // A double click must not count, or store, the same check two times.
    if (active.current?.body === body) return;
    active.current?.controller.abort();
    const current = { body, controller: new AbortController() };
    active.current = current;
    setState({ status: "loading" });
    let next: CheckState;
    try {
      const response = await apiFetch<QuoteCheckResponse>("/api/v1/quote/check", {
        method: "POST",
        body,
        signal: current.controller.signal,
      });
      next = { status: "done", response };
    } catch (error) {
      next = { status: "error", kind: errorKind(error) };
    }
    if (active.current !== current) return;
    active.current = null;
    setState(next);
  }

  return { state, check };
}

function StoredVerse({ padas, editionTitle }: { padas: string[]; editionTitle: string }) {
  const { t } = useTranslation();
  return (
    <div>
      <h4>{t("comparison.stored", { edition: editionTitle })}</h4>
      <blockquote className="stored-verse" lang="sa">
        {padas.map((pada, index) => (
          <p key={index}>{pada}</p>
        ))}
      </blockquote>
    </div>
  );
}

interface ResultBlockProps {
  result: QuoteResult;
  variant: "filled" | "outline";
  inputScript: InputScript;
  lang: UiLanguage;
  /** The verdict line. Only the first block has it. */
  children?: ReactNode;
}

function ResultBlock({ result, variant, inputScript, lang, children }: ResultBlockProps) {
  const { t } = useTranslation();
  const nameId = useId();
  const { comparison, edition, translation } = result;
  return (
    <article className="result" aria-labelledby={nameId}>
      <div className="result-head">
        <div className="result-lead">
          {children}
          <RefHandle code={result.ref} />
        </div>
        <h3 id={nameId}>
          <Nameboard board={result.nameboard} lang={lang} variant={variant} />
        </h3>
      </div>
      {comparison.length > 0 ? (
        <ComparisonTable
          rows={comparison}
          editionTitle={edition.title}
          inputScript={inputScript}
        />
      ) : (
        <StoredVerse padas={result.padas} editionTitle={edition.title} />
      )}
      <div>
        <h4>{t("translation.title")}</h4>
        {translation ? (
          <p className="result-translation" lang={translation.language}>
            {translation.text}
          </p>
        ) : (
          <p className="result-translation">{t("notStated")}</p>
        )}
      </div>
      <CreditsRow credits={result.credits} />
      <CopyCitation citation={citationOf(result)} />
    </article>
  );
}

interface ResultsProps {
  response: QuoteCheckResponse;
  lang: UiLanguage;
}

function Results({ response, lang }: ResultsProps) {
  const { verdict, results, editions_searched: editionsSearched } = response;
  if (verdict === "not_found") {
    return (
      <div className="result">
        <VerdictLine verdict={verdict} editionsSearched={editionsSearched} />
      </div>
    );
  }
  const titles = [...new Set(results.map((result) => result.edition.title))];
  const edition = new Intl.ListFormat(lang).format(titles);
  return results.map((result, index) => (
    <ResultBlock
      key={`${result.edition.code} ${result.ref}`}
      result={result}
      variant={verdict === "found" ? "filled" : "outline"}
      inputScript={response.input_script}
      lang={lang}
    >
      {index === 0 ? (
        <VerdictLine verdict={verdict} edition={edition} editionsSearched={editionsSearched} />
      ) : null}
    </ResultBlock>
  ));
}

export function QuoteChecker() {
  const { t, i18n } = useTranslation();
  const lang: UiLanguage = i18n.language === "hi" ? "hi" : "en";
  const [text, setText] = useState("");
  const [consent, setConsent] = useState(false);
  const { state, check } = useQuoteCheck();
  const id = useId();

  const title = `${t("quote.title")} | ${t("app.name")}`;
  useEffect(() => {
    document.title = title;
  }, [title]);

  const quote = text.trim();
  // Count code points, as the server does.
  const length = [...quote].length;
  const tooLong = length > MAX_TEXT;
  const loading = state.status === "loading";
  const response = state.status === "done" ? state.response : null;
  const tooShort = response?.input_too_short === true;

  function submit(event: FormEvent) {
    event.preventDefault();
    void check({ text: quote, ui_language: lang, consent });
  }

  function announcement(): string {
    if (!response) return "";
    if (tooShort) return t("quote.tooShort");
    const verdict: Verdict = response.verdict;
    return t("quote.ready", {
      verdict: t(`verdict.name.${verdict}`),
      total: response.results.length,
    });
  }

  return (
    <main className="quote-page">
      <meta name="description" content={t("quote.description")} />
      <header>
        <h1>{t("quote.title")}</h1>
        <p>{t("quote.intro")}</p>
      </header>
      <form className="quote-form" onSubmit={submit}>
        <label htmlFor={`${id}-text`}>{t("quote.input")}</label>
        <p id={`${id}-hint`} className="quote-help">
          {t("quote.hint")}
        </p>
        <textarea
          id={`${id}-text`}
          name="quote"
          rows={4}
          autoComplete="off"
          spellCheck={false}
          value={text}
          onChange={(event) => setText(event.target.value)}
          aria-invalid={tooLong}
          aria-describedby={`${id}-hint ${id}-count ${id}-limit`}
        />
        <div className="quote-limit">
          <p id={`${id}-limit`} aria-live="polite">
            {tooLong ? t("quote.tooLong") : null}
          </p>
          <p id={`${id}-count`} className="quote-count">
            {`${length} / ${MAX_TEXT}`}
          </p>
        </div>
        <div>
          <label className="quote-consent">
            <input
              type="checkbox"
              name="consent"
              checked={consent}
              onChange={(event) => setConsent(event.target.checked)}
              aria-describedby={`${id}-consent`}
            />
            {t("quote.consent")}
          </label>
          <p id={`${id}-consent`} className="quote-help">
            {t("quote.consentHelp")}
          </p>
        </div>
        <button
          type="submit"
          className="button-primary"
          disabled={length === 0 || tooLong}
          aria-busy={loading}
        >
          {loading ? t("quote.checking") : t("quote.check")}
        </button>
        {state.status === "error" ? (
          <p className="quote-error" role="alert">
            {t(`error.${state.kind}`)}
          </p>
        ) : null}
      </form>
      <p role="status" className={tooShort ? "quote-notice" : "visually-hidden"}>
        {announcement()}
      </p>
      {response && !tooShort ? <Results response={response} lang={lang} /> : null}
    </main>
  );
}
