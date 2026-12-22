import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, apiFetch } from "../api/client";
import {
  NOT_STATED,
  type InputScript,
  type QuoteCheckRequest,
  type QuoteCheckResponse,
  type QuotePart,
  type QuoteResult,
  type UiLanguage,
  type Verdict,
} from "../api/types";
import { ComparisonTable, hasWords, INPUT_LANG } from "../components/ComparisonTable";
import { CopyCitation } from "../components/CopyCitation";
import { CreditsRow } from "../components/CreditsRow";
import { Nameboard } from "../components/Nameboard";
import { PageImages } from "../components/PageImages";
import { RefHandle } from "../components/RefHandle";
import { EditionsSearched, VerdictLine } from "../components/VerdictLine";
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

/** A result is at level 3 below the verdict of the page, and at level 4 below that of a part. */
type ResultLevel = 3 | 4;
const LABEL_TAG = { 3: "h4", 4: "h5" } as const;

interface StoredVerseProps {
  padas: string[];
  editionTitle: string;
  level: ResultLevel;
}

function StoredVerse({ padas, editionTitle, level }: StoredVerseProps) {
  const { t } = useTranslation();
  const Label = LABEL_TAG[level];
  return (
    <div>
      <Label className="result-label">{t("comparison.stored", { edition: editionTitle })}</Label>
      <blockquote className="stored-verse" lang="sa">
        {padas.map((pada, index) => (
          <p key={index}>{pada}</p>
        ))}
      </blockquote>
    </div>
  );
}

/** The facts that the user must know before they use the result. */
function ResultNotes({ result, verdict }: { result: QuoteResult; verdict: Verdict }) {
  const { t } = useTranslation();
  return (
    <>
      {result.typed_ref === null ? null : (
        <p className="result-note">
          {t("note.reference", { typed: result.typed_ref, ref: result.ref })}
        </p>
      )}
      {result.is_part ? (
        <p className="result-note">{t(verdict === "found" ? "note.part" : "note.short")}</p>
      ) : null}
    </>
  );
}

interface ResultBlockProps {
  result: QuoteResult;
  verdict: Verdict;
  inputScript: InputScript;
  lang: UiLanguage;
  level?: ResultLevel;
  /** The verdict line. Only the first block has it. */
  children?: ReactNode;
}

function ResultBlock({
  result,
  verdict,
  inputScript,
  lang,
  level = 3,
  children,
}: ResultBlockProps) {
  const { t } = useTranslation();
  const nameId = useId();
  const { comparison, edition, translation } = result;
  const Name = `h${level}` as const;
  const Label = LABEL_TAG[level];
  return (
    <article className="result" aria-labelledby={nameId}>
      <div className="result-head">
        <div className="result-lead">
          {children}
          <RefHandle code={result.ref} />
          <ResultNotes result={result} verdict={verdict} />
        </div>
        <Name id={nameId} className="result-name">
          <Nameboard
            board={result.nameboard}
            lang={lang}
            variant={verdict === "found" ? "filled" : "outline"}
          />
        </Name>
      </div>
      {hasWords(comparison) ? (
        <ComparisonTable
          rows={comparison}
          editionTitle={edition.title}
          inputScript={inputScript}
        />
      ) : (
        <StoredVerse padas={result.padas} editionTitle={edition.title} level={level} />
      )}
      <div>
        <Label className="result-label">{t("translation.title")}</Label>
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
      {result.page_images.length > 0 ? (
        <PageImages
          urls={result.page_images}
          numbers={result.page_numbers}
          reference={result.ref}
        />
      ) : null}
    </article>
  );
}

function editionNames(results: QuoteResult[], lang: UiLanguage): string {
  const titles = [...new Set(results.map((result) => result.edition.title))];
  return new Intl.ListFormat(lang).format(titles);
}

interface PartVerdictProps {
  part: QuotePart;
  lang: UiLanguage;
  headingId: string;
}

function PartVerdict({ part, lang, headingId }: PartVerdictProps) {
  const { t } = useTranslation();
  if (part.input_too_short) {
    return (
      <h3 id={headingId} className="part-short">
        {t("part.notConfirmed")}
      </h3>
    );
  }
  // A speaker line has no verse of its own.
  const text =
    part.verdict === "found" && part.results.length === 0 ? t("part.speaker") : undefined;
  return (
    <VerdictLine
      verdict={part.verdict}
      edition={editionNames(part.results, lang)}
      text={text}
      level={3}
      headingId={headingId}
    />
  );
}

/** Give the language of the user text, or undefined if it is not known. */
function partLang({ results, input_script: script }: Pick<QuotePart, "results" | "input_script">): string | undefined {
  const best = results[0];
  if (!best) return undefined;
  if (best.matched_language !== null) return best.matched_language;
  // The Sanskrit text matched. A semantic match is by meaning, and a Devanagari text can be Hindi.
  return best.match_kind === "exact" || best.match_kind === "chars" ? INPUT_LANG[script] : undefined;
}

/** One short sentence when the check used only a part of the text. The backend compares Sanskrit then. */
function ComparedText({ text, lang }: { text: string | null | undefined; lang: string | undefined }) {
  const { t } = useTranslation();
  if (!text) return null;
  return (
    <p className="result-note">
      {t("note.compared")} <q lang={lang}>{text}</q>
    </p>
  );
}

interface PartBlockProps {
  part: QuotePart;
  number: number;
  lang: UiLanguage;
}

function PartBlock({ part, number, lang }: PartBlockProps) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <section className="part" aria-labelledby={`${id}-number ${id}-verdict`}>
      <span id={`${id}-number`} hidden>
        {t("part.number", { number })}
      </span>
      <div>
        <PartVerdict part={part} lang={lang} headingId={`${id}-verdict`} />
      </div>
      <div>
        <p className="part-label">{t("comparison.user")}</p>
        <blockquote className="part-text" lang={partLang(part)}>
          {part.text}
        </blockquote>
      </div>
      <ComparedText text={part.compared_text} lang={INPUT_LANG[part.input_script]} />
      {part.results.map((result) => (
        <ResultBlock
          key={`${result.edition.code} ${result.ref}`}
          result={result}
          verdict={part.verdict}
          inputScript={part.input_script}
          lang={lang}
          level={4}
        />
      ))}
    </section>
  );
}

function summaryKey({ verdict, parts }: QuoteCheckResponse): string {
  // Two true lines can be in a sequence that the text does not have.
  if (verdict === "close_match" && parts.every((part) => part.verdict === "found")) {
    return "summary.apart";
  }
  return `summary.${verdict}`;
}

interface ResultsProps {
  response: QuoteCheckResponse;
  lang: UiLanguage;
}

function PartResults({ response, lang }: ResultsProps) {
  const { t } = useTranslation();
  const { verdict, parts, editions_searched: editionsSearched } = response;
  const hasMiss = parts.some((part) => part.verdict === "not_found" && !part.input_too_short);
  return (
    <>
      <div className="result">
        <VerdictLine
          verdict={verdict}
          text={t(summaryKey(response))}
          editionsSearched={editionsSearched}
        />
      </div>
      {parts.map((part, index) => (
        <PartBlock key={index} part={part} number={index + 1} lang={lang} />
      ))}
      {hasMiss && verdict !== "not_found" ? (
        <div className="part">
          <div>
            <EditionsSearched editions={editionsSearched} />
          </div>
        </div>
      ) : null}
    </>
  );
}

function Results({ response, lang }: ResultsProps) {
  const { verdict, results, editions_searched: editionsSearched } = response;
  if (response.parts.length > 0) return <PartResults response={response} lang={lang} />;
  if (verdict === "not_found") {
    return (
      <div className="result">
        <VerdictLine verdict={verdict} editionsSearched={editionsSearched} />
      </div>
    );
  }
  const edition = editionNames(results, lang);
  const blocks = results.map((result, index) => (
    <ResultBlock
      key={`${result.edition.code} ${result.ref}`}
      result={result}
      verdict={verdict}
      inputScript={response.input_script}
      lang={lang}
    >
      {index === 0 ? (
        <VerdictLine verdict={verdict} edition={edition} editionsSearched={editionsSearched} />
      ) : null}
    </ResultBlock>
  ));
  return (
    <>
      <ComparedText text={response.compared_text} lang={INPUT_LANG[response.input_script]} />
      {blocks}
    </>
  );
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
    const verdict = t(`verdict.name.${response.verdict}`);
    const { parts, results } = response;
    const ready =
      parts.length > 0
        ? t("quote.readyParts", { verdict, total: parts.length })
        : t("quote.ready", { verdict, total: results.length });
    return response.semantic_skipped ? `${ready} ${t("note.noMeaningSearch")}` : ready;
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
      {response?.semantic_skipped ? <p className="result-note">{t("note.noMeaningSearch")}</p> : null}
      {response && !tooShort ? <Results response={response} lang={lang} /> : null}
    </main>
  );
}
