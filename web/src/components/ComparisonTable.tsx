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

export function ComparisonTable({ rows, editionTitle, inputScript }: ComparisonTableProps) {
  const { t } = useTranslation();
  const userTitle = t("comparison.user");
  const storedTitle = t("comparison.stored", { edition: editionTitle });
  return (
    <div>
      {/* The CSS uses display: block. Some browsers then drop the table roles. The explicit roles keep them. */}
      <table className="comparison" role="table">
        {/* eslint-disable-next-line jsx-a11y/no-redundant-roles -- The role of thead is redundant in HTML, but a browser can drop it with display: block. */}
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
        {/* eslint-disable-next-line jsx-a11y/no-redundant-roles -- The role of tbody is redundant in HTML, but a browser can drop it with display: block. */}
        <tbody role="rowgroup">
          {rows.map((row) => (
            <tr key={row.pada_index} role="row">
              {/* eslint-disable-next-line jsx-a11y/no-interactive-element-to-noninteractive-role -- The linter takes td as an interactive cell of a grid. This cell holds only text, and the role cell keeps its table meaning with display: block. */}
              <td role="cell" data-label={userTitle} lang={INPUT_LANG[inputScript]}>
                <Tokens tokens={row.user} />
              </td>
              {/* eslint-disable-next-line jsx-a11y/no-interactive-element-to-noninteractive-role -- Same reason as for the first cell. The stored text is Sanskrit, so the cell has lang sa. */}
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
