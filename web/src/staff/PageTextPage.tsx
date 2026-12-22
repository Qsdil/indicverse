import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useBlocker, useParams } from "react-router";
import { Loading } from "../components/Loading";
import { OcrDiff, type DiffRow, type ImageData, type Slot } from "./components/OcrDiff";
import { PageImage } from "./components/PageImage";
import { NoteField } from "./Fields";
import { useAction, useLoad, type Load } from "./hooks";
import { Badge, DateTime, DoneText, ErrorText, Part, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { STATE_ICONS } from "./review";
import { hasCode, useStaffRequest, useStaffUser } from "./session";

// The same number as MAX_PAGE_TEXT in backend/app/modules/texts/routes.py.
const MAX_TEXT = 10_000;

interface PageData {
  id: string;
  number: number;
  file_name: string;
  text_layer: string | null;
  has_clean_image: boolean;
}

interface Version {
  id: string;
  version: number;
  text: string;
  status: string;
  created_at: string;
  reason: string | null;
}

interface OcrState {
  status: string | null;
  error: string | null;
  a: { text: string } | null;
  b: { text: string } | null;
}

/** Give the text as a textarea holds it. */
const asInput = (text: string) => text.replace(/\r\n?/g, "\n");

/**
 * Give for each row the line of the text that belongs to it, or -1. The rows and the lines keep
 * their order.
 * A line belongs to a row if it is one of the two readings. So a repeated line, for example a
 * speaker line, counts only for its own row.
 */
function linesOfRows(lines: string[], rows: DiffRow[]): number[] {
  const fits = (row: number, line: number) =>
    lines[line] === rows[row].line_a || lines[line] === rows[row].line_b;
  // A match near the place of its row is better. Each match is better than no match.
  const gain = (row: number, line: number) => 1_000_000 - Math.abs(row - line);
  // best[r][l] is the best score of the rows from r and the lines from l.
  const best = Array.from({ length: rows.length + 1 }, () =>
    new Array<number>(lines.length + 1).fill(0),
  );
  for (let row = rows.length - 1; row >= 0; row--) {
    for (let line = lines.length - 1; line >= 0; line--) {
      const match = fits(row, line) ? gain(row, line) + best[row + 1][line + 1] : 0;
      best[row][line] = Math.max(match, best[row + 1][line], best[row][line + 1]);
    }
  }
  const found = new Array<number>(rows.length).fill(-1);
  let row = 0;
  let line = 0;
  while (row < rows.length && line < lines.length) {
    if (fits(row, line) && best[row][line] === gain(row, line) + best[row + 1][line + 1]) {
      found[row++] = line++;
    } else if (best[row][line] === best[row + 1][line]) row++;
    else line++;
  }
  return found;
}

/**
 * Put a reading of one row in the text. It takes the place of the line of this row. If the text
 * has no such line, the reading goes in the order of the rows: after the nearest row before it,
 * or before the nearest row after it. Thus the next click finds it.
 */
function copyLine(text: string, rows: DiffRow[], index: number, line: string): string {
  const lines = text ? text.split("\n") : [];
  const found = linesOfRows(lines, rows);
  if (found[index] >= 0) lines[found[index]] = line;
  else {
    // The places go up with the rows, so the largest one is from the nearest row before.
    const before = Math.max(-1, ...found.slice(0, index));
    const next = found.slice(index + 1).find((place) => place >= 0);
    lines.splice(before >= 0 ? before + 1 : (next ?? lines.length), 0, line);
  }
  return lines.join("\n");
}

const countOf = (text: string, line: string) =>
  text.split("\n").filter((other) => other === line).length;

/** The versions of the text, the newest first. An old version is a struck row. */
function Versions({ versions }: { versions: Version[] }) {
  const { t } = useTranslation();
  if (versions.length === 0) return <p>{t("staff.pageText.noVersions")}</p>;
  return (
    <ol className="staff-history" aria-label={t("staff.pageText.versions")}>
      {[...versions].reverse().map((row) => {
        // A newer approved text takes the place of an older one. A newer draft does not.
        const by = versions.find(
          ({ version, status }) =>
            version > row.version && (row.status === "replaced" || status === "approved"),
        );
        const old = row.status === "rejected" || by !== undefined;
        return (
          <li key={row.version}>
            <p className="staff-history-title">
              <strong>{t("staff.version", { version: row.version })}</strong>
              <Badge kind={STATE_ICONS[row.status] ?? "plain"}>
                {t(`staff.states.${row.status}`)}
              </Badge>
              <DateTime value={row.created_at} />
              {by && row.status !== "rejected" ? (
                <span>{t("staff.pageText.replacedBy", { version: by.version })}</span>
              ) : null}
            </p>
            <p className="staff-verse staff-page-text" lang="sa">
              {old ? <s>{row.text}</s> : row.text}
            </p>
            <p>
              {t("staff.review.versionReason")} <Stated value={row.reason} />
            </p>
          </li>
        );
      })}
    </ol>
  );
}

// The app opens these pages when the session ends, or when it needs a code.
const SESSION_PAGES = ["/staff/login", "/staff/totp"];

/** The unsaved text of a page. It stays in the tab while the user logs in again. */
interface Draft {
  text: string;
  reason: string;
  base: number | null;
}

function readDraft(key: string): Draft | null {
  try {
    return JSON.parse(sessionStorage.getItem(key) ?? "null") as Draft | null;
  } catch {
    return null;
  }
}

/**
 * Ask before the page with unsaved text goes away. Do not stop a session page: a request waits
 * for that page, and the editor cannot work without a session. Keep the text instead.
 */
function LeaveWarning({ dirty, keep }: { dirty: boolean; keep: () => boolean }) {
  const { t } = useTranslation();
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    if (!dirty || currentLocation.pathname === nextLocation.pathname) return false;
    // If the browser cannot keep the text, the user must decide.
    return !(SESSION_PAGES.includes(nextLocation.pathname) && keep());
  });

  useEffect(() => {
    if (!dirty) return;
    // The browser shows its own question before a reload or a close of the tab.
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (blocker.state !== "blocked") return null;
  return (
    <div className="staff-leave" role="alertdialog" aria-labelledby="leave-title">
      <h2 id="leave-title">{t("staff.pageText.notSaved")}</h2>
      <div className="staff-actions">
        <button
          type="button"
          className="button-primary"
          // eslint-disable-next-line jsx-a11y/no-autofocus -- The safe choice gets the focus.
          autoFocus
          onClick={() => blocker.reset()}
        >
          {t("staff.pageText.stay")}
        </button>
        <button type="button" className="button-danger" onClick={() => blocker.proceed()}>
          {t("staff.pageText.leave")}
        </button>
      </div>
    </div>
  );
}

interface EditorProps {
  page: PageData;
  first: Version[];
  ocr: OcrState;
  rows: DiffRow[] | null;
}

function Editor({ page, first, ocr, rows }: EditorProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const path = `/api/v1/pages/${page.id}/text`;
  const me = useStaffUser();
  // The key has the user, so a different user of the tab does not get the text.
  const draftKey = `jg.pageText.${me.id}.${page.id}`;
  const [draft] = useState(() => readDraft(draftKey));
  const [versions, setVersions] = useState(first);
  const [start] = useState(() =>
    asInput(first.at(-1)?.text ?? page.text_layer ?? ocr.a?.text ?? ocr.b?.text ?? ""),
  );
  const [saved, setSaved] = useState(start);
  const [text, setText] = useState(draft?.text ?? start);
  const [reason, setReason] = useState(draft?.reason ?? "");
  // The version that the text of the user comes from.
  // With the version of the kept text, the server refuses a save over a newer version.
  const [base, setBase] = useState(draft ? draft.base : (first.at(-1)?.version ?? null));
  const [conflict, setConflict] = useState<Version | null>(null);
  const [message, setMessage] = useState<string | null>(
    draft ? t("staff.pageText.restored") : null,
  );
  const [tooLong, setTooLong] = useState(false);
  const [size, setSize] = useState<Omit<ImageData, "src"> | null>(null);
  // For each used reading: the number of its copies in the text after the last click.
  const used = useRef(new Map<string, number>());
  const action = useAction();
  const variant = page.has_clean_image ? "clean" : "original";
  const src = `/api/v1/pages/${page.id}/image?variant=${variant}`;
  const dirty = text !== saved;

  // The editor has the kept text now.
  useEffect(() => sessionStorage.removeItem(draftKey), [draftKey]);

  function keep(): boolean {
    try {
      sessionStorage.setItem(draftKey, JSON.stringify({ text, reason, base } satisfies Draft));
      return true;
    } catch {
      return false;
    }
  }

  function use(index: number, slot: Slot) {
    const row = rows![index];
    const line = (slot === "a" ? row.line_a : row.line_b)!;
    const key = `${index}:${slot}`;
    // A second click changes nothing, also when the rows cannot tell which line is the copy.
    if (countOf(text, line) < (used.current.get(key) ?? Infinity)) {
      const changed = copyLine(text, rows!, index, line);
      used.current.set(key, countOf(changed, line));
      used.current.delete(`${index}:${slot === "a" ? "b" : "a"}`);
      setText(changed);
    }
    setMessage(t("staff.pageText.copied", { number: index + 1 }));
  }

  /** Give the source that the text is equal to. The server examines it again. */
  function origin() {
    if (text === page.text_layer) return "etext";
    if (text === ocr.a?.text) return "ocr_a";
    return text === ocr.b?.text ? "ocr_b" : "edited";
  }

  function send(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    const long = [...text].length > MAX_TEXT;
    setTooLong(long);
    if (long) return;
    const sent = text;
    void action.run(async () => {
      try {
        const body = { text: sent, origin: origin(), base_version: base, reason: reason || null };
        const version = await request<Version>(path, { method: "PUT", body: JSON.stringify(body) });
        setVersions((old) => [...old, version]);
        setBase(version.version);
        setSaved(sent);
        setReason("");
        setConflict(null);
        setMessage(t("staff.pageText.saved", { version: version.version }));
      } catch (error) {
        if (!hasCode(error, "stale_version")) throw error;
        // Keep the text of the user. Show the version that a different person saved.
        const fresh = await request<Version[]>(path);
        const latest = fresh.at(-1)!;
        setVersions(fresh);
        setBase(latest.version);
        setConflict(latest);
      }
    });
  }

  const title = t("staff.pageText.title", { number: page.number, name: page.file_name });
  const conflictTitle = conflict
    ? t("staff.pageText.conflictTitle", { version: conflict.version })
    : "";
  return (
    <>
      <PageTitle title={title} />
      <LeaveWarning dirty={dirty} keep={keep} />
      <div className="staff-editor">
        <div className="staff-editor-image">
          <PageImage
            src={src}
            alt={t("staff.pageText.imageOf", { number: page.number })}
            onSize={(width, height) => setSize({ width, height })}
          />
        </div>
        <div className="staff-editor-text">
          {rows ? (
            <OcrDiff rows={rows} image={size && { src, ...size }} onUse={use} />
          ) : (
            <p>{t("staff.pageText.noOcr")}</p>
          )}
          <form className="staff-send" onSubmit={send}>
            <div className="staff-field staff-text-field">
              <label htmlFor="page-text">{t("staff.pageText.text")}</label>
              <textarea
                id="page-text"
                className="staff-verse"
                lang="sa"
                translate="no"
                spellCheck={false}
                rows={12}
                value={text}
                onChange={(event) => {
                  setText(event.target.value);
                  setMessage(null);
                }}
              />
            </div>
            <NoteField
              label={t("staff.pageText.reason")}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
            {conflict ? (
              <section className="staff-conflict" aria-label={conflictTitle}>
                <h2>{conflictTitle}</h2>
                <p role="alert">{t("staff.pageText.conflict", { version: conflict.version })}</p>
                <p className="staff-verse staff-page-text" lang="sa">
                  {conflict.text}
                </p>
              </section>
            ) : null}
            <ErrorText>
              {tooLong
                ? t("staff.pageText.tooLong", { max: MAX_TEXT })
                : action.error
                  ? t(action.error)
                  : null}
            </ErrorText>
            <button type="submit" className="button-primary" aria-busy={action.busy}>
              {t("staff.pageText.save")}
            </button>
            <DoneText>{message}</DoneText>
          </form>
        </div>
      </div>
      <section className="staff-part" aria-label={t("staff.pageText.versions")}>
        <h2>{t("staff.pageText.versions")}</h2>
        <Versions versions={versions} />
      </section>
    </>
  );
}

function Loaded({ pageId }: { pageId: string }) {
  const { t } = useTranslation();
  const path = `/api/v1/pages/${encodeURIComponent(pageId)}`;
  const page = useLoad<PageData>(path);
  const versions = useLoad<Version[]>(`${path}/text`);
  const ocr = useLoad<OcrState>(`${path}/ocr`);
  const compare = ocr.data?.status === "done" && ocr.data.a !== null && ocr.data.b !== null;
  const diff = useLoad<{ rows: DiffRow[] }>(compare ? `${path}/diff` : null);
  const failed = [page, versions, ocr, diff].find(({ error }) => error !== undefined);

  if (failed) {
    return (
      <>
        <PageTitle title={t("staff.pageText.heading")} />
        <Part title={t("staff.pageText.text")} load={{ ...(failed as Load<unknown>), data: undefined }}>
          {() => null}
        </Part>
      </>
    );
  }
  if (!page.data || !versions.data || !ocr.data || (compare && !diff.data)) return <Loading />;
  return (
    <Editor
      page={page.data}
      first={versions.data}
      ocr={ocr.data}
      rows={diff.data?.rows ?? null}
    />
  );
}

/** The image of a page, the two OCR results, and the editor of the page text. */
export function PageTextPage() {
  const { pageId } = useParams();
  return <Loaded key={pageId} pageId={pageId!} />;
}
