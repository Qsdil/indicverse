import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { CheckField, NoteField } from "./Fields";
import { useAction, useLoad } from "./hooks";
import {
  Badge,
  DataTable,
  DateTime,
  DoneText,
  ErrorText,
  Part,
  sectionTitle,
  Stated,
} from "./PageParts";
import { PageTitle } from "./PageTitle";
import { hasCode, useStaffRequest, useStaffUser } from "./session";

interface ItemRef {
  type: "passage" | "translation";
  item_id: string;
  version: number;
}

interface Candidate extends ItemRef {
  ref: string | null;
}

interface Release {
  id: string;
  at: string;
  releaser_id: string;
  releaser_name: string;
  note: string | null;
  valid: boolean;
  manifest: { items: ItemRef[] };
}

const ERRORS = {
  releaser_not_independent: "staff.releases.notIndependent",
  passage_not_released: "staff.releases.verseFirst",
  not_approved: "staff.releases.notApproved",
  older_version: "staff.releases.olderVersion",
  invalid_items: "staff.releases.sameItem",
};

const keyOf = ({ type, item_id, version }: ItemRef) => `${type} ${item_id} ${version}`;

interface CandidateFormProps {
  candidates: Candidate[];
  /** The page owns the action, so its message stays when the last candidate goes away. */
  action: ReturnType<typeof useAction>;
  onStart: () => void;
  /** The server has a newer state than this list. */
  onStale: () => void;
  onReleased: (release: Release, items: Candidate[]) => void;
}

function CandidateForm({ candidates, action, onStart, onStale, onReleased }: CandidateFormProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [note, setNote] = useState("");

  function toggle(key: string) {
    const next = new Set(selected);
    if (!next.delete(key)) next.add(key);
    setSelected(next);
  }

  function release(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (action.busy) return;
    onStart();
    const items = candidates.filter((item) => selected.has(keyOf(item)));
    if (items.length === 0) {
      action.setError("staff.releases.selectFirst");
      return;
    }
    void action.run(async () => {
      const made = await request<Release>("/api/v1/releases", {
        method: "POST",
        body: JSON.stringify({
          items: items.map(({ type, item_id, version }) => ({ type, item_id, version })),
          note: note.trim() || null,
        }),
      }).catch((error: unknown) => {
        if (hasCode(error, "not_approved") || hasCode(error, "older_version")) onStale();
        throw error;
      });
      setSelected(new Set());
      setNote("");
      onReleased(made, items);
    });
  }

  return (
    <form className="staff-entry" onSubmit={release}>
      <ul className="staff-candidates">
        {candidates.map((item) => {
          const key = keyOf(item);
          return (
            <li key={key}>
              <CheckField
                label={t("staff.releases.item", {
                  ref: item.ref ?? t("notStated"),
                  type: t(`staff.types.${item.type}`),
                  version: item.version,
                })}
                checked={selected.has(key)}
                onChange={() => toggle(key)}
              />
            </li>
          );
        })}
      </ul>
      <NoteField
        label={t("staff.note")}
        value={note}
        onChange={(event) => setNote(event.target.value)}
      />
      <button type="submit" className="button-primary" aria-busy={action.busy}>
        {t(action.busy ? "staff.releases.releasing" : "staff.releases.release")}
      </button>
    </form>
  );
}

function NoCandidates() {
  const { t } = useTranslation();
  const text = useRef<HTMLParagraphElement>(null);

  // The form goes away with the last candidate, and its button can have the focus.
  useEffect(() => {
    if (document.activeElement === document.body) sectionTitle(text.current)?.focus();
  }, []);

  return <p ref={text}>{t("staff.releases.noCandidates")}</p>;
}

export function ReleasesPage() {
  const { t } = useTranslation();
  const me = useStaffUser();
  const candidates = useLoad<Candidate[]>("/api/v1/releases/candidates");
  const past = useLoad<Release[]>("/api/v1/releases");
  const action = useAction(ERRORS);
  const [done, setDone] = useState(false);

  function showRelease(release: Release, items: Candidate[]) {
    // The server refuses an older version of a released item, so it is not a candidate now.
    const isOpen = (candidate: Candidate) =>
      !items.some(
        (item) =>
          item.type === candidate.type &&
          item.item_id === candidate.item_id &&
          item.version >= candidate.version,
      );
    candidates.update((list) => list.filter(isOpen));
    past.update((list) => [release, ...list]);
    setDone(true);
  }

  return (
    <>
      <PageTitle title={t("staff.pages.releases")} />
      <Part title={t("staff.releases.candidates")} load={candidates}>
        {(list) =>
          list.length === 0 ? (
            <NoCandidates />
          ) : (
            <CandidateForm
              candidates={list}
              action={action}
              onStart={() => setDone(false)}
              onStale={candidates.reload}
              onReleased={showRelease}
            />
          )
        }
      </Part>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <DoneText>{done ? t("staff.releases.done") : null}</DoneText>
      <Part title={t("staff.releases.past")} load={past}>
        {(list) =>
          list.length === 0 ? (
            <p>{t("staff.releases.noReleases")}</p>
          ) : (
            <DataTable
              title={t("staff.releases.past")}
              columns={[
                t("staff.releases.date"),
                t("staff.releases.state"),
                t("staff.releases.items"),
                t("staff.note"),
                t("staff.releases.by"),
              ]}
            >
              {list.map((release) => (
                <tr key={release.id}>
                  <td className="staff-nowrap">
                    <DateTime value={release.at} />
                  </td>
                  <td>
                    <Badge kind={release.valid ? "ok" : "danger"}>
                      {t(release.valid ? "staff.releases.valid" : "staff.releases.notValid")}
                    </Badge>
                  </td>
                  <td className="staff-number">{release.manifest.items.length}</td>
                  <td>
                    <Stated value={release.note} />
                  </td>
                  <td>
                    {release.releaser_id === me.id ? (
                      t("staff.you")
                    ) : (
                      <>
                        {release.releaser_name} <span className="staff-id">{release.releaser_id}</span>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </DataTable>
          )
        }
      </Part>
    </>
  );
}
