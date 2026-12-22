import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { ApiError } from "../api/client";
import { Loading } from "../components/Loading";
import { RefHandle } from "../components/RefHandle";
import { CheckField, formText, SelectField, TextField } from "./Fields";
import { useAction, useLoad } from "./hooks";
import { Badge, DataTable, DoneText, ErrorText, Part, sectionTitle, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { errorKey, hasRole, useStaffRequest, useStaffUser } from "./session";
import { AREAS } from "./values";

const POLL_MS = 5000;

interface OcrProblem {
  page_id: string;
  page_number: number;
  status: "failed" | "queued";
  error: string | null;
}

interface IntakeFile {
  id: string;
  file_name: string;
  kind: string | null;
  page_count: number | null;
  intake_status: "queued" | "running" | "done" | "failed";
  intake_error: string | null;
  ocr_problems: OcrProblem[];
  /** An OCR job of the file waits or runs. */
  ocr_active: boolean;
}

type Issue = { line: number; code: string; text: string };

interface Preview {
  passages: { ref: string; padas: string[]; page_number: number | null }[];
  issues: Issue[];
  ocr_pages?: number[];
}

const STATUS_BADGES = { queued: "pending", running: "pending", done: "ok", failed: "danger" } as const;

/** The errors of a preview that have a message of their own. */
const PREVIEW_ERRORS = [
  "intake_not_done",
  "needs_ocr",
  "legacy_font",
  "unsupported_type",
  "invalid_text",
  "invalid_xml",
  "xml_not_allowed",
  "invalid_range",
  "range_too_large",
  "page_not_found",
  "page_not_approved",
];

const IMPORT_ERRORS = {
  ref_exists: "staff.intake.refExists",
  unknown_ref: "staff.intake.unknownRef",
  over_limit: "staff.intake.overLimit",
};

/** A button that sends one or more POST requests, one after the other. */
function RunButton({
  paths,
  text,
  label,
  onDone,
}: {
  paths: string[];
  text: string;
  label: string;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const action = useAction();
  const button = useRef<HTMLButtonElement>(null);

  function send() {
    // The button can go away after the action. Find the title while it is there.
    const title = sectionTitle(button.current);
    void action.run(async () => {
      try {
        for (const path of paths) await request(path, { method: "POST" });
      } finally {
        // Some requests can be good before one fails.
        onDone();
      }
      title?.focus();
    });
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        className="button-secondary"
        aria-label={label}
        aria-busy={action.busy}
        onClick={send}
      >
        {text}
      </button>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </>
  );
}

interface OcrProblemsProps {
  file: IntakeFile;
  canWrite: boolean;
  onDone: () => void;
}

/** The pages of a file whose OCR failed, or waits after a failure. */
function OcrProblems({ file, canWrite, onDone }: OcrProblemsProps) {
  const { t } = useTranslation();
  const name = file.file_name;
  const title = t("staff.intake.ocrProblems", { name });
  const path = (problem: OcrProblem) => `/api/v1/pages/${problem.page_id}/ocr`;
  const columns = [t("staff.intake.page"), t("staff.intake.status"), t("staff.intake.reason")];
  return (
    <>
      <h3>{title}</h3>
      <DataTable
        title={title}
        columns={canWrite ? [...columns, t("staff.intake.actions")] : columns}
      >
        {file.ocr_problems.map((problem) => (
          <tr key={problem.page_id}>
            <th scope="row" className="staff-number">
              {problem.page_number}
            </th>
            <td>
              <Badge kind={problem.status === "failed" ? "danger" : "pending"}>
                {t(`staff.intake.ocr.${problem.status}`)}
              </Badge>
            </td>
            <td lang="en">
              <Stated value={problem.error} />
            </td>
            {canWrite ? (
              <td>
                <RunButton
                  paths={[path(problem)]}
                  text={t("staff.intake.runAgain")}
                  label={t("staff.intake.runPage", { number: problem.page_number, name })}
                  onDone={onDone}
                />
              </td>
            ) : null}
          </tr>
        ))}
      </DataTable>
      {canWrite && file.ocr_problems.length > 1 ? (
        <div className="staff-actions">
          <RunButton
            paths={file.ocr_problems.map(path)}
            text={t("staff.intake.runAll")}
            label={t("staff.intake.runAllOf", { name })}
            onDone={onDone}
          />
        </div>
      ) : null}
    </>
  );
}

/** The issues that the parser found, with their line numbers. */
function IssueTable({ title, issues }: { title: string; issues: Issue[] }) {
  const { t } = useTranslation();
  return (
    <>
      <h3>{title}</h3>
      <DataTable
        title={title}
        columns={[t("staff.intake.line"), t("staff.intake.issue"), t("staff.intake.text")]}
      >
        {issues.map((issue, index) => (
          <tr key={index}>
            <th scope="row" className="staff-number">
              {issue.line}
            </th>
            <td className="staff-issue">
              <Badge kind="pending">
                {t(`staff.intake.issues.${issue.code}`, { defaultValue: issue.code })}
              </Badge>
            </td>
            <td translate="no">{issue.text}</td>
          </tr>
        ))}
      </DataTable>
    </>
  );
}

interface PassageListProps {
  fileId: string;
  path: string;
  /** The range of pages of the preview. It is null for the text of the full file. */
  range: { page_from: number; page_to: number } | null;
  canWrite: boolean;
}

/** The verses and the issues of one preview. A writer sends the selected verses to the review. */
function PassageList({ fileId, path, range, canWrite }: PassageListProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const preview = useLoad<Preview>(path);
  const action = useAction(IMPORT_ERRORS);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [refused, setRefused] = useState("");
  const [sent, setSent] = useState<{ passages: number; issues?: Issue[] } | null>(null);
  const { data, error, reload } = preview;

  if (error !== undefined) {
    const code = error instanceof ApiError ? error.code : "";
    const body = error instanceof ApiError ? (error.body as { page_number?: number }) : null;
    return (
      <div className="staff-part-error">
        <ErrorText>
          {PREVIEW_ERRORS.includes(code)
            ? t(`staff.intake.errors.${code}`, { number: body?.page_number })
            : t(errorKey(error))}
        </ErrorText>
        <button type="button" className="button-secondary" onClick={reload}>
          {t("staff.retry")}
        </button>
      </div>
    );
  }
  if (!data) return <Loading />;

  const overLimit = new Set(
    data.issues.filter(({ code }) => code === "over_limit").map(({ text }) => text),
  );

  function toggle(ref: string) {
    const next = new Set(selected);
    if (!next.delete(ref)) next.add(ref);
    setSelected(next);
  }

  const selectable = data.passages.map(({ ref }) => ref).filter((ref) => !overLimit.has(ref));
  const allSelected = selectable.length > 0 && selectable.every((ref) => selected.has(ref));

  function selectAll(on: boolean) {
    setSelected(new Set(on ? selectable : []));
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const area = formText(new FormData(event.currentTarget), "area");
    setSent(null);
    // Keep the order of the text.
    const refs = data!.passages.map(({ ref }) => ref).filter((ref) => selected.has(ref));
    if (refs.length === 0) {
      action.setError("staff.intake.selectFirst");
      return;
    }
    void action.run(async () => {
      try {
        // Only the answer of a range of pages has issues.
        const answer = await request<{ passages: number; issues?: Issue[] }>(
          `/api/v1/files/${fileId}/${range ? "passages" : "import-parsed"}`,
          { method: "POST", body: JSON.stringify({ ...range, area, refs }) },
        );
        setSelected(new Set());
        setSent(answer);
      } catch (cause) {
        if (cause instanceof ApiError) {
          setRefused((cause.body as { ref?: string } | null)?.ref ?? "");
        }
        throw cause;
      }
    });
  }

  const pages = data.ocr_pages ?? [];
  return (
    <>
      {pages.length > 0 ? <p>{t("staff.intake.ocrPages", { pages: pages.join(", ") })}</p> : null}
      {data.issues.length > 0 ? (
        <IssueTable title={t("staff.intake.issuesTitle")} issues={data.issues} />
      ) : null}
      {data.passages.length === 0 ? (
        <p>{t("staff.intake.noVerses")}</p>
      ) : (
        <form className="staff-send" onSubmit={send}>
          <h3>{t("staff.intake.verses")}</h3>
          {canWrite ? (
            <CheckField
              label={t("staff.intake.selectAll")}
              checked={allSelected}
              disabled={selectable.length === 0}
              ref={(box) => {
                if (box) box.indeterminate = !allSelected && selected.size > 0;
              }}
              onChange={(event) => selectAll(event.target.checked)}
            />
          ) : null}
          <DataTable
            title={t("staff.intake.verses")}
            columns={[t("staff.intake.ref"), t("staff.intake.text"), t("staff.intake.page")]}
          >
            {data.passages.map(({ ref, padas, page_number }) => (
              <tr key={ref}>
                <th scope="row">
                  {canWrite ? (
                    <label className="staff-check">
                      <input
                        type="checkbox"
                        aria-label={t("staff.intake.select", { ref })}
                        checked={selected.has(ref)}
                        disabled={overLimit.has(ref)}
                        onChange={() => toggle(ref)}
                      />
                      <RefHandle code={ref} />
                    </label>
                  ) : (
                    <RefHandle code={ref} />
                  )}
                </th>
                <td className="staff-verse" lang="sa" translate="no">
                  {padas.map((pada, index) => (
                    <span key={index} className="staff-pada">
                      {pada}
                    </span>
                  ))}
                </td>
                <td className="staff-number">
                  <Stated value={page_number} />
                </td>
              </tr>
            ))}
          </DataTable>
          {canWrite ? (
            <>
              <SelectField
                label={t("staff.area")}
                name="area"
                choose
                options={AREAS.map((value) => ({ value, text: t(`staff.areas.${value}`) }))}
              />
              <ErrorText>{action.error ? t(action.error, { ref: refused }) : null}</ErrorText>
              <button type="submit" className="button-primary" aria-busy={action.busy}>
                {t("staff.intake.send")}
              </button>
              <DoneText>
                {sent === null ? null : t("staff.intake.sent", { total: sent.passages })}
              </DoneText>
              {sent?.issues?.length ? (
                <IssueTable title={t("staff.intake.sentIssues")} issues={sent.issues} />
              ) : null}
            </>
          ) : null}
        </form>
      )}
    </>
  );
}

/** Open the text editor of one page of a file. */
function OpenPage({ file }: { file: IntakeFile }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const navigate = useNavigate();
  const action = useAction();
  const [missing, setMissing] = useState<number | null>(null);

  function open(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const number = Number(formText(new FormData(event.currentTarget), "page"));
    setMissing(null);
    void action.run(async () => {
      const pages = await request<{ id: string; number: number }[]>(`/api/v1/files/${file.id}/pages`);
      const page = pages.find((other) => other.number === number);
      if (page) await navigate(`/staff/pages/${page.id}/text`);
      else setMissing(number);
    });
  }

  return (
    <form className="staff-filters" onSubmit={open}>
      <TextField
        label={t("staff.intake.pageNumber")}
        name="page"
        type="number"
        required
        min={1}
        max={file.page_count ?? undefined}
      />
      <button type="submit" className="button-secondary" aria-busy={action.busy}>
        {t("staff.review.openEditor")}
      </button>
      <ErrorText>
        {missing !== null
          ? t("staff.intake.errors.page_not_found", { number: missing })
          : action.error
            ? t(action.error)
            : null}
      </ErrorText>
    </form>
  );
}

/** The parse preview of a file. A file with pages can also give the verses of a range of pages. */
function VersePreview({ file, canWrite }: { file: IntakeFile; canWrite: boolean }) {
  const { t } = useTranslation();
  // A scan and a legacy font have no text to parse. The user selects approved pages.
  const full =
    file.kind === "etext" || file.kind === "pdf_text"
      ? `/api/v1/files/${file.id}/parse`
      : null;
  const [range, setRange] = useState<PassageListProps["range"]>(null);
  // Each request for pages reads the server again, also for the same range.
  const [reads, setReads] = useState(0);
  const title = t("staff.intake.versesOf", { name: file.file_name });
  const heading = useRef<HTMLHeadingElement>(null);
  // The button of the user is in the table above, so move to the result.
  useEffect(() => heading.current?.focus(), []);

  function read(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setRange({
      page_from: Number(formText(data, "page_from")),
      page_to: Number(formText(data, "page_to")),
    });
    setReads((value) => value + 1);
  }

  const path = range
    ? `/api/v1/files/${file.id}/passages?page_from=${range.page_from}&page_to=${range.page_to}`
    : full;
  const pageField = (name: string, label: string) => (
    <TextField
      label={label}
      name={name}
      type="number"
      required
      min={1}
      max={file.page_count ?? undefined}
    />
  );
  return (
    <section className="staff-part" aria-label={title}>
      <h2 ref={heading} tabIndex={-1}>
        {title}
      </h2>
      {file.page_count ? (
        <form className="staff-filters" onSubmit={read}>
          {pageField("page_from", t("staff.intake.firstPage"))}
          {pageField("page_to", t("staff.intake.lastPage"))}
          <button type="submit" className="button-secondary">
            {t("staff.intake.readPages")}
          </button>
        </form>
      ) : null}
      {file.page_count ? <OpenPage file={file} /> : null}
      {path ? (
        <PassageList
          key={reads}
          fileId={file.id}
          path={path}
          range={range}
          canWrite={canWrite}
        />
      ) : (
        <p>{t("staff.intake.selectPages")}</p>
      )}
    </section>
  );
}

/** The files of one edition, with the state of their intake. */
function EditionFiles({ edition }: { edition: string }) {
  const { t } = useTranslation();
  // The server permits a change only to these roles.
  const canWrite = hasRole(useStaffUser(), ["developer", "superadmin"]);
  const files = useLoad<IntakeFile[]>(`/api/v1/files?edition=${edition}`);
  const [shown, setShown] = useState<string | null>(null);
  const { data, error, reload } = files;

  // Read the status again only while a job has a file to do.
  useEffect(() => {
    const working = data?.some(
      ({ intake_status, ocr_active }) =>
        ocr_active || intake_status === "queued" || intake_status === "running",
    );
    if (!working) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [data, error, reload]);

  const selected = data?.find((file) => file.id === shown && file.intake_status === "done");
  return (
    <>
      <Part title={t("staff.intake.files")} load={files}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.register.noFiles")}</p>
          ) : (
            <>
              <DataTable
                title={t("staff.intake.files")}
                columns={[
                  t("staff.register.fileName"),
                  t("staff.intake.kind"),
                  t("staff.intake.pageCount"),
                  t("staff.intake.status"),
                  t("staff.intake.actions"),
                ]}
              >
                {list.map((file) => (
                  <tr key={file.id}>
                    <th scope="row" translate="no">
                      {file.file_name}
                    </th>
                    <td>{t(`staff.intake.kinds.${file.kind ?? "unknown"}`)}</td>
                    <td className="staff-number">
                      <Stated value={file.page_count} />
                    </td>
                    <td>
                      <Badge kind={STATUS_BADGES[file.intake_status]}>
                        {t(`staff.intake.statuses.${file.intake_status}`)}
                      </Badge>
                      {file.intake_error ? <p lang="en">{file.intake_error}</p> : null}
                    </td>
                    <td>
                      {file.intake_status === "done" ? (
                        <button
                          type="button"
                          className="button-secondary"
                          aria-label={t("staff.intake.showOf", { name: file.file_name })}
                          aria-pressed={file.id === shown}
                          onClick={() => setShown(file.id)}
                        >
                          {t("staff.intake.show")}
                        </button>
                      ) : null}
                      {file.intake_status === "failed" && canWrite ? (
                        <RunButton
                          paths={[`/api/v1/files/${file.id}/intake`]}
                          text={t("staff.intake.runAgain")}
                          label={t("staff.intake.runFile", { name: file.file_name })}
                          onDone={reload}
                        />
                      ) : null}
                    </td>
                  </tr>
                ))}
              </DataTable>
              {list
                .filter((file) => file.ocr_problems.length > 0)
                .map((file) => (
                  <OcrProblems key={file.id} file={file} canWrite={canWrite} onDone={reload} />
                ))}
            </>
          )
        }
      </Part>
      {selected ? <VersePreview key={selected.id} file={selected} canWrite={canWrite} /> : null}
    </>
  );
}

export function IntakePage() {
  const { t } = useTranslation();
  const editions = useLoad<{ id: string; code: string; title: string }[]>("/api/v1/editions");
  const [edition, setEdition] = useState("");
  return (
    <>
      <PageTitle title={t("staff.pages.intake")} />
      <Part title={t("staff.register.editions")} load={editions}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.register.noEditions")}</p>
          ) : (
            <SelectField
              label={t("staff.upload.edition")}
              choose
              value={edition}
              onChange={(event) => setEdition(event.target.value)}
              options={list.map(({ id, code, title }) => ({ value: id, text: `${code}: ${title}` }))}
            />
          )
        }
      </Part>
      {edition ? <EditionFiles key={edition} edition={edition} /> : null}
    </>
  );
}
