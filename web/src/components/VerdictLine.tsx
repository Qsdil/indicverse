import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { EditionInfo, Verdict } from "../api/types";
import "./VerdictLine.css";

interface VerdictLineProps {
  verdict: Verdict;
  edition?: string;
  editionsSearched: EditionInfo[];
}

const ICON_PATHS: Record<Verdict, ReactNode> = {
  found: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  close_match: (
    <path d="M5 9.5c2.5-2.5 4.5-2.5 7 0s4.5 2.5 7 0M5 15.5c2.5-2.5 4.5-2.5 7 0s4.5 2.5 7 0" />
  ),
  not_found: <path d="M16 10.5a5.5 5.5 0 1 1-11 0a5.5 5.5 0 0 1 11 0zM14.5 14.5L19 19" />,
};

export function VerdictLine({ verdict, edition, editionsSearched }: VerdictLineProps) {
  const { t } = useTranslation();
  return (
    <div className={`verdict verdict-${verdict}`}>
      <h2 className="verdict-text">
        <svg className="verdict-icon" viewBox="0 0 24 24" width="32" height="32" aria-hidden="true">
          {ICON_PATHS[verdict]}
        </svg>
        <span>{t(`verdict.${verdict}`, { edition })}</span>
      </h2>
      {verdict === "not_found" ? (
        <>
          <p>{t("verdict.not_found_detail")}</p>
          {editionsSearched.length > 0 ? (
            <>
              <h3 className="verdict-editions-title">{t("editions.searched")}</h3>
              <ul className="verdict-editions">
                {editionsSearched.map(({ code, title, year }) => (
                  <li key={code}>{t("editions.item", { title, year: year ?? t("notStated") })}</li>
                ))}
              </ul>
            </>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
