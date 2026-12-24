import { useEffect, useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { DECISIONS, type RuleUpdate, type TestRun, type UpdateDecision } from "../api/bin";
import { RULE_LINES } from "../api/engine";
import type { ItemData, ItemDetail, KnowledgeItem, PassageRef } from "../api/knowledge";
import { RefHandle } from "../components/RefHandle";
import { passageIds, readData, readProcedure, writeData, type DataDraft } from "../components/ruleData";
import { DataView, RuleEditor } from "../components/RuleEditor";
import { ReasonDialog } from "./components/ImpactDialog";
import { SelectField, TextField } from "./Fields";
import { ModelNotice } from "./ForgeParts";
import { JudgeFirst, JudgeLink } from "./JudgeFirst";
import { useAction, useAll, useLoad, usePassages, useRefusal, useStored, useVerses, type Load } from "./hooks";
import { Badge, DateTime, DoneText, ErrorText, Part } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { PassagePicker } from "./PassagePicker";
import { STATE_ICONS } from "./review";
import { hasCode, hasRole, useStaffRequest, useStaffUser, type Me } from "./session";
import { SourceVerses } from "./SourceVerses";
import "./Bin.css";

const KNOWLEDGE = "/api/v1/knowledge";

const DECIDE_ERRORS = {
  already_decided: "updates.error.decided",
  stale_version: "updates.error.stale",
  no_draft: "updates.error.noDraft",
  judgement_required: "forge.judgeFirst",
  forbidden: "updates.error.forbidden",
  invalid_data: "knowledge.error.data",
  unknown_computable: "ruleEdit.error.function",
  invalid_condition: "ruleEdit.error.condition",
  fact_kind_conflict: "ruleEdit.error.factKind",
  unknown_passage: "ruleEdit.error.passage",
  passage_not_released: "ruleEdit.error.passage",
};

const same = (one: unknown, two: unknown) => JSON.stringify(one) === JSON.stringify(two);

/** The names of the parts of the data that the draft changes. */
function useChangedParts() {
  const { t } = useTranslation();
  return (old: ItemData, next: ItemData): string[] => {
    const parts: [keyof ItemData, string][] = [
      ...RULE_LINES.map((name): [keyof ItemData, string] => [name, `rule.lines.${name}`]),
      ["note", "ruleEdit.noteLine"],
      ["rule_type", "ruleEdit.type"],
      ["school", "ruleEdit.school"],
      ["condition_expr", "ruleEdit.condition"],
      ["exception_expr", "ruleEdit.exception"],
      ["computable_id", "ruleEdit.function"],
      ["needed_facts", "ruleEdit.facts"],
      ["evidence_groups", "ruleEdit.evidence"],
    ];
    // An old version of a rule does not have the empty parts of a procedure.
    const [before, after] = [readProcedure(old), readProcedure(next)];
    return [
      ...parts.filter(([name]) => !same(old[name], next[name])).map(([, key]) => t(key)),
      ...(["purpose", "materials", "steps"] as const)
        .filter((name) => !same(before[name], after[name]))
        .map((name) => t(name === "steps" ? "steps.title" : `steps.${name}`)),
    ];
  };
}

/** The same rule as approver_role of backend/app/modules/review/service.py. */
function canDecide(me: Me, area: string): boolean {
  return (
    hasRole(me, ["superadmin"]) ||
    me.roles.some((role) => (role.role === "reviewer" || role.role === "expert") && role.area === area)
  );
}

interface Entry {
  decision: UpdateDecision | "";
  reason: string;
  draft: DataDraft;
  /** The version that the draft comes from. 0: the user did not see a version yet. */
  base: number;
}

/** "gone": the update left the list. "stopped": a delete stopped the rule. "judge": no judgement yet. */
type Lock = "gone" | "stopped" | "judge";

interface FormProps {
  update: RuleUpdate;
  type: string;
  /** The verses of the two versions. */
  verses: PassageRef[];
  /** Why a decision is not possible now. The text of the user then only shows. */
  lock: Lock | null;
  onDecided: (decision: UpdateDecision) => void;
  /** The update on the page is possibly old. */
  onOld: () => void;
}

/** The five choices. Each choice tells what occurs next. */
function DecisionForm({ update, type, verses, lock, onDecided, onOld }: FormProps) {
  const { t } = useTranslation();
  const id = useId();
  const me = useStaffUser();
  const request = useStaffRequest();
  const { version, data: shownData } = update.new ?? update.old;
  const source = { version, data: shownData ?? {} };
  const [stored, setEntry, clear] = useStored<Entry>(`jg.reason.${me.id}.update.${update.id}`, () => ({
    decision: "",
    reason: "",
    draft: readData(type, source.data),
    base: shownData ? version : 0,
  }));
  const edited = !same(stored.draft, readData(type, stored.draft.base));
  // The server has a different draft now. A choice for the old draft must not decide on the new one.
  const moved = stored.base !== 0 && stored.base !== source.version;
  const mustSelect = moved && edited;
  const entry: Entry = !moved && stored.base !== 0
    ? stored
    : mustSelect
      ? { ...stored, decision: "" }
      : { ...stored, decision: "", draft: readData(type, source.data), base: source.version };
  const { decision, reason, draft } = entry;
  const [showErrors, setShowErrors] = useState(false);
  const own = usePassages(() => passageIds(writeData(draft).data));
  const passages = [
    ...own.passages,
    ...verses.filter(({ item_id }) => !own.passages.some((other) => other.item_id === item_id)),
  ];
  const action = useAction(DECIDE_ERRORS);
  const { box, stepErrors, sendDraft, refuse } = useRefusal<HTMLFormElement>(action.busy);
  const noDraft = update.new === null;
  const noChange = update.kind === "no_change";
  const editing = decision === "edit" || (decision === "keep_both" && noDraft);

  // An old error is not about the new entry.
  function change(next: Partial<Entry>) {
    action.setError(null);
    setEntry({ ...entry, ...next });
  }

  /** Why a choice is not possible, or the key of what occurs next. */
  function choice(value: UpdateDecision): { disabled: boolean; next: string } {
    if (value === "edit" && noChange) return { disabled: true, next: "noEdit" };
    if (value === "accept" && noChange) return { disabled: false, next: "acceptNoChange" };
    if (value === "accept" && noDraft) return { disabled: true, next: "needsDraft" };
    return { disabled: false, next: value };
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!decision) {
      action.setError("updates.needsChoice");
      return;
    }
    const { data, wrong } = writeData(draft);
    setShowErrors(editing && wrong);
    if (editing && wrong) {
      action.setError("knowledge.error.fields");
      refuse();
      return;
    }
    void action.run(async () => {
      const body = JSON.stringify({
        decision,
        // The version that the user read. The server refuses the decision if there is a newer one.
        draft_version: update.new?.version ?? null,
        reason: reason.trim() || null,
        ...(editing ? { data } : {}),
      });
      try {
        await sendDraft(draft, () => request(`/api/v1/rule-updates/${update.id}/decision`, { method: "POST", body }));
      } catch (error) {
        // The user selects again after the judgement.
        if (hasCode(error, "judgement_required")) setEntry({ ...entry, decision: "" });
        if (["already_decided", "stale_version", "no_draft", "judgement_required"].some((code) => hasCode(error, code))) {
          onOld();
        }
        throw error;
      }
      clear();
      onDecided(decision);
    });
  }

  const problem = <ErrorText>{action.error ? t(action.error) : null}</ErrorText>;

  if (lock) {
    return (
      <>
        {problem}
        {lock === "gone" ? <p>{t("updates.gone")}</p> : null}
        {edited || reason.trim() ? (
          <>
            <p>{t(lock === "judge" ? "updates.keptText" : "updates.copyText")}</p>
            <section aria-label={t("updates.yourText")}>
              {reason.trim() ? (
                <p className="rule-line-text">
                  {t("updates.reason")}: {reason}
                </p>
              ) : null}
              {edited ? <DataView type={type} data={writeData(draft).data} passages={passages} /> : null}
            </section>
          </>
        ) : null}
      </>
    );
  }
  return (
    <div className="staff-entry">
      {mustSelect ? (
        <section className="rule-notice" aria-label={t("updates.moved")}>
          <h3>{t("updates.moved")}</h3>
          <p role="alert">{t("updates.movedHelp", { version: source.version })}</p>
          <div className="staff-compare">
            <Version
              title={t("staff.version", { version: source.version })}
              type={type}
              data={source.data}
              passages={passages}
            />
            <Version title={t("updates.yourText")} type={type} data={writeData(draft).data} passages={passages} />
          </div>
          <div className="staff-actions">
            <button
              type="button"
              className="button-secondary"
              // The parts that the page does not edit come from the new version.
              onClick={() => change({ base: source.version, draft: { ...draft, base: source.data } })}
            >
              {t("updates.useMine")}
            </button>
            <button
              type="button"
              className="button-danger"
              onClick={() => change({ base: source.version, draft: readData(type, source.data) })}
            >
              {t("updates.useNew", { version: source.version })}
            </button>
          </div>
        </section>
      ) : moved ? (
        <p role="alert">{t("updates.movedRead", { version: source.version })}</p>
      ) : null}
      {/* A change during the request would not go to the server. */}
      <fieldset className="staff-choices" disabled={action.busy || mustSelect}>
        <legend>{t("updates.choices")}</legend>
        {DECISIONS.map((value) => {
          const { disabled, next } = choice(value);
          return (
            <div key={value} className="staff-choice">
              <input
                id={`${id}-${value}`}
                type="radio"
                name={id}
                disabled={disabled}
                checked={decision === value}
                aria-describedby={`${id}-${value}-next`}
                onChange={() => change({ decision: value })}
              />
              <label htmlFor={`${id}-${value}`}>{t(`updates.choice.${value}`)}</label>
              <p id={`${id}-${value}-next`}>{t(`updates.next.${next}`)}</p>
            </div>
          );
        })}
      </fieldset>
      {editing ? (
        <>
          <ModelNotice />
          {/* The picker is a form, so it is not in the form of the decision. */}
          <PassagePicker onAdd={own.add} />
        </>
      ) : null}
      <form ref={box} className="staff-entry" onSubmit={submit} noValidate>
        <fieldset className="staff-choices" disabled={action.busy}>
          {editing ? (
            <RuleEditor
              withGroups
              draft={draft}
              passages={passages}
              showErrors={showErrors}
              stepErrors={stepErrors}
              onChange={(next) => change({ draft: next })}
            />
          ) : null}
          <TextField
            label={t("updates.reason")}
            maxLength={2000}
            value={reason}
            onChange={(event) => change({ reason: event.target.value })}
          />
        </fieldset>
        {problem}
        <button type="submit" className="button-primary" aria-busy={action.busy}>
          {t("updates.record")}
        </button>
      </form>
    </div>
  );
}

type Dialogs = "suspend" | "rollback" | null;

/** Suspend and roll back. Only a superadmin can do them. */
function RuleControls({ detail, onDone }: { detail: ItemDetail; onDone: (message: string) => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  const [open, setOpen] = useState<Dialogs>(null);
  const [version, setVersion] = useState("");
  const { code, versions } = detail;
  const path = `${KNOWLEDGE}/${encodeURIComponent(code)}`;
  if (!hasRole(me, ["superadmin"]) || versions[0]?.library === "personal") return null;
  const active = versions.some(({ status }) => status === "released" || status === "stale");
  const stopped = !active && versions.some(({ status }) => status === "suspended");
  const old = versions.filter(
    ({ had_release, status }) => had_release && !["released", "stale", "purged"].includes(status),
  );
  const close = () => setOpen(null);

  return (
    <>
      {stopped ? <p>{t("updates.suspendStopped")}</p> : null}
      <div className="staff-actions">
        {active || stopped ? (
          <button type="button" className="button-danger" onClick={() => setOpen("suspend")}>
            {t("updates.suspend")}
          </button>
        ) : null}
        {old.length > 0 ? (
          <button type="button" className="button-secondary" onClick={() => setOpen("rollback")}>
            {t("updates.rollback")}
          </button>
        ) : null}
      </div>
      {open === "suspend" ? (
        <ReasonDialog
          title={t("updates.suspendTitle", { code })}
          reasonLabel={t("updates.suspendReason")}
          confirmLabel={t("updates.suspend")}
          storageKey={`suspend.${code}`}
          errors={{ not_active: "updates.error.notActive", forbidden: "updates.error.forbidden" }}
          onClose={close}
          onConfirm={async (reason) => {
            await request(`${path}/suspend`, { method: "POST", body: JSON.stringify({ reason }) });
            close();
            onDone(t("updates.suspended", { code }));
          }}
        >
          <p>{t("updates.suspendNext")}</p>
        </ReasonDialog>
      ) : null}
      {open === "rollback" ? (
        <ReasonDialog
          title={t("updates.rollbackTitle", { code })}
          reasonLabel={t("updates.rollbackReason")}
          confirmLabel={t("updates.rollbackConfirm")}
          storageKey={`rollback.${code}`}
          ready={version !== ""}
          errors={{
            not_found: "updates.error.notReleased",
            already_active: "updates.error.alreadyActive",
            forbidden: "updates.error.forbidden",
          }}
          onClose={close}
          onConfirm={async (reason) => {
            const body = JSON.stringify({ to_version: Number(version), reason });
            const next = await request<KnowledgeItem>(`${path}/rollback`, { method: "POST", body });
            close();
            onDone(t("updates.rolledBack", { code, version: next.version }));
          }}
        >
          <p>{t("updates.rollbackNext")}</p>
          <SelectField
            choose
            label={t("updates.rollbackVersion")}
            value={version}
            onChange={(event) => setVersion(event.target.value)}
            options={old.map((row) => ({
              value: String(row.version),
              text: `${t("staff.version", { version: row.version })}: ${t(`staff.states.${row.status}`)}`,
            }))}
          />
        </ReasonDialog>
      ) : null}
    </>
  );
}

function Version({ title, type, data, passages }: { title: string; type: string; data: ItemData; passages: PassageRef[] }) {
  const id = useId();
  return (
    <section aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      <ModelNotice />
      <DataView type={type} data={data} passages={passages} />
    </section>
  );
}

/** The newest test runs of a version. */
function TestResults({ version, tests }: { version: number; tests: TestRun[] }) {
  const { t } = useTranslation();
  if (tests.length === 0) return <p>{t("updates.noTestsOf", { version })}</p>;
  return (
    <>
      <h4>{t("updates.testsOf", { version })}</h4>
      <ul className="staff-history" aria-label={t("updates.testsOf", { version })}>
        {tests.map(({ run_id, set, set_version, status, at, cases, passed, failed }) => (
          <li key={run_id}>
            <p className="staff-history-title">
              <strong>{t("updates.testSet", { name: set, version: set_version })}</strong>
              <Badge kind={status === "passed" ? "ok" : status === "failed" ? "closed" : "plain"}>
                {t(`updates.testStatus.${status}`)}
              </Badge>
              <DateTime value={at} />
            </p>
            <p>{t(status === "measured" ? "updates.testMeasured" : "updates.testCases", { passed, total: cases })}</p>
            {failed.length > 0 ? <p>{t("updates.testFailed", { names: failed.join(", ") })}</p> : null}
          </li>
        ))}
      </ul>
    </>
  );
}

interface DetailProps {
  update: RuleUpdate;
  waits: boolean;
  onOld: () => void;
  onDecided: (decision: UpdateDecision) => void;
  onDone: (message: string) => void;
}

/** One update: the new information, the two versions, and the choices. */
function UpdateDetail({ update, waits, onOld, onDecided, onDone }: DetailProps) {
  const { t } = useTranslation();
  const me = useStaffUser();
  const changed = useChangedParts();
  const { removal } = update;
  const stopped = update.old.status === "suspended";
  const reviewId = update.new?.judgement_needed ? update.new.review_item_id : null;
  const verses = useVerses([
    ...new Set([
      ...passageIds(update.old.data),
      ...passageIds(update.new?.data ?? {}),
      ...(update.new?.source_passage_ids ?? []),
      ...(update.evidence.passage_item_id ? [update.evidence.passage_item_id] : []),
    ]),
  ]);
  const detail: Load<ItemDetail> = useLoad<ItemDetail>(`${KNOWLEDGE}/${encodeURIComponent(update.code)}`);
  const passages = verses.data ?? [];
  const parts = update.new?.data ? changed(update.old.data, update.new.data) : [];

  return (
    <div className="staff-detail">
      <Part title={update.code} load={detail}>
        {(item) => {
          const type = item.versions.at(-1)?.type ?? "rule";
          return (
            <>
              <p className="staff-meta">
                <strong>{update.old.label}</strong>
                <span>{t(`updates.trigger.${update.trigger}`)}</span>
                <span>{t(`updates.kind.${update.kind}`)}</span>
                <span>{t(`staff.areas.${update.area}`)}</span>
                <DateTime value={update.at} />
              </p>
              {update.decision === "ask_expert" ? (
                <p>
                  <Badge kind="pending">{t("updates.expertAsked")}</Badge> {update.reason}
                </p>
              ) : null}
              <h3>{t("updates.evidence")}</h3>
              {update.evidence.text ? (
                <>
                  <ModelNotice />
                  <p className="rule-line-text">{update.evidence.text}</p>
                </>
              ) : (
                <p>{t(reviewId ? "updates.hiddenEvidence" : "updates.noEvidence")}</p>
              )}
              {removal ? (
                <ul className="staff-history staff-struck" aria-label={t("updates.removed")}>
                  <li>
                    <p className="staff-history-title">
                      <s>
                        <RefHandle code={removal.ref} />
                      </s>
                      <Badge kind="closed">{t("rule.referenceRemoved")}</Badge>
                      <DateTime value={removal.at} />
                    </p>
                    <p>
                      {t("staff.review.reason")} {removal.reason}
                    </p>
                    {hasRole(me, ["developer", "superadmin"]) ? (
                      <Link className="staff-link" to="/staff/bin">
                        {t("notices.openBin")}
                      </Link>
                    ) : null}
                  </li>
                </ul>
              ) : null}
              <SourceVerses load={verses} />
              {update.new?.data ? (
                <p>{parts.length ? t("updates.changed", { parts: parts.join(", ") }) : t("updates.noChanged")}</p>
              ) : null}
              <div className="staff-compare">
                <Version
                  title={t(stopped ? "updates.stoppedVersion" : "updates.active", { version: update.old.version })}
                  type={type}
                  data={update.old.data}
                  passages={passages}
                />
                {update.new?.data ? (
                  <Version
                    title={t("updates.proposed", { version: update.new.version })}
                    type={type}
                    data={update.new.data}
                    passages={passages}
                  />
                ) : (
                  <p>
                    {update.new ? t("updates.hiddenDraft", { version: update.new.version }) : t("updates.noDraft")}
                  </p>
                )}
              </div>
              <h3>{t("updates.tests")}</h3>
              <TestResults version={update.old.version} tests={update.old.tests} />
              {update.new ? <TestResults version={update.new.version} tests={update.new.tests} /> : null}
              {stopped ? (
                <>
                  <p>{t("updates.stoppedHelp")}</p>
                  <p>
                    <Link className="staff-link" to={`/staff/knowledge?code=${encodeURIComponent(update.code)}`}>
                      {t("updates.openKnowledge")}
                    </Link>
                  </p>
                </>
              ) : null}
              {/* No judgement before the verses show (K83). The tab keeps the text of the form. */}
              {reviewId && waits && verses.data ? (
                <JudgeFirst key={reviewId} reviewId={reviewId} onLoad={onOld} />
              ) : null}
              {canDecide(me, update.area) ? (
                <DecisionForm
                  update={update}
                  type={type}
                  verses={passages}
                  lock={!waits ? "gone" : stopped ? "stopped" : reviewId ? "judge" : null}
                  onOld={onOld}
                  onDecided={onDecided}
                />
              ) : stopped ? null : (
                <p>{t("updates.noRight")}</p>
              )}
              <RuleControls
                detail={item}
                onDone={(message) => {
                  detail.reload();
                  onDone(message);
                }}
              />
            </>
          );
        }}
      </Part>
    </div>
  );
}

/** A rule by its code, also one that a delete stopped and that has no update in the list. */
function RuleByCode({ code, round, onDone }: { code: string; round: number; onDone: (message: string) => void }) {
  const { t } = useTranslation();
  // A new round reads the rule again after an action.
  const load = useLoad<ItemDetail>(`${KNOWLEDGE}/${encodeURIComponent(code)}`);
  const { reload } = load;
  useEffect(() => {
    if (round > 0) reload();
  }, [round, reload]);
  return (
    <div className="staff-detail">
      <Part title={code} load={load}>
        {(item) => {
          const shown =
            item.versions.find(({ status }) => status === "released" || status === "stale") ??
            item.versions.at(-1);
          if (!shown) return <p>{t("staff.itemNotFound")}</p>;
          return (
            <>
              <p className="staff-meta">
                {shown.judgement_needed ? t("knowledge.hiddenName") : <strong>{shown.label}</strong>}
                <span>{t("staff.version", { version: shown.version })}</span>
                <Badge kind={STATE_ICONS[shown.status] ?? "plain"}>{t(`staff.states.${shown.status}`)}</Badge>
              </p>
              <ShownData item={shown} />
              <RuleControls detail={item} onDone={onDone} />
            </>
          );
        }}
      </Part>
    </div>
  );
}

function ShownData({ item }: { item: KnowledgeItem }) {
  const { t } = useTranslation();
  const verses = useVerses(passageIds(item.data ?? {}));
  if (!item.data) {
    return (
      <p>
        {t("knowledge.hiddenData")} <JudgeLink reviewId={item.review_item_id} text="knowledge.judgeItem" />
      </p>
    );
  }
  return (
    <>
      <ModelNotice />
      <DataView type={item.type} data={item.data} passages={verses.data ?? []} />
    </>
  );
}

/** The new information about the active rules, with the choices of a person. */
export function RuleUpdatePage() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const [search, setSearch] = useSearchParams();
  const list = useAll<RuleUpdate>("/api/v1/rule-updates?");
  const id = search.get("id");
  const code = search.get("code");
  const listed = list.data?.find((update) => update.id === id);
  // An update that the server refused can leave the list. It stays on the page with the text of the user.
  const [refused, setRefused] = useState<RuleUpdate | null>(null);
  const selected = listed ?? (refused?.id === id ? refused : null);
  const [wanted, setWanted] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [round, setRound] = useState(0);

  function show(next: Record<string, string>) {
    // An old message is not about the new item.
    setDone(null);
    setSearch(next);
  }

  // The control of the last action can go away. Then the title of the page gets the focus.
  useEffect(() => {
    if (done !== null) document.querySelector("h1")?.focus();
  }, [done]);

  function finish(message: string) {
    setDone(message);
    setRound((old) => old + 1);
    list.reload();
  }

  return (
    <>
      <PageTitle title={t("staff.pages.updates")} />
      <DoneText>{done}</DoneText>
      {hasRole(me, ["superadmin"]) ? (
        <form
          className="staff-reader-form"
          aria-label={t("updates.openHelp")}
          onSubmit={(event) => {
            event.preventDefault();
            show({ code: wanted.trim().toUpperCase() });
          }}
        >
          <TextField label={t("updates.code")} required value={wanted} onChange={(event) => setWanted(event.target.value)} />
          <button type="submit" className="button-secondary">
            {t("updates.openRule")}
          </button>
        </form>
      ) : null}
      <div className="staff-review">
        <div className="staff-list">
          <Part title={t("updates.waiting")} load={list}>
            {(updates) =>
              updates.length === 0 ? (
                <p>{t("updates.empty")}</p>
              ) : (
                <ul className="staff-items">
                  {updates.map((update) => (
                    <li key={update.id}>
                      <button
                        type="button"
                        aria-current={update.id === id ? "true" : undefined}
                        onClick={() => show({ id: update.id })}
                      >
                        <RefHandle code={update.code} />
                        <span>{t(`updates.trigger.${update.trigger}`)}</span>
                        <Badge kind={update.old.status === "suspended" ? "closed" : "pending"}>
                          {t(update.old.status === "suspended" ? "updates.stopped" : update.decision === "ask_expert" ? "updates.expertAsked" : "updates.waits")}
                        </Badge>
                      </button>
                    </li>
                  ))}
                </ul>
              )
            }
          </Part>
        </div>
        <div>
          {selected ? (
            <UpdateDetail
              key={selected.id}
              update={selected}
              waits={listed !== undefined}
              onOld={() => {
                setRefused(selected);
                list.reload();
              }}
              onDone={finish}
              onDecided={(decision) => {
                const message = t("updates.done", { code: selected.code });
                // The update stays in the list only while it waits for an expert.
                if (decision !== "ask_expert") setSearch({});
                finish(message);
              }}
            />
          ) : code ? (
            <RuleByCode key={code} code={code} round={round} onDone={finish} />
          ) : (
            <p>{id && list.data ? t("updates.gone") : t("updates.select")}</p>
          )}
        </div>
      </div>
    </>
  );
}
