import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";
import type { BinItem, PurgeLines, Purged } from "../api/bin";
import { ApiError } from "../api/client";
import { useCopy } from "../components/CopyCitation";
import { Loading } from "../components/Loading";
import { RefHandle } from "../components/RefHandle";
import { Dialog, EffectList, ImpactDialog, ReasonDialog, type DeleteTarget } from "./components/ImpactDialog";
import { SelectField, TextField } from "./Fields";
import { useAction, useAll, useLoad } from "./hooks";
import { LeaveQuestion, LeaveWarning } from "./LeaveWarning";
import { Badge, DateTime, DoneText, ErrorText, Part } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { errorKey, hasCode, hasRole, useStaffRequest, useStaffUser } from "./session";
import { languageName } from "./values";

interface Note {
  item_id: string;
}

interface Verse {
  item_id: string;
  ref: string;
  chapter: number | null;
  verse: number | null;
  text_dev: string;
  iast: string;
  translations: (Note & { translator: string; text: string; language: string })[];
  commentaries: (Note & { commentator: string; text: string; language: string })[];
}

interface FinderProps {
  onSelect: (target: DeleteTarget) => void;
  /** A change of this number shows a new search. */
  round: number;
}

/** Find a verse, and select the text to delete. The place stays in the URL for a new login. */
function Finder({ onSelect, round }: FinderProps) {
  const { t, i18n } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const editions = useLoad<{ code: string; title: string }[]>("/api/v1/editions");
  const wanted = {
    edition: search.get("edition") ?? "",
    chapter: search.get("chapter") ?? "",
    verse: search.get("verse") ?? "",
  };
  const [place, setPlace] = useState(wanted);
  const complete = wanted.edition && wanted.chapter && wanted.verse;
  const query = new URLSearchParams({ limit: "1", chapter: wanted.chapter, verse: wanted.verse });
  const found = useLoad<{ items: Verse[] }>(
    complete ? `/api/v1/reading/${encodeURIComponent(wanted.edition)}?${query}` : null,
  );
  const set = (name: keyof typeof place) => (event: { target: { value: string } }) =>
    setPlace((old) => ({ ...old, [name]: event.target.value }));

  function find(event: FormEvent) {
    event.preventDefault();
    const next = { edition: place.edition, chapter: place.chapter.trim(), verse: place.verse.trim() };
    if (next.edition === wanted.edition && next.chapter === wanted.chapter && next.verse === wanted.verse) {
      found.reload();
    } else setSearch(next);
  }

  const [verse] = found.data?.items ?? [];
  // The answer starts at the next verse if this verse is not there.
  const match =
    verse && verse.chapter === Number(wanted.chapter) && verse.verse === Number(wanted.verse) ? verse : null;
  const button = (type: DeleteTarget["type"], id: string, label: string) => (
    <button type="button" className="button-danger" onClick={() => onSelect({ type, id, ref: match!.ref })}>
      {label}
    </button>
  );

  return (
    <>
      <p>{t("bin.findHelp")}</p>
      <form className="staff-reader-form" onSubmit={find}>
        <SelectField
          choose
          label={t("staff.reading.edition")}
          value={place.edition}
          onChange={set("edition")}
          options={(editions.data ?? []).map(({ code, title }) => ({ value: code, text: `${code}: ${title}` }))}
        />
        {(["chapter", "verse"] as const).map((name) => (
          <div key={name} className="staff-reader-number">
            <TextField
              label={t(`staff.reading.${name}`)}
              required
              inputMode="numeric"
              pattern="[0-9]+"
              value={place[name]}
              onChange={set(name)}
            />
          </div>
        ))}
        <button type="submit" className="button-secondary">
          {t("bin.show")}
        </button>
      </form>
      <ErrorText>
        {editions.error ?? found.error ? t(errorKey(editions.error ?? found.error)) : null}
      </ErrorText>
      {complete && !found.data && !found.error ? <Loading /> : null}
      <DoneText>
        {complete && found.data && !match ? t("bin.missing", { place: `${wanted.chapter}.${wanted.verse}` }) : null}
      </DoneText>
      {match ? (
        <section key={round} className="staff-source" aria-label={match.ref}>
          <p>
            <RefHandle code={match.ref} />
          </p>
          <p className="staff-verse" lang="sa">
            {match.text_dev}
          </p>
          <div className="staff-actions">
            {button("passage", match.item_id, t("bin.deleteVerse", { ref: match.ref }))}
          </div>
          {match.translations.map((note) => (
            <div key={note.item_id}>
              <p lang={note.language}>{note.text}</p>
              {button(
                "translation",
                note.item_id,
                t("bin.deleteTranslation", { name: note.translator, language: languageName(note.language, i18n.language) }),
              )}
            </div>
          ))}
          {match.commentaries.map((note) => (
            <div key={note.item_id}>
              <p lang={note.language}>{note.text}</p>
              {button(
                "commentary",
                note.item_id,
                t("bin.deleteCommentary", { name: note.commentator, language: languageName(note.language, i18n.language) }),
              )}
            </div>
          ))}
        </section>
      ) : null}
    </>
  );
}

const RESTORE_ERRORS = { ref_exists: "bin.error.refExists", not_in_bin: "bin.error.notInBin" };

interface RestoreProps {
  item: BinItem;
  onDone: () => void;
  /** The list on the page is possibly old. */
  onOld: () => void;
  onClose: () => void;
}

function RestoreDialog({ item, onDone, onOld, onClose }: RestoreProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  return (
    <ReasonDialog
      title={t("bin.restoreOf", { ref: item.ref })}
      reasonLabel={t("bin.restoreReason")}
      confirmLabel={t("bin.restoreConfirm")}
      storageKey={`restore.${item.id}`}
      errors={RESTORE_ERRORS}
      onClose={onClose}
      onConfirm={async (reason) => {
        try {
          await request(`/api/v1/bin/${item.id}/restore`, { method: "POST", body: JSON.stringify({ reason }) });
        } catch (error) {
          if (hasCode(error, "not_in_bin")) onOld();
          throw error;
        }
        onDone();
      }}
    >
      <p>{t("bin.restoreNext")}</p>
    </ReasonDialog>
  );
}

function Lines({ title, help, lines }: { title: string; help: string; lines: string[] }) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <>
      <h3 id={id}>{title}</h3>
      <p>{help}</p>
      {lines.length === 0 ? (
        <p>{t("bin.noLines")}</p>
      ) : (
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- A keyboard user must scroll this list.
        <ul className="staff-lines" aria-labelledby={id} tabIndex={0}>
          {lines.map((line, index) => (
            <li key={index}>{line}</li>
          ))}
        </ul>
      )}
    </>
  );
}

const PURGE_ERRORS = {
  purge_changed: "bin.error.purgeChanged",
  wrong_code: "bin.error.wrongCode",
  not_in_bin: "bin.error.notInBin",
  forbidden: "updates.error.forbidden",
};

interface PurgeProps {
  item: BinItem;
  onDone: (result: Purged) => void;
  /** The list on the page is possibly old. */
  onOld: () => void;
  onClose: () => void;
}

/** The second step of a purge: the lines, and the typed reference. */
function PurgeDialog({ item, onDone, onOld, onClose }: PurgeProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const id = useId();
  const path = `/api/v1/bin/${item.id}`;
  const lines = useLoad<PurgeLines>(`${path}/purge-lines`);
  const [typed, setTyped] = useState("");
  const [refused, setRefused] = useState<string | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const action = useAction(PURGE_ERRORS);
  const possible = lines.data !== undefined && lines.data.token !== refused && typed.trim() === item.ref;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!possible) return;
    const token = lines.data!.token;
    void action.run(async () => {
      const body = JSON.stringify({ confirm_code: typed.trim(), lines_token: token });
      try {
        onDone(await request<Purged>(`${path}/purge`, { method: "POST", body }));
      } catch (error) {
        if (hasCode(error, "purge_changed")) {
          // The user reads the new lists, and types the reference again.
          setRefused(token);
          setTyped("");
          lines.reload();
          field.current?.focus();
        } else if (hasCode(error, "not_in_bin")) onOld();
        else if (!(error instanceof ApiError) || error.status >= 500) {
          // The server possibly did the purge before the error.
          onOld();
          action.setError("bin.error.purgeUnknown");
          return;
        }
        throw error;
      }
    });
  }

  return (
    <Dialog title={t("bin.purgeTitle", { ref: item.ref })} busy={action.busy} onClose={onClose}>
      <form className="staff-dialog-form" onSubmit={submit}>
        <p>
          <Badge kind="danger">{t("bin.noUndo")}</Badge>
        </p>
        <p>{t("bin.purgeNext")}</p>
        <p>{t("bin.purgeStays")}</p>
        <Part title={t("bin.pageLines")} load={lines}>
          {({ removed, unclear }) => (
            <>
              <Lines title={t("bin.removedLines")} help={t("bin.removedHelp")} lines={removed} />
              <Lines title={t("bin.unclearLines")} help={t("bin.unclearHelp")} lines={unclear} />
            </>
          )}
        </Part>
        <div className="staff-field">
          <label htmlFor={id}>{t("bin.typeRef", { ref: item.ref })}</label>
          <input
            ref={field}
            id={id}
            autoComplete="off"
            spellCheck={false}
            readOnly={action.busy}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
        <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
        <div className="staff-actions">
          <button type="submit" className="button-purge" disabled={!possible} aria-busy={action.busy}>
            {t("bin.purgeConfirm")}
          </button>
          <button
            type="button"
            className="button-secondary"
            aria-disabled={action.busy}
            onClick={() => {
              if (!action.busy) onClose();
            }}
          >
            {t("staff.cancel")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * The result of a purge. The server gives it only one time, so it stays until the user closes it
 * (Ruling K84). The browser does not store it, because it can have deleted text.
 */
function PurgeResult({ result, onClose }: { result: Purged; onClose: () => void }) {
  const { t } = useTranslation();
  const id = useId();
  const { status, copy } = useCopy(result.unclear.join("\n"));
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [result]);
  const list = (title: string, values: string[]) => (
    <>
      <h3>{title}</h3>
      {values.length === 0 ? <p>{t("bin.noLines")}</p> : null}
      <ul>
        {values.map((value, index) => (
          <li key={index}>{value}</li>
        ))}
      </ul>
    </>
  );
  return (
    <section className="staff-part staff-detail" aria-labelledby={id}>
      <h2 id={id} ref={heading} tabIndex={-1}>
        {t("bin.result", { ref: result.row.ref })}
      </h2>
      <LeaveWarning
        dirty
        keep={() => false}
        texts={{ title: t("bin.resultOpen"), stay: t("bin.resultStay"), leave: t("bin.resultLeave") }}
      />
      <p>{t("bin.resultOnce")}</p>
      <p>{t("bin.removedCount", { count: result.removed_lines })}</p>
      <p>{t("bin.purgeStays")}</p>
      {list(t("bin.lost"), result.lost)}
      {list(t("bin.remaining"), result.remaining)}
      {list(t("bin.unclearLines"), result.unclear)}
      <div className="staff-actions">
        {result.unclear.length > 0 ? (
          <button type="button" className="button-secondary" onClick={copy}>
            {t("bin.copyUnclear")}
          </button>
        ) : null}
        <button type="button" className="button-secondary" onClick={onClose}>
          {t("bin.resultClose")}
        </button>
        <span role="status">
          {status === "copied" ? t("bin.copied") : null}
          {status === "failed" ? t("bin.copyFailed") : null}
        </span>
      </div>
    </section>
  );
}

const STATES = {
  inBin: "pending",
  restored: "ok",
  purged: "danger",
} as const;

interface RowProps {
  item: BinItem;
  onRestore: () => void;
  onPurge: () => void;
}

/** One deleted reference. It stays visible with its reason and date (DESIGN.md Section 8). */
function Row({ item, onRestore, onPurge }: RowProps) {
  const { t } = useTranslation();
  const me = useStaffUser();
  const state = item.purged_at ? "purged" : item.restored_at ? "restored" : "inBin";
  const handle = <RefHandle code={item.ref} />;
  return (
    <li className="staff-struck">
      <p className="staff-history-title">
        {state === "restored" ? handle : <s>{handle}</s>}
        <Badge kind={STATES[state]}>{t(`bin.${state}`)}</Badge>
        <span>{t(`staff.types.${item.item_type}`)}</span>
        <span>{t(`staff.areas.${item.area}`)}</span>
      </p>
      <p>
        {t("bin.reason")} {item.reason}
      </p>
      <p>
        {t("bin.deletedAt")} <DateTime value={item.deleted_at} />
      </p>
      {item.restored_at ? (
        <p>
          {t("bin.restoredAt")} <DateTime value={item.restored_at} /> · {t("bin.reason")} {item.restore_reason}
        </p>
      ) : null}
      {item.purged_at ? (
        <p>
          {t("bin.purgedAt")} <DateTime value={item.purged_at} />
        </p>
      ) : null}
      {item.impact.rules.length > 0 ? (
        <EffectList label={t("bin.rules")} effects={item.impact.rules} linked />
      ) : null}
      {state === "inBin" ? (
        <div className="staff-actions">
          <button
            type="button"
            className="button-secondary"
            aria-label={t("bin.restoreOf", { ref: item.ref })}
            onClick={onRestore}
          >
            {t("bin.restore")}
          </button>
          {hasRole(me, ["superadmin"]) ? (
            <button
              type="button"
              className="button-danger"
              aria-label={t("bin.purgeOf", { ref: item.ref })}
              onClick={onPurge}
            >
              {t("bin.purge")}
            </button>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

type Open =
  | { action: "delete"; target: DeleteTarget }
  | { action: "restore" | "purge"; item: BinItem }
  | null;

/** Delete a wrong reference, restore it, or remove its content for all time. */
export function BinPage() {
  const { t } = useTranslation();
  const [, setSearch] = useSearchParams();
  const list = useAll<BinItem>("/api/v1/bin?");
  const [open, setOpen] = useState<Open>(null);
  const [done, setDone] = useState<string | null>(null);
  const [purged, setPurged] = useState<Purged | null>(null);
  // The dialog that waits until the user closes the result of a purge.
  const [next, setNext] = useState<Open>(null);
  const [round, setRound] = useState(0);
  const listTitle = useRef<HTMLDivElement>(null);

  // The control that opened the dialog goes away after the action.
  useEffect(() => {
    if (done !== null) listTitle.current?.focus();
  }, [done]);

  function show(wanted: Open) {
    if (purged) {
      setNext(wanted);
      return;
    }
    // An old message is not about the new action.
    setDone(null);
    setOpen(wanted);
  }
  function closeResult(then: Open) {
    setPurged(null);
    setNext(null);
    setOpen(then);
    // The button with the focus goes away.
    if (!then) listTitle.current?.focus();
  }
  const close = () => setOpen(null);
  function finish(message: string) {
    setOpen(null);
    setDone(message);
    list.reload();
  }

  return (
    <>
      <PageTitle title={t("staff.pages.bin")} />
      <section className="staff-part" aria-label={t("bin.find")}>
        <h2>{t("bin.find")}</h2>
        <Finder round={round} onSelect={(target) => show({ action: "delete", target })} />
      </section>
      <div ref={listTitle} tabIndex={-1}>
        <DoneText>{done}</DoneText>
      </div>
      {purged && next ? (
        <LeaveQuestion
          title={t("bin.resultOpen")}
          stay={t("bin.resultStay")}
          leave={t("bin.resultLeave")}
          onStay={() => setNext(null)}
          onLeave={() => closeResult(next)}
        />
      ) : null}
      {purged ? <PurgeResult result={purged} onClose={() => closeResult(null)} /> : null}
      <Part title={t("bin.list")} load={list}>
        {(items) =>
          items.length === 0 ? (
            <p>{t("bin.empty")}</p>
          ) : (
            <ul className="staff-history staff-detail" aria-label={t("bin.list")}>
              {items.map((item) => (
                <Row
                  key={item.id}
                  item={item}
                  onRestore={() => show({ action: "restore", item })}
                  onPurge={() => show({ action: "purge", item })}
                />
              ))}
            </ul>
          )
        }
      </Part>
      {open?.action === "delete" ? (
        <ImpactDialog
          target={open.target}
          onClose={close}
          onDeleted={() => {
            // The verse left the edition, so the finder starts again.
            setSearch({});
            setRound((old) => old + 1);
            finish(t("bin.moved", { ref: open.target.ref }));
          }}
        />
      ) : null}
      {open?.action === "restore" ? (
        <RestoreDialog
          item={open.item}
          onClose={close}
          onOld={list.reload}
          onDone={() => finish(t("bin.restoreDone", { ref: open.item.ref }))}
        />
      ) : null}
      {open?.action === "purge" ? (
        <PurgeDialog
          item={open.item}
          onClose={close}
          onOld={list.reload}
          onDone={(result) => {
            setOpen(null);
            setPurged(result);
            list.reload();
          }}
        />
      ) : null}
    </>
  );
}
