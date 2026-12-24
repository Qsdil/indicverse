import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";
import { Loading } from "../components/Loading";
import { RefHandle } from "../components/RefHandle";
import { PageImage } from "./components/PageImage";
import { useLoad, type Load } from "./hooks";
import { Badge, ErrorText, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { STATE_ICONS } from "./review";
import { errorKey } from "./session";
import { StudyColumn } from "./StudyColumn";
import { StudyRuns, useStudy, type Study } from "./StudyRuns";

// The order of the parts on the screen.
const COLUMNS = ["image", "text", "translation", "commentary", "study"] as const;
type Column = (typeof COLUMNS)[number];
/** On a wide screen, each group is one column. Without the study, each part is one column. */
const GROUPS: Column[][] = [["image"], ["text", "translation", "commentary"], ["study"]];
type Query = Record<"edition" | "chapter" | "verse", string>;

interface Note {
  item_id: string;
  language: string;
  text: string;
}

interface Passage {
  item_id: string;
  ref: string;
  chapter: number | null;
  verse: number | null;
  text_dev: string;
  iast: string;
  status: string;
  version: number;
  translations: (Note & { translator: string })[];
  commentaries: (Note & { commentator: string; school: string })[];
  pages: { id: string; number: number }[];
}

interface Entry {
  dictionary: string;
  headword: string;
  grammar: string;
  senses: string[];
}

interface WordForm {
  form: string;
  entries: Entry[];
}

// The punctuation, the dandas, and the digits at the two edges of a word.
const EDGES = /^([^\p{L}\p{M}]*)(.*?)([^\p{L}\p{M}]*)$/su;

interface Selected {
  key: string;
  word: string;
}

/** A text with one button for each word. The spaces and the lines stay as they are. */
function Words(props: {
  id: string;
  text: string;
  lang: string;
  selected: Selected | null;
  onSelect: (selected: Selected | null) => void;
}) {
  const { id, text, lang, selected, onSelect } = props;
  if (!text) return <Stated value={null} />;
  return (
    <p className="staff-verse staff-page-text" lang={lang} translate="no">
      {text.split(/(\s+)/).map((token, index) => {
        const [, before, word, after] = EDGES.exec(token)!;
        if (!word) return token;
        const key = `${id}-${index}`;
        const pressed = selected?.key === key;
        return (
          <span key={key}>
            {before}
            <button
              type="button"
              className="staff-word"
              aria-pressed={pressed}
              onClick={() => onSelect(pressed ? null : { key, word })}
            >
              {word}
            </button>
            {after}
          </span>
        );
      })}
    </p>
  );
}

function Entries({ word }: { word: string }) {
  const { t } = useTranslation();
  const id = useId();
  const { data, error } = useLoad<WordForm[]>(`/api/v1/words?q=${encodeURIComponent(word)}`);
  const entries = data?.flatMap((form) => form.entries);
  return (
    <section className="staff-entries" aria-labelledby={id} aria-live="polite">
      <h4 id={id}>{t("staff.reading.entries", { word })}</h4>
      {error !== undefined ? <ErrorText>{t(errorKey(error))}</ErrorText> : null}
      {entries === undefined && error === undefined ? <Loading /> : null}
      {entries?.length === 0 ? <p>{t("staff.reading.noEntry")}</p> : null}
      {entries?.map((entry, index) => (
        <div key={index}>
          <p className="staff-meta">
            <strong lang="sa">{entry.headword}</strong>
            <Stated value={entry.grammar} />
            <span className="staff-muted">{entry.dictionary}</span>
          </p>
          <ul>
            {entry.senses.map((sense, place) => (
              <li key={place}>{sense}</li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function Notes({ notes }: { notes: (Note & { by: ReactNode })[] }) {
  if (notes.length === 0) return <Stated value={null} />;
  return notes.map((note) => (
    <div key={note.item_id}>
      <p className="staff-translation staff-page-text" lang={note.language}>
        {note.text}
      </p>
      <p className="staff-meta staff-muted">{note.by}</p>
    </div>
  ));
}

function Part({ column, children }: { column: Column; children: ReactNode }) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <section className="staff-reader-part" aria-labelledby={id}>
      <h3 id={id}>{t(`staff.reading.${column}`)}</h3>
      {children}
    </section>
  );
}

function Reading({ passage, shown, study }: { passage: Passage; shown: Column[]; study: Study }) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<Selected | null>(null);
  const words = { selected, onSelect: setSelected };
  const parts: Record<Column, () => ReactNode> = {
    image: () =>
      passage.pages.length === 0 ? (
        <Stated value={null} />
      ) : (
        passage.pages.map((page) => (
          <PageImage
            key={page.id}
            src={`/api/v1/pages/${page.id}/image?variant=original`}
            alt={t("staff.pageText.imageOf", { number: page.number })}
            boxLabel={t("staff.pageText.imageOf", { number: page.number })}
            onSize={() => {}}
          />
        ))
      ),
    text: () => (
      <>
        <Words id="dev" text={passage.text_dev} lang="sa" {...words} />
        <Words id="iast" text={passage.iast} lang="sa-Latn" {...words} />
        {selected ? <Entries key={selected.key} word={selected.word} /> : null}
      </>
    ),
    translation: () => (
      <Notes
        notes={passage.translations.map((row) => ({
          ...row,
          by: <Stated value={row.translator} />,
        }))}
      />
    ),
    commentary: () => (
      <Notes
        notes={passage.commentaries.map((row) => ({
          ...row,
          by: (
            <>
              <Stated value={row.commentator} />
              <Stated value={row.school} />
            </>
          ),
        }))}
      />
    ),
    study: () => <StudyColumn study={study} passageId={passage.item_id} />,
  };
  return (
    <article className="staff-reader-passage">
      <div className="staff-meta">
        <h2>
          <RefHandle code={passage.ref} />
        </h2>
        <Badge kind={STATE_ICONS[passage.status] ?? "plain"}>
          {t(`staff.states.${passage.status}`)}
        </Badge>
        <span>{t("staff.version", { version: passage.version })}</span>
      </div>
      <div className={`staff-reader-parts${shown.includes("study") ? " staff-reader-studied" : ""}`}>
        {GROUPS.filter((group) => group.some((column) => shown.includes(column))).map((group) => (
          <div key={group[0]} className="staff-reader-group">
            {group
              .filter((column) => shown.includes(column))
              .map((column) => (
                <Part key={column} column={column}>
                  {parts[column]()}
                </Part>
              ))}
          </div>
        ))}
      </div>
    </article>
  );
}

interface Edition {
  id: string;
  code: string;
  title: string;
}

interface PlaceFormProps {
  query: Query;
  editions: Load<Edition[]>;
  onOpen: (query: Query) => void;
}

/** The fields that select a place in an edition. */
function PlaceForm({ query, editions, onOpen }: PlaceFormProps) {
  const { t } = useTranslation();
  const [fields, setFields] = useState(query);
  // A move to a different place puts that place in the fields.
  const [last, setLast] = useState(query);
  if (query.edition !== last.edition || query.chapter !== last.chapter || query.verse !== last.verse) {
    setLast(query);
    setFields(query);
  }

  function send(event: FormEvent) {
    event.preventDefault();
    onOpen(fields);
  }

  const number = (name: "chapter" | "verse") => (
    <div className="staff-field staff-reader-number">
      <label htmlFor={`reading-${name}`}>{t(`staff.reading.${name}`)}</label>
      <input
        id={`reading-${name}`}
        type="number"
        min={0}
        required={name === "chapter" && fields.verse !== ""}
        value={fields[name]}
        onChange={(event) => setFields({ ...fields, [name]: event.target.value })}
      />
    </div>
  );
  return (
    <form className="staff-reader-form" onSubmit={send}>
      <div className="staff-field">
        <label htmlFor="reading-edition">{t("staff.reading.edition")}</label>
        <select
          id="reading-edition"
          required
          value={fields.edition}
          onChange={(event) => setFields({ ...fields, edition: event.target.value })}
        >
          <option value="">{t("staff.choose")}</option>
          {editions.data?.map(({ code, title }) => (
            <option key={code} value={code}>
              {code}: {title}
            </option>
          ))}
        </select>
      </div>
      {number("chapter")}
      {number("verse")}
      <button type="submit" className="button-primary">
        {t("staff.reading.open")}
      </button>
      <ErrorText>{editions.error !== undefined ? t(errorKey(editions.error)) : null}</ErrorText>
    </form>
  );
}

/** A key in these elements has its own function. */
const OWN_KEYS = 'input:not([type="checkbox"]), select, textarea, .staff-image-box';

interface PlaceProps {
  query: Query;
  shown: Column[];
  study: Study;
  onMove: (chapter: number, verse: number) => void;
}

/** The passages of one verse, and the move to the next verse. */
function Place({ query, shown, study, onMove }: PlaceProps) {
  const { t } = useTranslation();
  const { edition, chapter, verse } = query;
  // With a chapter and a verse, the answer continues into the next verses and chapters.
  const at = chapter ? `&chapter=${chapter}&verse=${verse || 0}` : "";
  const { data, error, reload } = useLoad<{ items: Passage[] }>(
    `/api/v1/reading/${encodeURIComponent(edition)}?limit=50${at}`,
  );

  const items = data?.items ?? [];
  const first = items[0];
  const missing =
    data !== undefined &&
    (first === undefined ||
      (chapter !== "" && first.chapter !== Number(chapter)) ||
      (verse !== "" && first.verse !== Number(verse)));
  const sameVerse = (row: Passage) => row.chapter === first.chapter && row.verse === first.verse;
  const passages = missing ? [] : items.filter(sameVerse);
  // A URL cannot hold a passage with no number, so the move goes past it.
  const to = items.find(
    (row) => row.chapter !== null && row.verse !== null && (missing || !sameVerse(row)),
  );

  function move() {
    if (to) onMove(to.chapter!, to.verse!);
  }

  useEffect(() => {
    function press(event: KeyboardEvent) {
      if (event.key !== "ArrowRight" || event.defaultPrevented) return;
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.target instanceof Element && event.target.closest(OWN_KEYS)) return;
      move();
    }
    document.addEventListener("keydown", press);
    return () => document.removeEventListener("keydown", press);
  });

  const place = [chapter, verse].filter(Boolean).join(".");
  return (
    <>
      <div className="staff-actions">
        <button type="button" className="button-secondary" aria-disabled={!to} onClick={move}>
          {t("staff.reading.next")}
        </button>
        <span className="staff-muted">{t("staff.reading.keys")}</span>
      </div>
      {/* A screen reader reads the new place after a move. */}
      <p className="visually-hidden" role="status">
        {passages.map((row) => row.ref).join(", ")}
      </p>
      {error !== undefined ? (
        <div className="staff-part-error">
          <ErrorText>{t(errorKey(error))}</ErrorText>
          <button type="button" className="button-secondary" onClick={reload}>
            {t("staff.retry")}
          </button>
        </div>
      ) : data === undefined ? (
        <Loading />
      ) : null}
      {missing ? (
        <p>{place ? t("staff.reading.missing", { place }) : t("staff.reading.empty")}</p>
      ) : null}
      {passages.map((row) => (
        <Reading key={row.item_id} passage={row} shown={shown} study={study} />
      ))}
    </>
  );
}

const digits = (value: string | null) => (value && /^\d+$/.test(value) ? value : "");

/** The page image, the text, the translation, the commentary, and the study of a verse. */
export function ReadingPage() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const chapter = digits(params.get("chapter"));
  const query: Query = {
    edition: params.get("edition") ?? "",
    chapter,
    verse: chapter ? digits(params.get("verse")) : "",
  };
  const hidden = (params.get("hide") ?? "").split(",");
  const shown = COLUMNS.filter((column) => !hidden.includes(column));
  const editions = useLoad<Edition[]>("/api/v1/editions");
  const editionId = editions.data?.find(({ code }) => code === query.edition)?.id ?? null;
  const study = useStudy(shown.includes("study") ? editionId : null);

  /** Put the place in the URL. The selection of the columns stays. */
  function open({ edition, chapter, verse }: Query) {
    const next = new URLSearchParams();
    for (const [key, value] of Object.entries({ edition, chapter, verse })) {
      if (value !== "") next.set(key, value);
    }
    const hide = params.get("hide");
    if (hide) next.set("hide", hide);
    setParams(next);
  }

  function show(column: Column, on: boolean) {
    const hide = COLUMNS.filter((other) =>
      other === column ? !on : hidden.includes(other),
    ).join(",");
    const next = new URLSearchParams(params);
    if (hide) next.set("hide", hide);
    else next.delete("hide");
    // A column is not a new place, so the Back button does not go through the columns.
    setParams(next, { replace: true });
  }

  return (
    <>
      <PageTitle title={t("staff.reading.heading")} />
      <PlaceForm query={query} editions={editions} onOpen={open} />
      {query.edition ? (
        <>
          <fieldset className="staff-reader-columns">
            <legend>{t("staff.reading.columns")}</legend>
            {COLUMNS.map((column) => (
              <label key={column}>
                <input
                  type="checkbox"
                  checked={shown.includes(column)}
                  onChange={(event) => show(column, event.target.checked)}
                />
                {t(`staff.reading.${column}`)}
              </label>
            ))}
          </fieldset>
          {editionId && shown.includes("study") ? (
            <StudyRuns key={editionId} study={study} editionId={editionId} />
          ) : null}
          <Place
            query={query}
            shown={shown}
            study={study}
            onMove={(chapter, verse) =>
              open({ ...query, chapter: String(chapter), verse: String(verse) })
            }
          />
        </>
      ) : (
        <p>{t("staff.reading.start")}</p>
      )}
    </>
  );
}
