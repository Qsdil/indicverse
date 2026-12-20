import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import { RefHandle } from "../components/RefHandle";
import { CheckField, filledFields, formText, SelectField, TextField } from "./Fields";
import { useAction, useLoad } from "./hooks";
import { DataTable, DateTime, DoneText, ErrorText, FormPanel, Part, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { hasCode, hasRole, useStaffRequest, useStaffUpload, useStaffUser } from "./session";
import { AREAS, PERIODS, RIGHTS, TAGS } from "./values";

const MAX_FILE_BYTES = 200 * 1024 * 1024;

interface Source {
  id: string;
  code: string;
  title_en: string;
  title_iast: string;
  title_dev: string;
  author: string;
  tradition_tags: string[];
  period: string;
  language: string;
  area: string;
}

interface Edition {
  id: string;
  source_id: string;
  code: string;
  title: string;
  editor: string;
  publisher: string;
  year: number | null;
  rights_status: string;
}

const CODE_ERRORS = { code_exists: "staff.register.codeExists" };

const option = (item: { id: string; code: string }, title: string) => ({
  value: item.id,
  text: `${item.code}: ${title}`,
});

function SourceForm({ onCreated }: { onCreated: (source: Source) => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const action = useAction(CODE_ERRORS);

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const names = formText(data, "aliases").split(",");
    const body = {
      ...filledFields(data, [
        "code",
        "title_en",
        "title_iast",
        "title_dev",
        "title_hi",
        "author",
        "period",
        "language",
        "script",
        "area",
      ]),
      aliases: names.map((name) => name.trim()).filter(Boolean),
      tradition_tags: data.getAll("tradition_tags"),
    };
    void action.run(async () => {
      const source = await request<Source>("/api/v1/sources", {
        method: "POST",
        body: JSON.stringify(body),
      });
      form.reset();
      onCreated(source);
    });
  }

  return (
    <form className="staff-entry" aria-label={t("staff.register.addSource")} onSubmit={create}>
      <div className="staff-fields">
        <TextField label={t("staff.register.code")} name="code" required maxLength={50} autoComplete="off" />
        <TextField label={t("staff.register.titleEn")} name="title_en" required />
        <TextField label={t("staff.register.titleIast")} name="title_iast" />
        <TextField label={t("staff.register.titleDev")} name="title_dev" />
        <TextField label={t("staff.register.titleHi")} name="title_hi" />
        <TextField label={t("staff.register.aliases")} name="aliases" />
        <TextField label={t("staff.register.author")} name="author" />
        <TextField label={t("staff.register.language")} name="language" />
        <TextField label={t("staff.register.script")} name="script" />
        <SelectField
          label={t("staff.register.period")}
          name="period"
          choose
          options={PERIODS.map((value) => ({ value, text: t(`staff.periods.${value}`) }))}
        />
        <SelectField
          label={t("staff.area")}
          name="area"
          choose
          options={AREAS.map((value) => ({ value, text: t(`staff.areas.${value}`) }))}
        />
      </div>
      <fieldset className="staff-tags">
        <legend>{t("staff.optional", { label: t("staff.register.tags") })}</legend>
        {TAGS.map((tag) => (
          <CheckField key={tag} label={t(`staff.tags.${tag}`)} name="tradition_tags" value={tag} />
        ))}
      </fieldset>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <button type="submit" className="button-primary" aria-busy={action.busy}>
        {t("staff.register.saveSource")}
      </button>
    </form>
  );
}

interface SourceFile {
  id: string;
  file_name: string;
  sha256: string;
  mime: string;
  size: number;
  created_at: string;
}

const SIZE_UNITS = [
  { unit: "byte", from: 1 },
  { unit: "kilobyte", from: 1024 },
  { unit: "megabyte", from: 1024 ** 2 },
];

/** Give a size in the biggest unit that keeps the number at 1 or more. */
function FileSize({ bytes }: { bytes: number }) {
  const { i18n } = useTranslation();
  const { unit, from } = SIZE_UNITS.filter((item) => bytes >= item.from).at(-1) ?? SIZE_UNITS[0];
  const text = new Intl.NumberFormat(i18n.language, {
    style: "unit",
    unit,
    unitDisplay: "short",
    maximumFractionDigits: unit === "byte" ? 0 : 1,
  }).format(bytes / from);
  return <span title={String(bytes)}>{text}</span>;
}

interface FilesPartProps {
  editions: Edition[];
  /** This number grows after each upload. */
  uploads: number;
}

/** The files of one edition. The user selects the edition. */
function FilesPart({ editions, uploads }: FilesPartProps) {
  const { t } = useTranslation();
  const [edition, setEdition] = useState("");
  const files = useLoad<SourceFile[]>(edition ? `/api/v1/editions/${edition}/files` : null);
  const { reload } = files;

  useEffect(() => {
    if (uploads > 0) reload();
  }, [uploads, reload]);

  return (
    <section className="staff-part" aria-label={t("staff.register.files")}>
      <h2>{t("staff.register.files")}</h2>
      <SelectField
        label={t("staff.register.filesEdition")}
        choose
        value={edition}
        onChange={(event) => setEdition(event.target.value)}
        options={editions.map((item) => option(item, item.title))}
      />
      {edition ? (
        <Part title={t("staff.register.files")} load={files}>
          {(list) =>
            list.length === 0 ? (
              <p>{t("staff.register.noFiles")}</p>
            ) : (
              <DataTable
                title={t("staff.register.files")}
                columns={[
                  t("staff.register.fileName"),
                  t("staff.register.fileType"),
                  t("staff.register.fileSize"),
                  t("staff.register.fileHash"),
                  t("staff.register.fileAdded"),
                ]}
              >
                {list.map((file) => (
                  <tr key={file.id}>
                    <th scope="row" translate="no">
                      {file.file_name}
                    </th>
                    <td translate="no">{file.mime}</td>
                    <td className="staff-number staff-nowrap">
                      <FileSize bytes={file.size} />
                    </td>
                    <td>
                      <span className="staff-id">{file.sha256}</span>
                    </td>
                    <td className="staff-nowrap">
                      <DateTime value={file.created_at} />
                    </td>
                  </tr>
                ))}
              </DataTable>
            )
          }
        </Part>
      ) : null}
    </section>
  );
}

interface EditionFormProps {
  sources: Source[];
  onCreated: (edition: Edition) => void;
}

function EditionForm({ sources, onCreated }: EditionFormProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const action = useAction(CODE_ERRORS);

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const { year, ...texts } = filledFields(data, [
      "source_id",
      "code",
      "title",
      "editor",
      "publisher",
      "year",
      "rights_status",
      "licence_note",
    ]);
    const body = {
      ...texts,
      ...(year ? { year: Number(year) } : {}),
      show_page_images: data.has("show_page_images"),
    };
    void action.run(async () => {
      const edition = await request<Edition>("/api/v1/editions", {
        method: "POST",
        body: JSON.stringify(body),
      });
      form.reset();
      onCreated(edition);
    });
  }

  return (
    <form className="staff-entry" aria-label={t("staff.register.addEdition")} onSubmit={create}>
      <div className="staff-fields">
        <SelectField
          label={t("staff.register.source")}
          name="source_id"
          choose
          options={sources.map((source) => option(source, source.title_en))}
        />
        <TextField label={t("staff.register.code")} name="code" required maxLength={50} autoComplete="off" />
        <TextField label={t("staff.register.title")} name="title" required />
        <TextField label={t("staff.register.editor")} name="editor" />
        <TextField label={t("staff.register.publisher")} name="publisher" />
        <TextField label={t("staff.register.year")} name="year" type="number" min={1} max={9999} />
        <SelectField
          label={t("staff.register.rights")}
          name="rights_status"
          options={RIGHTS.map((value) => ({ value, text: t(`staff.rights.${value}`) }))}
        />
        <TextField label={t("staff.register.licenceNote")} name="licence_note" />
      </div>
      <CheckField label={t("staff.register.pageImages")} name="show_page_images" />
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <button type="submit" className="button-primary" aria-busy={action.busy}>
        {t("staff.register.saveEdition")}
      </button>
    </form>
  );
}

/** Browsers give text/xml to an XML file. The server accepts only the equal type application/xml. */
function withServerType(file: File): File {
  return file.type === "text/xml" ? new File([file], file.name, { type: "application/xml" }) : file;
}

/** Give the id of the first file if the error says that the file is a duplicate. */
function firstFileId(error: unknown): string | null {
  if (!(error instanceof ApiError) || !hasCode(error, "duplicate_file")) return null;
  return (error.body as { existing_file_id?: string }).existing_file_id ?? null;
}

interface UploadFormProps {
  editions: Edition[];
  onUploaded: (fileName: string) => void;
}

function UploadForm({ editions, onUploaded }: UploadFormProps) {
  const { t } = useTranslation();
  const upload = useStaffUpload();
  const action = useAction({
    duplicate_file: "staff.upload.duplicate",
    413: "staff.upload.tooLarge",
    415: "staff.upload.wrongType",
  });
  const [file, setFile] = useState<File | null>(null);
  const [percent, setPercent] = useState(0);
  const [firstFile, setFirstFile] = useState<string | null>(null);
  const [stopped, setStopped] = useState(false);
  const current = useRef<AbortController>(null);
  const sendButton = useRef<HTMLButtonElement>(null);

  // Stop the upload when the user leaves the page.
  useEffect(() => () => current.current?.abort(), []);

  function cancel() {
    // The Cancel button goes away.
    sendButton.current?.focus();
    current.current?.abort();
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (action.busy) return;
    const form = event.currentTarget;
    const edition = formText(new FormData(form), "edition");
    setFirstFile(null);
    setStopped(false);
    if (!file) {
      action.setError("staff.upload.selectFirst");
      return;
    }
    // The server can close the connection before it reads a large file. Then it gives no message.
    if (file.size > MAX_FILE_BYTES) {
      action.setError("staff.upload.tooLarge");
      return;
    }
    const body = new FormData();
    body.set("file", withServerType(file));
    setPercent(0);
    const controller = new AbortController();
    current.current = controller;
    void action.run(async () => {
      try {
        const saved = await upload<{ file_name: string }>(
          `/api/v1/editions/${edition}/files`,
          body,
          (part) => setPercent(Math.floor(part * 100)),
          controller.signal,
        );
        form.reset();
        setFile(null);
        onUploaded(saved.file_name);
      } catch (error) {
        if (controller.signal.aborted) {
          setStopped(true);
          return;
        }
        setFirstFile(firstFileId(error));
        throw error;
      }
    });
  }

  return (
    <form className="staff-entry" aria-label={t("staff.upload.title")} onSubmit={send}>
      <div className="staff-fields">
        <SelectField
          label={t("staff.upload.edition")}
          name="edition"
          choose
          options={editions.map((edition) => option(edition, edition.title))}
        />
        <TextField
          label={t("staff.upload.file")}
          type="file"
          optional={false}
          accept=".pdf,.txt,.json,.xml,.png,.jpg,.jpeg,.tif,.tiff"
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </div>
      {action.error ? (
        <div role="alert">
          <p className="staff-error">{t(action.error)}</p>
          {firstFile ? (
            <p>
              {/* The API has no route for one file. The audit log has the record of its upload. */}
              <Link className="staff-link" to={`/staff/audit?${new URLSearchParams({ target_type: "file", target_id: firstFile })}`}>
                {t("staff.upload.firstFile")}
              </Link>
            </p>
          ) : null}
        </div>
      ) : null}
      {action.busy ? (
        <div className="staff-progress">
          <progress max={100} value={percent} aria-label={t("staff.upload.progress")} />
          <span>{percent < 100 ? `${percent}%` : t("staff.upload.checking")}</span>
          <button type="button" className="button-secondary" onClick={cancel}>
            {t("staff.upload.cancel")}
          </button>
        </div>
      ) : null}
      <DoneText>{stopped ? t("staff.upload.stopped") : null}</DoneText>
      <button
        ref={sendButton}
        type="submit"
        className="button-primary"
        aria-busy={action.busy}
      >
        {t(action.busy ? "staff.upload.sending" : "staff.upload.send")}
      </button>
    </form>
  );
}

export function RegisterPage() {
  const { t } = useTranslation();
  // The server permits a change only to these roles.
  const canWrite = hasRole(useStaffUser(), ["developer", "superadmin"]);
  const sources = useLoad<Source[]>("/api/v1/sources");
  const editions = useLoad<Edition[]>("/api/v1/editions");
  const [savedSource, setSavedSource] = useState<string | null>(null);
  const [savedEdition, setSavedEdition] = useState<string | null>(null);
  const [savedFile, setSavedFile] = useState<string | null>(null);
  const [uploads, setUploads] = useState(0);

  const saved = (name: string | null) =>
    canWrite ? (
      <DoneText>{name ? t("staff.register.saved", { name }) : null}</DoneText>
    ) : null;

  return (
    <>
      <PageTitle title={t("staff.pages.register")} />
      <Part title={t("staff.register.sources")} load={sources}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.register.noSources")}</p>
          ) : (
            <DataTable
              title={t("staff.register.sources")}
              columns={[
                t("staff.register.code"),
                t("staff.register.title"),
                t("staff.register.author"),
                t("staff.register.period"),
                t("staff.area"),
                t("staff.register.tags"),
                t("staff.register.language"),
              ]}
            >
              {list.map((source) => (
                <tr key={source.id}>
                  <th scope="row">
                    <RefHandle code={source.code} />
                  </th>
                  <td>
                    <ul className="staff-plain-list">
                      <li>{source.title_en}</li>
                      <li>
                        <Stated value={source.title_dev} lang="sa" />
                      </li>
                      <li>
                        <Stated value={source.title_iast} lang="sa-Latn" />
                      </li>
                    </ul>
                  </td>
                  <td>
                    <Stated value={source.author} />
                  </td>
                  <td>{t(`staff.periods.${source.period}`)}</td>
                  <td>{t(`staff.areas.${source.area}`)}</td>
                  <td>
                    <Stated
                      value={source.tradition_tags.map((tag) => t(`staff.tags.${tag}`)).join(", ")}
                    />
                  </td>
                  <td>
                    <Stated value={source.language} />
                  </td>
                </tr>
              ))}
            </DataTable>
          )
        }
      </Part>
      {canWrite ? (
        <FormPanel title={t("staff.register.addSource")}>
          <SourceForm
            onCreated={(source) => {
              sources.update((list) => [...list, source]);
              setSavedSource(source.code);
            }}
          />
        </FormPanel>
      ) : null}
      {saved(savedSource)}
      <Part title={t("staff.register.editions")} load={editions}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.register.noEditions")}</p>
          ) : (
            <DataTable
              title={t("staff.register.editions")}
              columns={[
                t("staff.register.code"),
                t("staff.register.title"),
                t("staff.register.source"),
                t("staff.register.editor"),
                t("staff.register.publisher"),
                t("staff.register.year"),
                t("staff.register.rights"),
              ]}
            >
              {list.map((edition) => (
                <tr key={edition.id}>
                  <th scope="row">
                    <RefHandle code={edition.code} />
                  </th>
                  <td>{edition.title}</td>
                  <td translate="no">
                    {sources.data?.find(({ id }) => id === edition.source_id)?.code ?? (
                      <span className="staff-id">{edition.source_id}</span>
                    )}
                  </td>
                  <td>
                    <Stated value={edition.editor} />
                  </td>
                  <td>
                    <Stated value={edition.publisher} />
                  </td>
                  <td className="staff-number">
                    <Stated value={edition.year} />
                  </td>
                  <td>{t(`staff.rights.${edition.rights_status}`)}</td>
                </tr>
              ))}
            </DataTable>
          )
        }
      </Part>
      {editions.data?.length ? <FilesPart editions={editions.data} uploads={uploads} /> : null}
      {canWrite && sources.data?.length ? (
        <FormPanel title={t("staff.register.addEdition")}>
          <EditionForm
            sources={sources.data}
            onCreated={(edition) => {
              editions.update((list) => [...list, edition]);
              setSavedEdition(edition.code);
            }}
          />
        </FormPanel>
      ) : null}
      {saved(savedEdition)}
      {canWrite && editions.data?.length ? (
        <FormPanel title={t("staff.upload.title")}>
          <UploadForm
            editions={editions.data}
            onUploaded={(name) => {
              setSavedFile(name);
              setUploads((count) => count + 1);
            }}
          />
        </FormPanel>
      ) : null}
      {saved(savedFile)}
    </>
  );
}
