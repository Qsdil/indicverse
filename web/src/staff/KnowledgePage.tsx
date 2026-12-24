import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { NODE_STATES, NODE_TYPES, type ItemDetail, type KnowledgeItem } from "../api/knowledge";
import { RefHandle } from "../components/RefHandle";
import { passageIds, readData, writeData, type DataDraft } from "../components/ruleData";
import { DataView, RuleEditor, SafetyNotice } from "../components/RuleEditor";
import { ruleHandle } from "../components/ruleText";
import { SelectField, TextField } from "./Fields";
import { PROCEDURE, useAction, useKeepFocus, useKnowledge, useLoad, usePassages, useRefusal, useVerses } from "./hooks";
import { ModelNotice } from "./ForgeParts";
import { JudgeFirst, JudgeLink } from "./JudgeFirst";
import { LeaveWarning, useKept } from "./LeaveWarning";
import { Badge, DateTime, DoneText, ErrorText, Part, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { PassagePicker } from "./PassagePicker";
import { STATE_ICONS } from "./review";
import { endOf } from "./ReviewHistory";
import { RuleQuestions } from "./RuleQuestions";
import { hasCode, hasRole, useStaffRequest, useStaffUser } from "./session";
import { SourceVerses } from "./SourceVerses";
import { AREAS } from "./values";

const LIST = "/api/v1/knowledge";
const MAX_LABEL = 500;
/** The value of the parameter "code" for a new item. A code never has this form. */
const NEW = "new";

const ERRORS = {
  invalid_data: "knowledge.error.data",
  stale_version: "knowledge.error.stale",
  forge_rule: "knowledge.personal",
  unknown_computable: "ruleEdit.error.function",
  invalid_condition: "ruleEdit.error.condition",
  fact_kind_conflict: "ruleEdit.error.factKind",
  unknown_passage: "ruleEdit.error.passage",
  passage_not_released: "ruleEdit.error.passage",
};

const same = (one: unknown, two: unknown) => JSON.stringify(one) === JSON.stringify(two);

interface EditorProps {
  latest: KnowledgeItem;
  onSaved: () => void;
}

/** Change the data of an item. Each save makes a new version that waits for a review. */
function ItemEditor({ latest, onSaved }: EditorProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  const path = `${LIST}/${encodeURIComponent(latest.code)}`;
  const { kept, keep } = useKept<{ draft: DataDraft; reason: string; base: number }>(
    `jg.knowledge.${me.id}.${latest.code}`,
  );
  const [saved, setSaved] = useState(latest);
  const [draft, setDraft] = useState(() => kept?.draft ?? readData(latest.type, latest.data ?? {}));
  const [reason, setReason] = useState(kept?.reason ?? "");
  // The version that the user read. The server refuses the save if there is a newer one.
  const [base, setBase] = useState(kept?.base ?? latest.version);
  const [newer, setNewer] = useState<KnowledgeItem | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [done, setDone] = useState<number | null>(null);
  const { verses, passages, add, addIds } = usePassages(() => passageIds(writeData(draft).data));
  const action = useAction(ERRORS);
  const { box, stepErrors, sendDraft, refuse } = useRefusal<HTMLFormElement>(action.busy);
  const dirty = !same(draft, readData(saved.type, saved.data ?? {})) || reason.trim() !== "";
  // The answer of a save has no flags. They come when the page reads the item again.
  const flags = latest.version === saved.version ? latest.safety_flags : undefined;
  useKeepFocus(action.busy);

  function save(event: FormEvent) {
    event.preventDefault();
    setDone(null);
    const { data, wrong } = writeData(draft);
    setShowErrors(wrong);
    if (wrong) {
      action.setError("knowledge.error.fields");
      refuse();
      return;
    }
    void action.run(async () => {
      try {
        const body = JSON.stringify({ base_version: base, data, reason: reason.trim() || null });
        const next = await sendDraft(draft, () => request<KnowledgeItem>(path, { method: "PUT", body }));
        setSaved(next);
        setDraft(readData(next.type, next.data ?? {}));
        setBase(next.version);
        setReason("");
        setNewer(null);
        setDone(next.version);
        onSaved();
      } catch (error) {
        if (!hasCode(error, "stale_version")) throw error;
        const other = (await request<ItemDetail>(path)).versions.at(-1);
        if (!other) throw error;
        // The text of the user stays. The parts that the page does not edit come from the new version.
        setNewer(other);
        const { data: read } = other;
        // The user did not read this version, so the next save must not replace it.
        if (!read) return;
        addIds(passageIds(read));
        setBase(other.version);
        setDraft((old) => ({ ...old, base: read }));
      }
    });
  }

  return (
    <>
      <LeaveWarning param="code" dirty={dirty} keep={() => keep({ draft, reason, base })} />
      <SourceVerses load={verses} />
      {kept ? <p>{t("knowledge.restored")}</p> : null}
      {newer ? (
        <section className="rule-notice" aria-label={t("staff.pageText.conflictTitle", { version: newer.version })}>
          <h3>{t("staff.pageText.conflictTitle", { version: newer.version })}</h3>
          <p role="alert">
            {t(newer.data ? "staff.pageText.conflict" : "knowledge.hiddenNewer", { version: newer.version })}
          </p>
          {newer.data ? (
            <>
              <ModelNotice />
              <DataView type={newer.type} data={newer.data} passages={passages} />
            </>
          ) : (
            <JudgeLink newTab reviewId={newer.review_item_id} text="knowledge.judgeNewer" />
          )}
        </section>
      ) : null}
      {saved.type === "rule" || flags?.length ? <SafetyNotice flags={flags} /> : null}
      <PassagePicker onAdd={add} />
      <form ref={box} className="staff-entry" onSubmit={save} noValidate>
        <ModelNotice />
        <fieldset className="forge-editor" disabled={action.busy}>
          <RuleEditor
            withGroups
            draft={draft}
            passages={passages}
            showErrors={showErrors}
            stepErrors={stepErrors}
            onChange={setDraft}
          />
          <TextField
            label={t("staff.pageText.reason")}
            maxLength={2000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
          <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
          <button type="submit" className="button-primary" aria-busy={action.busy}>
            {t("knowledge.save")}
          </button>
        </fieldset>
      </form>
      <DoneText>
        {action.busy
          ? t("forge.saving")
          : done === null
            ? null
            : t("staff.pageText.saved", { version: done })}
      </DoneText>
    </>
  );
}

function ItemView({ item }: { item: KnowledgeItem }) {
  const data = item.data ?? {};
  const verses = useVerses(passageIds(data));
  return (
    <>
      <SourceVerses load={verses} />
      {item.safety_flags?.length ? <SafetyNotice flags={item.safety_flags} /> : null}
      <ModelNotice />
      <DataView type={item.type} data={data} passages={verses.data ?? []} />
    </>
  );
}

/** The verses and the judgement, before the text of the item shows (R5). */
function HiddenItem({ item, reviewId, onLoad }: { item: KnowledgeItem; reviewId: string; onLoad: () => void }) {
  const verses = useVerses(item.source_passage_ids);
  return (
    <>
      <SourceVerses load={verses} />
      {/* No judgement before the verses show (K83). An item with no source gets an empty list. */}
      {verses.data ? <JudgeFirst key={reviewId} reviewId={reviewId} onLoad={onLoad} /> : null}
    </>
  );
}

interface DetailProps {
  code: string;
  /** The items of the list, for the names of the links. */
  items: KnowledgeItem[];
  onSaved: () => void;
}

function Detail({ code, items, onSaved }: DetailProps) {
  const { t } = useTranslation();
  const me = useStaffUser();
  const load = useLoad<ItemDetail>(`${LIST}/${encodeURIComponent(code)}`);
  const nameOf = (id: string) => items.find(({ item_id }) => item_id === id)?.code ?? id;
  return (
    <div className="staff-detail">
      <Part title={code} load={load}>
        {({ item_id, versions, links }) => {
          const latest = versions.at(-1);
          if (!latest) return <p>{t("staff.itemNotFound")}</p>;
          const personal = latest.library === "personal";
          const canEdit = !personal && hasRole(me, ["developer", "superadmin"]);
          const reload = () => {
            load.reload();
            onSaved();
          };
          return (
            <>
              <p>{latest.judgement_needed ? t("knowledge.hiddenName") : <strong>{latest.label}</strong>}</p>
              {latest.judgement_needed ? null : <ModelNotice />}
              <p className="staff-meta">
                <RefHandle code={ruleHandle(latest)} />
                <span>{t(`knowledge.types.${latest.type}`)}</span>
                <span>{t(`staff.areas.${latest.area}`)}</span>
                <Badge kind={STATE_ICONS[latest.status] ?? "plain"}>{t(`staff.states.${latest.status}`)}</Badge>
              </p>
              {personal ? (
                <p>
                  {t("knowledge.personal")}{" "}
                  <Link className="staff-link" to="/my-rules">
                    {t("menu.myRules")}
                  </Link>
                </p>
              ) : null}
              {latest.judgement_needed && latest.review_item_id ? (
                <HiddenItem item={latest} reviewId={latest.review_item_id} onLoad={reload} />
              ) : canEdit ? (
                <ItemEditor latest={latest} onSaved={reload} />
              ) : (
                <ItemView item={latest} />
              )}
              {/* Only a rule in the shared library with a release has questions. */}
              {!personal && latest.type === "rule" && versions.some(({ status }) => status === "released" || status === "stale") ? (
                <RuleQuestions code={code} area={latest.area} />
              ) : null}
              <h3>{t("knowledge.links")}</h3>
              {links.length === 0 ? <p>{t("knowledge.noLinks")}</p> : null}
              <ul className="staff-history">
                {links.map((link) => (
                  <li key={link.item_id}>
                    {link.from_item_id === null || link.to_item_id === null ? (
                      <>
                        {t("knowledge.hiddenLink")} <JudgeLink reviewId={link.review_item_id} text="knowledge.judgeLink" />
                      </>
                    ) : link.from_item_id === item_id ? (
                      t("knowledge.linkTo", { type: t(`knowledge.linkTypes.${link.type}`), code: nameOf(link.to_item_id) })
                    ) : (
                      t("knowledge.linkFrom", { type: t(`knowledge.linkTypes.${link.type}`), code: nameOf(link.from_item_id) })
                    )}{" "}
                    <Badge kind={STATE_ICONS[link.status] ?? "plain"}>{t(`staff.states.${link.status}`)}</Badge>
                  </li>
                ))}
              </ul>
              <h3>{t("staff.pageText.versions")}</h3>
              <ul className="staff-history" aria-label={t("staff.pageText.versions")}>
                {[...versions].reverse().map((version) => {
                  const name = t("staff.version", { version: version.version });
                  const end = endOf(version, versions);
                  return (
                    <li key={version.version}>
                      <p className="staff-history-title">
                        {end || version.status === "replaced" ? <s>{name}</s> : <strong>{name}</strong>}
                        <Badge kind={STATE_ICONS[version.status] ?? "plain"}>
                          {t(`staff.states.${version.status}`)}
                        </Badge>
                        <DateTime value={version.created_at} />
                        {end && end.kind !== "rejected" ? (
                          <span>{t("staff.pageText.replacedBy", { version: end.by.version })}</span>
                        ) : null}
                      </p>
                      <p>
                        {version.judgement_needed ? (
                          t("knowledge.hiddenReason")
                        ) : (
                          <>
                            {t("staff.review.reason")} <Stated value={version.reason} />
                          </>
                        )}
                      </p>
                    </li>
                  );
                })}
              </ul>
            </>
          );
        }}
      </Part>
    </div>
  );
}

interface NewEntry {
  entry: { type: string; label: string; area: string };
  draft: DataDraft;
  /** The parts of the types that the user selected before. A change back shows them again. */
  before: DataDraft;
}

/** Tell if a part of the entry has no field for the present type. */
function hasHiddenText(all: DataDraft, shown: DataDraft): boolean {
  const lines = Object.entries(all.lines).some(([name, line]) => !(name in shown.lines) && line.text.trim());
  const groups = shown.groups === null && all.groups?.some((group) => group.length > 0);
  const rule = shown.rule === null && all.rule !== null && !same(all.rule, readData("rule", {}).rule);
  return lines || Boolean(groups) || rule;
}

/** A new item. It is a draft of the shared library, and it waits for a review. */
function NewItem({ onMade }: { onMade: (code: string) => void }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const me = useStaffUser();
  const { kept, keep } = useKept<NewEntry>(`jg.knowledge.${me.id}.${NEW}`);
  const [entry, setEntry] = useState(kept?.entry ?? { type: "", label: "", area: "" });
  const [draft, setDraft] = useState(() => kept?.draft ?? readData("", {}));
  const [before, setBefore] = useState(() => kept?.before ?? draft);
  const [showErrors, setShowErrors] = useState(false);
  const [made, setMade] = useState<string | null>(null);
  const { passages, add } = usePassages(() => passageIds(writeData(draft).data));
  const action = useAction(ERRORS);
  const { box, stepErrors, sendDraft, refuse } = useRefusal<HTMLFormElement>(action.busy);
  const hidden = hasHiddenText(before, draft);
  const dirty = made === null && (entry.type !== "" || entry.area !== "" || entry.label !== "" || hidden);
  useKeepFocus(action.busy);

  // The page is not dirty now, so the change of the URL does not ask a question.
  useEffect(() => {
    if (made !== null) onMade(made);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- Only the new code starts this effect.
  }, [made]);

  function changeType(type: string) {
    const next = readData(type, {});
    const all: DataDraft = {
      base: {},
      lines: { ...before.lines, ...draft.lines },
      groups: draft.groups ?? before.groups,
      rule: draft.rule ?? before.rule,
    };
    const lines = Object.entries(next.lines).map(([name, line]) => [name, all.lines[name as keyof typeof all.lines] ?? line]);
    setBefore(all);
    setEntry({ ...entry, type });
    setDraft({
      base: {},
      lines: Object.fromEntries(lines) as DataDraft["lines"],
      groups: next.groups && (all.groups ?? next.groups),
      rule: next.rule && (all.rule ?? next.rule),
    });
  }

  function save(event: FormEvent) {
    event.preventDefault();
    const { data, wrong } = writeData(draft);
    const missing = wrong || !entry.type || !entry.area || !entry.label.trim();
    setShowErrors(missing);
    if (missing) {
      action.setError("knowledge.error.fields");
      refuse();
      return;
    }
    void action.run(async () => {
      const body = JSON.stringify({ ...entry, label: entry.label.trim(), data });
      setMade((await sendDraft(draft, () => request<KnowledgeItem>(LIST, { method: "POST", body }))).code);
    });
  }

  return (
    <div className="staff-detail">
      <LeaveWarning param="code" dirty={dirty} keep={() => keep({ entry, draft, before })} />
      <section className="staff-part" aria-label={t("knowledge.add")}>
        <h2>{t("knowledge.add")}</h2>
        {kept ? <p>{t("knowledge.restored")}</p> : null}
        <p>{t("knowledge.fixed")}</p>
        <div role="status">{hidden ? <p>{t("knowledge.hiddenText")}</p> : null}</div>
        {entry.type === "rule" ? <SafetyNotice /> : null}
        {entry.type ? <PassagePicker onAdd={add} /> : null}
        <form ref={box} className="staff-entry" onSubmit={save} noValidate>
          <fieldset className="forge-editor" disabled={action.busy}>
            <div className="staff-fields">
              <SelectField
                choose
                label={t("knowledge.typeOf")}
                value={entry.type}
                aria-invalid={showErrors && !entry.type}
                onChange={(event) => changeType(event.target.value)}
                options={NODE_TYPES.map((value) => ({ value, text: t(`knowledge.types.${value}`) }))}
              />
              <SelectField
                choose
                label={t("knowledge.areaOf")}
                value={entry.area}
                aria-invalid={showErrors && !entry.area}
                onChange={(event) => setEntry({ ...entry, area: event.target.value })}
                options={AREAS.map((value) => ({ value, text: t(`staff.areas.${value}`) }))}
              />
              <TextField
                required
                label={t("knowledge.name")}
                maxLength={MAX_LABEL}
                value={entry.label}
                aria-invalid={showErrors && !entry.label.trim()}
                onChange={(event) => setEntry({ ...entry, label: event.target.value })}
              />
            </div>
            {entry.type ? (
              <RuleEditor
                withGroups
                draft={draft}
                passages={passages}
                showErrors={showErrors}
                stepErrors={stepErrors}
                onChange={setDraft}
              />
            ) : null}
            <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
            <button type="submit" className="button-primary" aria-busy={action.busy}>
              {t("knowledge.saveNew")}
            </button>
          </fieldset>
          <DoneText>{action.busy ? t("forge.saving") : null}</DoneText>
        </form>
      </section>
    </div>
  );
}

/** The knowledge items with their filters, and the editor of one item. */
export function KnowledgePage() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const [search, setSearch] = useSearchParams();
  const type = [...NODE_TYPES, PROCEDURE].find((value) => value === search.get("type")) ?? "";
  const area = AREAS.find((value) => value === search.get("area")) ?? "";
  const status = NODE_STATES.find((value) => value === search.get("status")) ?? "";
  const code = search.get("code");
  // The API has a filter only for the type and for the type of a rule.
  const list = useKnowledge(type);

  function show(name: string, value: string) {
    setSearch((old) => {
      if (value) old.set(name, value);
      else old.delete(name);
      return old;
    });
  }
  const filter = (name: string, label: string, value: string, options: { value: string; text: string }[]) => (
    <SelectField
      label={label}
      value={value}
      onChange={(event) => show(name, event.target.value)}
      options={[{ value: "", text: t("staff.audit.all") }, ...options]}
    />
  );

  return (
    <>
      <PageTitle title={t("staff.pages.knowledge")} />
      <div className="staff-filters">
        {filter("type", t("staff.review.type"), type, [
          ...NODE_TYPES.map((value) => ({ value, text: t(`knowledge.types.${value}`) })),
          { value: PROCEDURE, text: t("ruleEdit.types.PROCEDURE") },
        ])}
        {filter("area", t("staff.area"), area, AREAS.map((value) => ({ value, text: t(`staff.areas.${value}`) })))}
        {filter("status", t("knowledge.status"), status, NODE_STATES.map((value) => ({ value, text: t(`staff.states.${value}`) })))}
        {hasRole(me, ["developer", "superadmin"]) ? (
          <button type="button" className="button-primary" onClick={() => show("code", NEW)}>
            {t("knowledge.add")}
          </button>
        ) : null}
      </div>
      <div className="staff-review">
        <div className="staff-list">
          <Part title={t("staff.review.items")} load={list}>
            {(items) => {
              const shown = items.filter(
                (item) => (!area || item.area === area) && (!status || item.status === status),
              );
              return shown.length === 0 ? (
                <p>{t(items.length === 0 && !type ? "knowledge.empty" : "knowledge.noMatch")}</p>
              ) : (
                <>
                  <ModelNotice />
                  <ul className="staff-items">
                    {shown.map((item) => (
                      <li key={item.item_id}>
                        <button
                          type="button"
                          aria-current={item.code === code ? "true" : undefined}
                          onClick={() => show("code", item.code)}
                        >
                          <RefHandle code={item.code} />
                          <span>{item.judgement_needed ? t("knowledge.hiddenName") : item.label}</span>
                          <Badge kind={STATE_ICONS[item.status] ?? "plain"}>{t(`staff.states.${item.status}`)}</Badge>
                        </button>
                      </li>
                    ))}
                  </ul>
                </>
              );
            }}
          </Part>
        </div>
        <div>
          {code === NEW && hasRole(me, ["developer", "superadmin"]) ? (
            <NewItem
              onMade={(made) => {
                show("code", made);
                list.reload();
              }}
            />
          ) : code && code !== NEW ? (
            <Detail key={code} code={code} items={list.data ?? []} onSaved={list.reload} />
          ) : (
            <p>{t("knowledge.select")}</p>
          )}
        </div>
      </div>
    </>
  );
}
