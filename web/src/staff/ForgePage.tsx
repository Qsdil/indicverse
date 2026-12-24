import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate } from "react-router";
import type { ForgeDraft, ForgeDraftRow } from "../api/forge";
import type { PassageRef } from "../api/knowledge";
import { Mark } from "../components/LabelMark";
import { SelectField, TextField } from "./Fields";
import { DRAFTS, FORGE_ERRORS, REVIEWS, STATE_MARKS, useForgeBase } from "./forge";
import { ModelNotice, Section } from "./ForgeParts";
import { useAction, useKeepFocus, useLoad } from "./hooks";
import { LeaveWarning, useKept } from "./LeaveWarning";
import { DateTime, DoneText, ErrorText, Part } from "./PageParts";
import { PageTitle } from "./PageTitle";
import { PassagePicker, VerseFinder } from "./PassagePicker";
import { hasRole, isStaff, useStaffRequest, useStaffUser } from "./session";
import { AREAS } from "./values";

// The limit of StartBody in backend/app/modules/forge/routes.py.
const MAX_VERSES = 20;
const MAX_LABEL = 500;

/** The router state of this page. */
export interface ForgeState {
  /** The verses of an answer, for a new draft. */
  passages?: PassageRef[];
  /** The i18n key of a message. */
  done?: string;
}

function StartForm({ first }: { first: PassageRef[] }) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const navigate = useNavigate();
  const base = useForgeBase();
  const me = useStaffUser();
  const staff = isStaff(me);
  const Finder = staff ? PassagePicker : VerseFinder;
  const { kept, keep } = useKept<{ passages: PassageRef[]; area: string; label: string }>(`jg.forge.start.${me.id}`);
  // The login does not keep the router state, so the kept entries have the verses of the answer.
  // The verses of a new answer come first. The verses after the limit wait until the user removes others.
  const [selected, setSelected] = useState(() => [
    ...first,
    ...(kept?.passages ?? []).filter(({ item_id }) => !first.some((other) => other.item_id === item_id)),
  ]);
  const passages = selected.slice(0, MAX_VERSES);
  const [area, setArea] = useState(kept?.area ?? "");
  const [label, setLabel] = useState(kept?.label ?? "");
  const [made, setMade] = useState<string | null>(null);
  const dirty = made === null && (passages.length > 0 || area !== "" || label.trim() !== "");
  const action = useAction(FORGE_ERRORS);
  useKeepFocus(action.busy);

  // The form is not dirty now, so the new page opens without a question.
  useEffect(() => {
    if (made !== null) void navigate(`${base}/${made}`);
  }, [made, base, navigate]);

  function start(event: FormEvent) {
    event.preventDefault();
    void action.run(async () => {
      const name = label.trim();
      const body = { passage_item_ids: passages.map(({ item_id }) => item_id), area, ...(name ? { label: name } : {}) };
      const draft = await request<ForgeDraft>(DRAFTS, { method: "POST", body: JSON.stringify(body) });
      setMade(draft.id);
    });
  }

  return (
    <Section title={t("forge.start")}>
      <LeaveWarning dirty={dirty} keep={() => keep({ passages: selected, area, label })} />
      {kept ? <p>{t("forge.restored")}</p> : null}
      <p>{t(staff ? "forge.startStaff" : passages.length > 0 ? "forge.startHelp" : "forge.startReader")}</p>
      <fieldset className="forge-editor" disabled={action.busy}>
        <Finder
          full={selected.length >= MAX_VERSES ? t("picker.limit", { max: MAX_VERSES }) : null}
          onAdd={(passage) =>
            setSelected((old) => (old.some(({ item_id }) => item_id === passage.item_id) ? old : [...old, passage]))
          }
        />
      </fieldset>
      {staff ? null : (
        <Link className="staff-link" to="/ask">
          {t("forge.toAsk")}
        </Link>
      )}
      {selected.length > MAX_VERSES ? (
        <p>{t("myRules.lostVerses", { number: selected.length - MAX_VERSES })}</p>
      ) : null}
      {passages.length > 0 ? (
        <form className="staff-entry" onSubmit={start}>
          <fieldset className="forge-editor" disabled={action.busy}>
            <ul className="staff-plain-list forge-verses" aria-label={t("forge.verses")}>
              {passages.map(({ item_id, ref }) => (
                <li key={item_id}>
                  <strong translate="no">{ref}</strong>
                  <button
                    type="button"
                    className="button-secondary"
                    aria-label={t("forge.removeVerse", { ref })}
                    onClick={() => setSelected((old) => old.filter((other) => other.item_id !== item_id))}
                  >
                    {t("forge.remove")}
                  </button>
                </li>
              ))}
            </ul>
            <div className="staff-fields">
              <SelectField
                choose
                label={t("staff.area")}
                value={area}
                onChange={(event) => setArea(event.target.value)}
                options={AREAS.map((value) => ({ value, text: t(`staff.areas.${value}`) }))}
              />
              <TextField
                label={t("forge.name")}
                maxLength={MAX_LABEL}
                value={label}
                onChange={(event) => setLabel(event.target.value)}
              />
            </div>
            <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
            <button type="submit" className="button-primary" aria-busy={action.busy}>
              {t("forge.startDraft")}
            </button>
          </fieldset>
        </form>
      ) : null}
    </Section>
  );
}

interface DraftListProps {
  path: string;
  title: string;
  empty: string;
  /** The drafts wait for the user as an expert, who must judge the verses before the name shows. */
  judge?: boolean;
}

function DraftList({ path, title, empty, judge = false }: DraftListProps) {
  const { t } = useTranslation();
  const base = useForgeBase();
  const list = useLoad<ForgeDraftRow[]>(path);
  const nameOf = (draft: ForgeDraftRow) => (judge && draft.judgement === null ? null : draft.label);
  return (
    <Part title={title} load={list}>
      {(drafts) =>
        drafts.length === 0 ? (
          <p>{empty}</p>
        ) : (
          <>
            {drafts.some(nameOf) ? <ModelNotice /> : null}
            <ul className="staff-plain-list forge-drafts">
              {drafts.map((draft, index) => (
                <li key={draft.id}>
                  <Link className="staff-link" to={`${base}/${draft.id}`}>
                    {nameOf(draft) ?? t("forge.draftNumber", { number: index + 1 })}
                  </Link>
                  <Mark {...STATE_MARKS[draft.state]}>{t(`forge.states.${draft.state}`)}</Mark>
                  <span>{t(`staff.areas.${draft.area}`)}</span>
                  {draft.node_code ? <span translate="no">{draft.node_code}</span> : null}
                  {draft.state === "temp" ? (
                    <span className="staff-muted">
                      {t("forge.expires")} <DateTime value={draft.expires_at} />
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          </>
        )
      }
    </Part>
  );
}

/** The drafts of the user, and the start of a new one. An expert also sees the drafts that wait. */
export function ForgePage() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const state = useLocation().state as ForgeState | null;
  return (
    <>
      <PageTitle title={t("forge.title")} />
      <p className="forge-text">{t("forge.intro")}</p>
      <DoneText>{state?.done ? t(state.done) : null}</DoneText>
      {hasRole(me, ["expert"]) ? (
        <DraftList judge path={REVIEWS} title={t("forge.reviews")} empty={t("forge.noReviews")} />
      ) : null}
      <StartForm first={state?.passages ?? []} />
      <DraftList path={DRAFTS} title={t("forge.drafts")} empty={t("forge.noDrafts")} />
    </>
  );
}
