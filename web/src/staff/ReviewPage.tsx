import { useEffect, useEffectEvent, useRef, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { RefHandle } from "../components/RefHandle";
import { DataView } from "../components/RuleEditor";
import type { ItemDetail } from "../api/knowledge";
import type { RuleQuestions } from "../api/questions";
import { readSaved, save } from "../storage";
import { CheckField, NoteField, SelectField } from "./Fields";
import { AreaField, ModelNotice, Section } from "./ForgeParts";
import { useAction, useLoad } from "./hooks";
import { LeaveWarning, useKept } from "./LeaveWarning";
import { Badge, DateTime, DoneText, ErrorText, Part, Stated } from "./PageParts";
import { PageTitle } from "./PageTitle";
import {
  canJudge,
  isApprover,
  ITEM_TYPES,
  needsJudgement,
  PART_TEXTS,
  permission,
  STATE_ICONS,
  textKey,
  type Decision,
  type ItemType,
  type ReviewCounts,
  type ReviewItem,
} from "./review";
import { ReviewHistory } from "./ReviewHistory";
import { QuestionList, QuestionsEditor } from "./RuleQuestions";
import { hasCode, useStaffRequest, useStaffUser } from "./session";
import { VerseList } from "./SourceVerses";
import { useTextInView } from "./useTextInView";
import { languageName } from "./values";
import { isStudyReason, Writers } from "./Writers";

const FILTERS = ["open", "approved", "rejected", "replaced", "all"];
// The same number as LIST_LIMIT in backend/app/modules/review/service.py.
const PAGE_SIZE = 50;
const SHORTCUTS: Partial<Record<Decision, string>> = { approve: "a", reject: "r" };
/** A decision, or the judgement of the verses before it. */
type Step = Decision | "judgement";
const SHORTCUTS_KEY = "jg.shortcuts";
/** The server refuses a step with these codes when the page has an old state of the item. */
const OLD_ITEM = ["not_open", "already_decided", "already_judged", "judgement_required", "judgement_not_needed"];
const FIELDS = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

interface SourceTextProps {
  item: ReviewItem;
  ref: RefObject<HTMLDivElement | null>;
  hidden: boolean;
}

function VerseOf({ passage }: { passage: Extract<ReviewItem, { item_type: "translation" }>["text"]["passage"] }) {
  const { t } = useTranslation();
  if (!passage) return <p>{t("staff.review.noVerse")}</p>;
  return (
    <>
      <p className="staff-verse" lang="sa">
        {passage.text_dev}
      </p>
      <p className="staff-verse" lang="sa-Latn">
        {passage.iast}
      </p>
      <p className="staff-meta">
        <span>
          {t("staff.review.verseOf", { edition: passage.edition_code, version: passage.version })}
        </span>
        <Badge kind={STATE_ICONS[passage.status] ?? "plain"}>
          {t(`staff.states.${passage.status}`)}
        </Badge>
      </p>
    </>
  );
}

type KnowledgeEntry = Extract<ReviewItem, { item_type: "node" | "link" }>;

/** A knowledge item or a link. The verses come first. */
function KnowledgeText({ item, ref, hidden }: SourceTextProps & { item: KnowledgeEntry }) {
  const { t } = useTranslation();
  return (
    <div className="staff-source" ref={ref}>
      <Section title={t("staff.review.sources")}>
        <VerseList verses={item.sources.map(({ text_dev, ...verse }) => ({ ...verse, text: text_dev }))} />
      </Section>
      {hidden ? null : item.item_type === "node" ? (
        <>
          <h3>{item.text.label}</h3>
          <p>{t(`knowledge.types.${item.text.type}`)}</p>
          <ModelNotice />
          <DataView type={item.text.type} data={item.text.data ?? {}} passages={item.sources} />
        </>
      ) : (
        <>
          <p>{t(`knowledge.linkTypes.${item.text.type}`)}</p>
          <p>{t("knowledge.weight", { weight: item.text.weight })}</p>
          <p className="staff-muted">
            {t("knowledge.origin")} <Stated value={item.text.origin_source} /> ·{" "}
            <Stated value={item.text.origin_version} />
          </p>
          {item.text.origin_source === "Study run" ? <p>{t("staff.study.secondPerson")}</p> : null}
        </>
      )}
    </div>
  );
}

function SourceText({ item, ref, hidden }: SourceTextProps) {
  const { t, i18n } = useTranslation();
  if (item.item_type === "passage") {
    return (
      <div className="staff-source" ref={ref}>
        <div className="staff-verse" lang="sa">
          {item.text.padas.map((pada, index) => (
            <p key={index}>{pada}</p>
          ))}
        </div>
        <p className="staff-verse" lang="sa-Latn">
          {item.text.iast}
        </p>
      </div>
    );
  }
  if (item.item_type === "node" || item.item_type === "link") {
    return <KnowledgeText item={item} ref={ref} hidden={hidden} />;
  }
  if (item.item_type === "questions") {
    const { ref: code, rule_version, questions } = item.text;
    return (
      <div className="staff-source" ref={ref}>
        <p>{t("staff.questions.help")}</p>
        <Link className="staff-link" to={`/staff/knowledge?code=${encodeURIComponent(code)}`}>
          {t("staff.questions.readRule", { code, version: rule_version })}
        </Link>
        <QuestionList questions={questions} />
      </div>
    );
  }
  if (item.item_type === "page_text") {
    return (
      <div className="staff-source" ref={ref}>
        <p className="staff-verse staff-page-text" lang="sa">
          {item.text.text}
        </p>
        <Link className="staff-link" to={`/staff/pages/${item.text.page_id}/text`}>
          {t("staff.review.openEditor")}
        </Link>
      </div>
    );
  }
  return (
    <div className="staff-source" ref={ref}>
      <VerseOf passage={item.text.passage} />
      <p className="staff-translation" lang={item.text.language}>
        {item.text.text}
      </p>
      {item.item_type === "translation" ? (
        <p className="staff-muted">
          {t("staff.review.translator")} <Stated value={item.text.translator} />
        </p>
      ) : (
        <p className="staff-muted">
          {t("staff.review.commentator")} <Stated value={item.text.commentator} /> ·{" "}
          {t("staff.review.school")} <Stated value={item.text.school} /> ·{" "}
          {t("staff.review.language")} {languageName(item.text.language, i18n.language)}
        </p>
      )}
    </div>
  );
}

/** The name of an item: its reference, the page of the file for a page text, or the text of a link. */
function useItemName() {
  const { t } = useTranslation();
  const me = useStaffUser();
  return (item: ReviewItem) => {
    if (item.item_type === "page_text") {
      return t("staff.review.pageOf", { name: item.text.file_name, number: item.text.page_number });
    }
    if (item.item_type === "link") {
      // The text of a link is its content. It must not show before the judgement.
      return needsJudgement(me, item)
        ? `${t("staff.types.link")} ${item.item_id.slice(0, 8)}`
        : (item.text.text ?? t("notStated"));
    }
    return item.text.ref ?? t("notStated");
  };
}

function ItemName({ item }: { item: ReviewItem }) {
  const name = useItemName()(item);
  return item.item_type === "page_text" ? <strong translate="no">{name}</strong> : <RefHandle code={name} />;
}

function Decisions({ item }: { item: ReviewItem }) {
  const { t } = useTranslation();
  const me = useStaffUser();
  if (item.approvals.length === 0) return null;
  return (
    <ul className="staff-decisions" aria-label={t("staff.review.decisions")}>
      {item.approvals.map(({ approver_id, role, decision, note, at }) => (
        <li key={`${approver_id} ${at}`}>
          <strong>{t(`staff.review.made.${decision}`)}</strong> ·{" "}
          {approver_id === me.id ? t("staff.you") : t(`staff.roles.${role}`)} ·{" "}
          <DateTime value={at} />
          {note ? <p>{note}</p> : null}
        </li>
      ))}
    </ul>
  );
}

/** What each person said about the verses before the text showed. */
function Judgements({ item }: { item: ReviewItem }) {
  const { t } = useTranslation();
  const me = useStaffUser();
  if (item.judgements.length === 0) return null;
  return (
    <>
      <h3>{t("staff.review.judgements")}</h3>
      <ul className="staff-decisions" aria-label={t("staff.review.judgements")}>
        {item.judgements.map(({ approver_id, role, text, at }) => (
          <li key={`${approver_id} ${at}`}>
            {approver_id === me.id ? t("staff.you") : t(`staff.roles.${role}`)} · <DateTime value={at} />
            <p>{text}</p>
          </li>
        ))}
      </ul>
    </>
  );
}

/** Who wrote each version of a knowledge item that a person changed, or that a book study made. */
function NodeWriters({ code }: { code: string }) {
  return <Writers withRule load={useLoad<ItemDetail>(`/api/v1/knowledge/${encodeURIComponent(code)}`)} />;
}

interface DetailProps {
  item: ReviewItem;
  text: RefObject<HTMLDivElement | null>;
  note: string;
  onNote: (note: string) => void;
  shortcuts: boolean;
  busy: boolean;
  error: string | null;
  onDecide: (step: Step) => void;
  onQuestions: (saved: RuleQuestions) => void;
}

function Detail({ item, text, note, onNote, shortcuts, busy, error, onDecide, onQuestions }: DetailProps) {
  const { t } = useTranslation();
  const heading = useRef<HTMLHeadingElement>(null);
  const noteField = useRef<HTMLTextAreaElement>(null);
  const [needsNote, setNeedsNote] = useState(false);
  const me = useStaffUser();
  const { allowed, why } = permission(item);
  const hidden = needsJudgement(me, item);
  const ref = useItemName()(item);
  const approvers = item.approvals.filter(({ decision }) => decision === "approve");
  const count = new Set(approvers.map(({ approver_id }) => approver_id)).size;

  // A decision can remove the button that has the focus. Then the title gets the focus.
  const shown = useRef(allowed.length);
  useEffect(() => {
    if (allowed.length < shown.current && document.activeElement === document.body) {
      heading.current?.focus();
    }
    shown.current = allowed.length;
  }, [allowed.length]);

  // The judgement form goes away when the text shows.
  const wasHidden = useRef(hidden);
  useEffect(() => {
    if (wasHidden.current && !hidden) heading.current?.focus();
    wasHidden.current = hidden;
  }, [hidden]);

  function decide(decision: Step) {
    const missing = (decision === "add_detail" || decision === "judgement") && !note.trim();
    setNeedsNote(missing);
    if (missing) noteField.current?.focus();
    else onDecide(decision);
  }

  return (
    <section className="staff-detail" aria-label={ref}>
      <h2 ref={heading} tabIndex={-1}>
        <ItemName item={item} />{" "}
        <span className="staff-detail-type">
          {t("staff.typeVersion", { type: t(`staff.types.${item.item_type}`), version: item.version })}
        </span>
      </h2>
      <SourceText item={item} ref={text} hidden={hidden} />
      <div className="staff-meta">
        <Badge kind={STATE_ICONS[item.status] ?? "plain"}>{t(`staff.states.${item.status}`)}</Badge>
        <span>{t(`staff.areas.${item.area}`)}</span>
        <span>{t("staff.review.approvals", { count, total: item.required_approvals })}</span>
        <span>
          {t("staff.review.added")} <DateTime value={item.created_at} />
        </span>
      </div>
      {item.issues?.length ? (
        <ul className="staff-plain-list" aria-label={t("staff.intake.issuesTitle")}>
          {item.issues.map((code) => (
            <li key={code}>
              <Badge kind="pending">{t(`staff.review.issues.${code}`, { defaultValue: code })}</Badge>
            </li>
          ))}
        </ul>
      ) : null}
      {item.risk === "high" ? (
        <p>{t(item.item_type === "questions" && item.required_approvals === 1 ? "staff.questions.expertOnly" : "staff.review.highRisk")}</p>
      ) : null}
      {!hidden && item.item_type === "node" && (item.version > 1 || isStudyReason(item.text.reason)) ? (
        <NodeWriters code={item.text.ref} />
      ) : null}
      {hidden ? null : <Judgements item={item} />}
      {hidden ? null : <Decisions item={item} />}
      {why ? <p>{t(why)}</p> : null}
      {hidden && !canJudge(item) ? null : hidden ? (
        <form
          className="staff-decide"
          onSubmit={(event) => {
            event.preventDefault();
            decide(item.judgement_needed ? "judgement" : "add_detail");
          }}
        >
          <p>{t(item.sources.length > 0 ? "staff.review.sourceFirst" : "staff.review.judgeNoSource")}</p>
          <AreaField
            ref={noteField}
            label={t("staff.review.judgement")}
            readOnly={busy}
            value={note}
            error={needsNote ? t("staff.review.needsJudgement") : null}
            onChange={(event) => onNote(event.target.value)}
          />
          <button type="submit" className="button-primary" aria-busy={busy}>
            {t("staff.review.recordJudgement")}
          </button>
        </form>
      ) : allowed.length > 0 ? (
        <div className="staff-decide">
          <NoteField
            ref={noteField}
            label={t("staff.note")}
            readOnly={busy}
            value={note}
            onChange={(event) => onNote(event.target.value)}
          />
          <ErrorText>{needsNote ? t("staff.review.needsNote") : null}</ErrorText>
          <div className="staff-actions" role="group" aria-label={t("staff.review.decision")}>
            {allowed.map((decision) => {
              const key = shortcuts ? SHORTCUTS[decision] : undefined;
              return (
                <button
                  key={decision}
                  type="button"
                  className={decision === "approve" ? "button-primary" : "button-secondary"}
                  aria-keyshortcuts={key}
                  aria-busy={busy}
                  onClick={() => decide(decision)}
                >
                  {t(`staff.review.${decision}`)}
                  {key ? <kbd aria-hidden="true">{key}</kbd> : null}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}
      <ErrorText>{error}</ErrorText>
      {item.item_type === "questions" && item.status === "open" && isApprover(me, item.area) ? (
        <QuestionsEditor
          code={item.text.ref}
          version={item.version}
          questions={item.text.questions}
          onSaved={onQuestions}
        />
      ) : null}
      {item.item_type === "passage" ? <ReviewHistory key={item.status} item={item} /> : null}
    </section>
  );
}

export function ReviewPage() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const request = useStaffRequest();
  const itemName = useItemName();
  const [search, setSearch] = useSearchParams();
  const wanted = search.get("status") ?? "open";
  const filter = FILTERS.includes(wanted) ? wanted : "open";
  const type = ITEM_TYPES.find((value) => value === search.get("type")) ?? "";
  const offset = Math.max(0, Math.floor(Number(search.get("offset")) || 0));
  const query = new URLSearchParams();
  if (filter !== "all") query.set("status", filter);
  if (type) query.set("item_type", type);
  if (offset) query.set("offset", String(offset));
  const list = useLoad<ReviewItem[]>(`/api/v1/review${query.size ? `?${query}` : ""}`);
  // Without the counts, the filter and the list still work.
  const counts = useLoad<ReviewCounts>("/api/v1/review/counts");
  const count = (status: string, itemType: ItemType | "") => {
    const statuses = status === "all" ? Object.keys(counts.data ?? {}) : [status];
    const types: readonly ItemType[] = itemType ? [itemType] : ITEM_TYPES;
    return statuses.reduce(
      (sum, one) => sum + types.reduce((part, of) => part + (counts.data?.[one]?.[of] ?? 0), 0),
      0,
    );
  };
  const pages = counts.data ? Math.ceil(count(filter, type) / PAGE_SIZE) : 0;
  const option = (value: ItemType | "") => {
    const name = value ? t(`staff.types.${value}`) : t("staff.review.allTypes");
    return { value, text: counts.data ? `${name} (${count(filter, value)})` : name };
  };

  function show(changes: Record<string, string>) {
    setSearch((old) => {
      old.delete("item");
      for (const [name, value] of Object.entries(changes)) {
        if (value) old.set(name, value);
        else old.delete(name);
      }
      return old;
    });
  }
  const id = search.get("item");
  const listed = list.data?.find((item) => item.id === id);
  // A link can open an item that is not in this list.
  const single = useLoad<ReviewItem>(
    id && list.data && !listed ? `/api/v1/review/${encodeURIComponent(id)}` : null,
  );
  const item = id ? (listed ?? single.data) : list.data?.[0];

  // A new version of the verse is a new text. The user must see its start again.
  const hidden = item ? needsJudgement(me, item) : false;
  const textId = item ? textKey(item, hidden) : undefined;
  const source = useTextInView(textId);
  const buttons = useRef<HTMLUListElement>(null);
  const { kept, keep } = useKept<Record<string, string>>(`jg.review.${me.id}`);
  const [notes, setNotes] = useState<Record<string, string>>(kept ?? {});
  // The user can move to a different item before the answer. The message tells the reference.
  const [decidedRef, setDecidedRef] = useState("");
  const [done, setDone] = useState<"saved" | "judged" | null>(null);
  // The first decision key can only scroll. A screen reader gets a message about it.
  // The message is for one text. It goes away when the text changes.
  const [scrolledFor, setScrolledFor] = useState<string | null>(null);
  const scrolled = scrolledFor !== null && scrolledFor === textId;
  const setScrolled = (on: boolean) => setScrolledFor(on ? (textId ?? null) : null);
  const [shortcuts, setShortcuts] = useState(() => readSaved(SHORTCUTS_KEY) !== "off");
  const action = useAction({
    not_open: "staff.review.closedNow",
    already_decided: "staff.review.decided",
    ...PART_TEXTS,
    author_cannot_approve: "staff.review.hadPart",
    forbidden: "staff.review.role",
    already_judged: "forge.judgedBefore",
    judgement_required: "forge.judgeFirst",
  });

  function select(next: string) {
    setScrolled(false);
    setSearch(
      (old) => {
        old.set("item", next);
        return old;
      },
      { replace: true },
    );
  }

  function replace(changed: ReviewItem) {
    const change = (old: ReviewItem) => (old.id === changed.id ? changed : old);
    list.update((items) => items.map(change));
    single.update(change);
  }

  function decide(target: ReviewItem, decision: Step) {
    if (action.busy) return;
    setDecidedRef(itemName(target));
    setDone(null);
    setScrolled(false);
    const path = `/api/v1/review/${target.id}`;
    const text = notes[target.id]?.trim() || null;
    const judges = decision === "judgement";
    void action.run(async () => {
      try {
        const body = JSON.stringify(judges ? { judgement: text } : { decision, note: text });
        if (judges) {
          const takes = target.judgement_item_id ?? target.id;
          replace(await request<ReviewItem>(`/api/v1/review/${takes}/judgement`, { method: "POST", body }));
          // One judgement shows the text of each draft of the item.
          const same = [target, ...(list.data ?? [])].filter(
            (other, i, all) => other.judgement_item_id === takes && other.id !== takes && all.findIndex(({ id }) => id === other.id) === i,
          );
          for (const other of same) {
            // The server has the judgement, so an error here is not an error of the judgement.
            await request<ReviewItem>(`/api/v1/review/${other.id}`).then(replace, () => {});
          }
        } else {
          replace(await request<ReviewItem>(`${path}/decision`, { method: "POST", body }));
        }
        counts.reload();
      } catch (error) {
        if (OLD_ITEM.some((code) => hasCode(error, code))) {
          // The page has old data. If the new read fails, the first error is the important one.
          await request<ReviewItem>(path).then(replace, () => {});
        }
        throw error;
      }
      setNotes((old) => ({ ...old, [target.id]: "" }));
      setDone(judges ? "judged" : "saved");
    });
  }

  function switchShortcuts(on: boolean) {
    setShortcuts(on);
    save(SHORTCUTS_KEY, on ? "on" : "off");
  }

  const onKey = useEffectEvent((event: KeyboardEvent) => {
    if (!shortcuts) return;
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.target instanceof Element && event.target.closest(FIELDS)) return;
    if (event.key === "j" || event.key === "k") {
      const items = list.data ?? [];
      const now = items.findIndex((other) => other.id === item?.id);
      const next = Math.max(0, now + (event.key === "j" ? 1 : -1));
      if (next === now || next >= items.length) return;
      select(items[next].id);
      buttons.current?.querySelectorAll("button")[next]?.focus();
      return;
    }
    const decision = event.key === "a" ? "approve" : event.key === "r" ? "reject" : null;
    // A key must not decide on a text that the page hides.
    if (!decision || event.repeat || !item || hidden) return;
    if (!permission(item).allowed.includes(decision)) return;
    // The text can be below the list or above the window. Show it first. The next key decides.
    if (source.check()) decide(item, decision);
    else {
      source.show();
      setScrolled(true);
    }
  });

  useEffect(() => {
    const listener = (event: KeyboardEvent) => onKey(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  return (
    <>
      <PageTitle title={t("staff.pages.review")} />
      <LeaveWarning dirty={Object.values(notes).some((note) => note.trim())} keep={() => keep(notes)} />
      <div className="staff-review">
        <div className="staff-list">
          {/* The filter is outside the part, so it keeps the focus during a load. */}
          <SelectField
            label={t("staff.review.show")}
            value={filter}
            onChange={(event) => show({ status: event.target.value, offset: "" })}
            options={FILTERS.map((value) => ({ value, text: t(`staff.review.filters.${value}`) }))}
          />
          <SelectField
            label={t("staff.review.type")}
            value={type}
            onChange={(event) => show({ type: event.target.value, offset: "" })}
            options={[option(""), ...ITEM_TYPES.map(option)]}
          />
          <CheckField
            label={t("staff.review.shortcuts")}
            role="switch"
            checked={shortcuts}
            onChange={(event) => switchShortcuts(event.target.checked)}
          />
          <Part title={t("staff.review.items")} load={list}>
            {(items) =>
              items.length === 0 ? (
                <p>{t("staff.review.empty")}</p>
              ) : (
                <>
                  {shortcuts ? (
                    <p className="staff-hints">
                      <kbd>j</kbd> <span>{t("staff.review.next")}</span> <kbd>k</kbd>{" "}
                      <span>{t("staff.review.previous")}</span>
                    </p>
                  ) : null}
                  <ul className="staff-items" ref={buttons}>
                    {items.map((other) => (
                      <li key={other.id}>
                        <button
                          type="button"
                          aria-current={other.id === item?.id ? "true" : undefined}
                          onClick={() => select(other.id)}
                        >
                          <ItemName item={other} />
                          <span>
                            {t("staff.typeVersion", {
                              type: t(`staff.types.${other.item_type}`),
                              version: other.version,
                            })}
                          </span>
                          <Badge kind={STATE_ICONS[other.status] ?? "plain"}>
                            {t(`staff.states.${other.status}`)}
                          </Badge>
                        </button>
                      </li>
                    ))}
                  </ul>
                </>
              )
            }
          </Part>
          {pages > 1 || offset > 0 ? (
            <nav className="staff-actions" aria-label={t("staff.review.pages")}>
              <button
                type="button"
                className="button-secondary"
                disabled={offset === 0}
                onClick={() => show({ offset: String(Math.max(0, offset - PAGE_SIZE) || "") })}
              >
                {t("staff.review.previousPage")}
              </button>
              <span className="staff-number">
                {t("staff.review.pageNumber", {
                  page: Math.floor(offset / PAGE_SIZE) + 1,
                  total: Math.max(pages, Math.floor(offset / PAGE_SIZE) + 1),
                })}
              </span>
              <button
                type="button"
                className="button-secondary"
                disabled={offset + PAGE_SIZE >= pages * PAGE_SIZE}
                onClick={() => show({ offset: String(offset + PAGE_SIZE) })}
              >
                {t("staff.review.nextPage")}
              </button>
            </nav>
          ) : null}
        </div>
        <div>
          <DoneText>
            {done
              ? t(`staff.review.${done}`, { ref: decidedRef })
              : scrolled
                ? t("staff.review.scrolled")
                : null}
          </DoneText>
          {item ? (
            <Detail
              key={item.id}
              item={item}
              text={source.text}
              note={notes[item.id] ?? ""}
              onNote={(note) => setNotes((old) => ({ ...old, [item.id]: note }))}
              shortcuts={shortcuts}
              busy={action.busy}
              error={action.error ? `${decidedRef}: ${t(action.error)}` : null}
              onDecide={(decision) => decide(item, decision)}
              onQuestions={({ review_item_id }) => {
                // The new version has its own review. The old one is closed.
                if (review_item_id) select(review_item_id);
                list.reload();
                counts.reload();
              }}
            />
          ) : id && list.data ? (
            <Part title={t("staff.review.item")} load={single}>
              {() => null}
            </Part>
          ) : null}
        </div>
      </div>
    </>
  );
}
