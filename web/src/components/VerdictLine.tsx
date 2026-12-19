import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { EditionInfo, Verdict } from "../api/types";
import "./VerdictLine.css";

interface VerdictLineProps {
  verdict: Verdict;
  edition?: string;
  /** The list shows only for a miss. Without it, the miss has no list. */
  editionsSearched?: EditionInfo[];
  /** The text of the heading, if it is not the usual text of the verdict. */
  text?: string;
  level?: 2 | 3;
  headingId?: string;
}

const ICON_PATHS: Record<Verdict, ReactNode> = {
  found: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  close_match: (
    <path d="M5 9.5c2.5-2.5 4.5-2.5 7 0s4.5 2.5 7 0M5 15.5c2.5-2.5 4.5-2.5 7 0s4.5 2.5 7 0" />
  ),
  not_found: <path d="M16 10.5a5.5 5.5 0 1 1-11 0a5.5 5.5 0 0 1 11 0zM14.5 14.5L19 19" />,
};

export function EditionsSearched({ editions }: { editions: EditionInfo[] }) {
  const { t } = useTranslation();
  if (editions.length === 0) return null;
  return (
    <>
      <h3 className="verdict-editions-title">{t("editions.searched")}</h3>
      <ul className="verdict-editions">
        {editions.map(({ code, title, year }) => (
          <li key={code}>{t("editions.item", { title, year: year ?? t("notStated") })}</li>
        ))}
      </ul>
    </>
  );
}

export function VerdictLine({
  verdict,
  edition,
  editionsSearched = [],
  text,
  level = 2,
  headingId,
}: VerdictLineProps) {
  const { t } = useTranslation();
  const Heading = `h${level}` as const;
  return (
    <div className={`verdict verdict-${verdict}`}>
      <Heading id={headingId} className="verdict-text">
        <svg className="verdict-icon" viewBox="0 0 24 24" width="32" height="32" aria-hidden="true">
          {ICON_PATHS[verdict]}
        </svg>
        <span>{text ?? t(`verdict.${verdict}`, { edition })}</span>
      </Heading>
      {verdict === "not_found" ? (
        <>
          <p>{t("verdict.not_found_detail")}</p>
          <EditionsSearched editions={editionsSearched} />
        </>
      ) : null}
    </div>
  );
}
