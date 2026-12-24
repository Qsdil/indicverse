import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { StudyRun, StudyRunDetail } from "../api/study";
import { SelectField, TextField } from "./Fields";
import { useAction, useKeepFocus, useLoad, type Load } from "./hooks";
import { Badge, DateTime, ErrorText, Part, sectionTitle } from "./PageParts";
import { hasRole, useStaffRequest, useStaffUser } from "./session";

const RUNS = "/api/v1/study-runs";
const POLL_MS = 10_000;
const RUN_ICONS = { running: "pending", paused: "closed", done: "ok" } as const;

export interface Study {
  runs: Load<StudyRun[]>;
  /** The run that the page shows. It is the newest one, or the one that the user selected. */
  run: StudyRun | undefined;
  detail: Load<StudyRunDetail>;
  select: (id: string) => void;
  reload: () => void;
}

/** Read the study of an edition. A null id reads nothing. */
export function useStudy(editionId: string | null): Study {
  const runs = useLoad<StudyRun[]>(editionId ? `${RUNS}?edition_id=${editionId}` : null);
  const [selected, select] = useState("");
  const run = runs.data?.find(({ id }) => id === selected) ?? runs.data?.[0];
  const detail = useLoad<StudyRunDetail>(run ? `${RUNS}/${run.id}` : null);
  const { reload: reloadRuns } = runs;
  const { reload: reloadDetail } = detail;

  function reload() {
    reloadRuns();
    reloadDetail();
  }

  // The worker studies one section after a different one, so the page asks again.
  useEffect(() => {
    if (run?.status !== "running") return;
    const timer = setInterval(() => {
      reloadRuns();
      reloadDetail();
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [run?.status, reloadRuns, reloadDetail]);

  return { runs, run, detail, select, reload };
}

function Progress({ run }: { run: StudyRun }) {
  const { t } = useTranslation();
  const { queued, waiting, done, failed } = run.counts;
  const [now, all] = [done + failed, queued + waiting + done + failed];
  return (
    <>
      <p className="staff-meta">
        <Badge kind={RUN_ICONS[run.status]}>{t(`staff.study.runStates.${run.status}`)}</Badge>
        <DateTime value={run.created_at} />
        <span>{t("staff.study.model", { model: run.model })}</span>
      </p>
      <div className="staff-progress">
        <progress aria-label={t("staff.study.progress")} max={all || 1} value={now} />
        <span>{t("staff.study.sections", { now, all })}</span>
        {failed > 0 ? <span>{t("staff.study.failed", { number: failed })}</span> : null}
        {waiting > 0 ? <span>{t("staff.study.waiting", { number: waiting })}</span> : null}
      </div>
    </>
  );
}

function StartForm({ editionId, onStarted }: { editionId: string; onStarted: () => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const [chapter, setChapter] = useState("");
  const action = useAction({
    no_approved_text: "staff.study.error.noText",
    run_active: "staff.study.error.active",
  });

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // The form goes away after the start.
    const title = sectionTitle(event.currentTarget);
    void action.run(async () => {
      const body = JSON.stringify({ edition_id: editionId, chapter: chapter === "" ? null : Number(chapter) });
      await request(RUNS, { method: "POST", body });
      title?.focus();
      onStarted();
    });
  }

  return (
    <form className="staff-reader-form" onSubmit={start}>
      <div className="staff-study-chapter">
        <TextField
          label={t("staff.reading.chapter")}
          type="number"
          min={0}
          value={chapter}
          onChange={(event) => setChapter(event.target.value)}
        />
      </div>
      <button type="submit" className="button-secondary" aria-busy={action.busy}>
        {t("staff.study.start")}
      </button>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </form>
  );
}

function RunSwitch({ run, onChanged }: { run: StudyRun; onChanged: () => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const action = useAction({ wrong_state: "staff.study.error.state", run_active: "staff.study.error.active" });
  useKeepFocus(action.busy);
  const next = run.status === "running" ? "pause" : "continue";
  return (
    <div className="staff-actions">
      {/* It stays the same button, so it keeps the focus. */}
      <button
        type="button"
        className="button-secondary"
        aria-busy={action.busy}
        onClick={() =>
          void action.run(async () => {
            try {
              await request(`${RUNS}/${run.id}/${next}`, { method: "POST" });
            } finally {
              onChanged();
            }
          })
        }
      >
        {t(`staff.study.${next}`)}
      </button>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
    </div>
  );
}

/** The study of the book: its progress, and the controls of a developer. */
export function StudyRuns({ study, editionId }: { study: Study; editionId: string }) {
  const { t, i18n } = useTranslation();
  const canStart = hasRole(useStaffUser(), ["developer", "superadmin"]);
  const { runs, run, select, reload } = study;
  const date = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  const nameOf = ({ created_at, chapter }: StudyRun) =>
    `${date.format(new Date(created_at))} · ${chapter === null ? t("staff.study.allChapters") : t("staff.study.chapter", { chapter })}`;
  return (
    <Part title={t("staff.study.title")} load={runs}>
      {(list) => (
        <>
          {run ? <Progress run={run} /> : <p>{t("staff.study.none")}</p>}
          {run && list.length > 1 ? (
            <SelectField
              label={t("staff.study.run")}
              value={run.id}
              onChange={(event) => select(event.target.value)}
              options={list.map((one) => ({ value: one.id, text: nameOf(one) }))}
            />
          ) : null}
          {canStart && run && run.status !== "done" ? <RunSwitch run={run} onChanged={reload} /> : null}
          {/* An edition has only one active run. */}
          {canStart && list.every(({ status }) => status === "done") ? (
            <StartForm
              editionId={editionId}
              onStarted={() => {
                // The newest run shows after the start.
                select("");
                reload();
              }}
            />
          ) : null}
        </>
      )}
    </Part>
  );
}
