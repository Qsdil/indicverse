import { useTranslation } from "react-i18next";
import { RefHandle } from "../components/RefHandle";
import type { Load, SourceVerse } from "./hooks";
import { Badge, Part } from "./PageParts";
import { STATE_ICONS } from "./review";

/** Some verses, or a text that tells that no verse is there. */
export function VerseList({ verses }: { verses: SourceVerse[] }) {
  const { t } = useTranslation();
  return (
    <>
      {verses.length === 0 ? <p>{t("staff.review.noSource")}</p> : null}
      {verses.map(({ item_id, ref, text, iast, status }) =>
        text === null || status === null ? (
          <p key={item_id}>{t("staff.review.noVerse")}</p>
        ) : (
          <div key={item_id} className="staff-source">
            <p className="staff-meta">
              <RefHandle code={ref} />
              <Badge kind={STATE_ICONS[status] ?? "plain"}>{t(`staff.states.${status}`)}</Badge>
            </p>
            <p className="staff-verse" lang="sa">
              {text}
            </p>
            <p className="staff-verse" lang="sa-Latn">
              {iast}
            </p>
          </div>
        ),
      )}
    </>
  );
}

/** The verses that an item refers to. */
export function SourceVerses({ load }: { load: Load<SourceVerse[]> }) {
  const { t } = useTranslation();
  return (
    <Part title={t("staff.review.sources")} load={load}>
      {(verses) => <VerseList verses={verses} />}
    </Part>
  );
}
