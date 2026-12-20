import { Fragment } from "react";
import { useTranslation } from "react-i18next";
import type { ComparisonRow, InputScript, Token } from "../api/types";
import "./ComparisonTable.css";

interface ComparisonTableProps {
  rows: ComparisonRow[];
  editionTitle: string;
  inputScript: InputScript;
}

// Use this only for a match with the Sanskrit text. Thus "latin" is Harvard-Kyoto here.
export const INPUT_LANG: Record<InputScript, string> = {
  devanagari: "sa",
  iast: "sa-Latn",
  latin: "sa-Latn",
};

function Tokens({ tokens }: { tokens: Token[] }) {
  const { t, i18n } = useTranslation();
  return tokens.map((token, index) => (
    <Fragment key={index}>
      {index > 0 ? " " : null}
      {token.same ? (
        token.text
      ) : (
        <mark className="diff">
          {token.text}
          <span className="visually-hidden" lang={i18n.language}>
            {` (${t("comparison.different")})`}
          </span>
        </mark>
      )}
    </Fragment>
  ));
}

/** True if a row has a word. A comparison with no word is empty. */
export const hasWords = (rows: ComparisonRow[]) =>
  rows.some((row) => row.user.length > 0 || row.stored.length > 0);

const isDifferent = (token: Token) => !token.same;

function hasDifference(rows: ComparisonRow[]): boolean {
  return rows.some((row) => row.user.some(isDifferent) || row.stored.some(isDifferent));
}

// The roles are explicit because "display: block" on a phone removes the table semantics.
export function ComparisonTable({ rows, editionTitle, inputScript }: ComparisonTableProps) {
  const { t } = useTranslation();
  const userTitle = t("comparison.user");
  const storedTitle = t("comparison.stored", { edition: editionTitle });
  return (
    <div>
      {/* The CSS uses display: block. Some browsers then drop the table roles. The explicit roles keep them. */}
      <table className="comparison" role="table">
        {/* eslint-disable-next-line jsx-a11y/no-redundant-roles -- See the comment above. */}
        <thead role="rowgroup">
          <tr role="row">
            <th role="columnheader" scope="col">
              {userTitle}
            </th>
            <th role="columnheader" scope="col">
              {storedTitle}
            </th>
          </tr>
        </thead>
        {/* eslint-disable-next-line jsx-a11y/no-redundant-roles -- See the comment above. */}
        <tbody role="rowgroup">
          {rows.map((row) => (
            <tr key={row.pada_index} role="row">
              {/* eslint-disable-next-line jsx-a11y/no-interactive-element-to-noninteractive-role -- See the comment above. */}
              <td role="cell" data-label={userTitle} lang={INPUT_LANG[inputScript]}>
                <Tokens tokens={row.user} />
              </td>
              {/* eslint-disable-next-line jsx-a11y/no-interactive-element-to-noninteractive-role -- See the comment above. */}
              <td role="cell" data-label={storedTitle} lang="sa">
                <Tokens tokens={row.stored} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {hasDifference(rows) ? <p className="comparison-legend">{t("comparison.legend")}</p> : null}
    </div>
  );
}
