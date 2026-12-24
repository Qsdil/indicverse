import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { FoundVerse } from "../api/forge";
import type { PassageRef } from "../api/knowledge";
import { SelectField, TextField } from "./Fields";
import { useAction, useLoad } from "./hooks";
import { DoneText, ErrorText } from "./PageParts";
import { errorKey, useStaffRequest } from "./session";

interface Reading {
  items: (PassageRef & { chapter: number | null; verse: number | null; status: string })[];
}

interface PickerProps {
  /** Why the page cannot take one more verse now. */
  full?: string | null;
  onAdd: (passage: PassageRef) => void;
}

/** Find a released verse by its place in an edition. Only staff can read the editions. */
export function PassagePicker({ full = null, onAdd }: PickerProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const editions = useLoad<{ code: string; title: string }[]>("/api/v1/editions");
  const [place, setPlace] = useState({ edition: "", chapter: "", verse: "" });
  const [missing, setMissing] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const action = useAction();
  const set = (name: keyof typeof place) => (event: { target: { value: string } }) =>
    setPlace((old) => ({ ...old, [name]: event.target.value }));

  function find(event: FormEvent) {
    event.preventDefault();
    setMissing(null);
    setAdded(null);
    if (full) {
      setMissing(full);
      return;
    }
    const [chapter, verse] = [place.chapter.trim(), place.verse.trim()];
    void action.run(async () => {
      const query = new URLSearchParams({ limit: "1", chapter, verse });
      const path = `/api/v1/reading/${encodeURIComponent(place.edition)}?${query}`;
      const [found] = (await request<Reading>(path)).items;
      // The answer starts at the next verse if this verse is not there.
      if (!found || found.chapter !== Number(chapter) || found.verse !== Number(verse)) {
        setMissing(t("picker.missing", { place: `${chapter}.${verse}` }));
      } else if (found.status !== "released") {
        setMissing(t("picker.notReleased", { ref: found.ref }));
      } else {
        onAdd({ item_id: found.item_id, ref: found.ref });
        setAdded(t("picker.added", { ref: found.ref }));
      }
    });
  }

  return (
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
      <button type="submit" className="button-secondary" aria-busy={action.busy}>
        {t("picker.add")}
      </button>
      <DoneText>{added}</DoneText>
      <ErrorText>
        {missing ?? (action.error ? t(action.error) : editions.error ? t(errorKey(editions.error)) : null)}
      </ErrorText>
    </form>
  );
}

/** Find a released verse by its reference. A reader cannot read the editions of the staff pages. */
export function VerseFinder({ full = null, onAdd }: PickerProps) {
  const { t } = useTranslation();
  const request = useStaffRequest();
  const [text, setText] = useState("");
  const [found, setFound] = useState<FoundVerse[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const action = useAction({ invalid_reference: "picker.wrongReference" });

  function find(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    setAdded(null);
    setFound([]);
    void action.run(async () => {
      const ref = text.trim();
      const verses = await request<FoundVerse[]>(`/api/v1/forge/passages?${new URLSearchParams({ ref })}`);
      setFound(verses);
      if (verses.length === 0) setProblem(t("picker.noVerse", { ref }));
    });
  }

  function add({ item_id, ref }: FoundVerse) {
    setProblem(full);
    setAdded(full ? null : t("picker.added", { ref }));
    if (!full) onAdd({ item_id, ref });
  }

  return (
    <>
      <form className="staff-reader-form" onSubmit={find}>
        <TextField
          label={t("picker.reference")}
          required
          maxLength={200}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <button type="submit" className="button-secondary" aria-busy={action.busy}>
          {t("picker.find")}
        </button>
        <DoneText>{added}</DoneText>
        <ErrorText>{problem ?? (action.error ? t(action.error) : null)}</ErrorText>
      </form>
      {found.length > 0 ? (
        <ul className="staff-plain-list forge-conflicts" aria-label={t("picker.found")}>
          {found.map((verse) => (
            <li key={verse.item_id}>
              <strong translate="no">{verse.ref}</strong>
              <p className="forge-verse-text" lang="sa">
                {verse.text}
              </p>
              <p>{verse.translation ?? t("notStated")}</p>
              <p>{verse.edition_title}</p>
              <div className="staff-actions">
                <button
                  type="button"
                  className="button-secondary"
                  aria-label={t("picker.addFrom", { ref: verse.ref, edition: verse.edition_title })}
                  onClick={() => add(verse)}
                >
                  {t("picker.add")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}
