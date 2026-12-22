import { useTranslation } from "react-i18next";
import "../../components/ComparisonTable.css";

export interface DiffSpan {
  text: string;
  same: boolean;
}

/** One row of GET /api/v1/pages/{id}/diff. The box is [left, top, width, height] in pixels. */
export interface DiffRow {
  line_a: string | null;
  line_b: string | null;
  box: number[] | null;
  spans_a: DiffSpan[];
  spans_b: DiffSpan[];
}

export type Slot = "a" | "b";

export interface ImageData {
  src: string;
  width: number;
  height: number;
}

function Spans({ spans }: { spans: DiffSpan[] }) {
  const { t } = useTranslation();
  return spans.map((span, index) =>
    span.same ? (
      <span key={index}>{span.text}</span>
    ) : (
      // The mark of the quote comparison: a background and a dotted underline.
      <mark key={index} className="diff">
        {span.text}
        <span className="visually-hidden">{` (${t("comparison.different")})`}</span>
      </mark>
    ),
  );
}

interface OcrDiffProps {
  rows: DiffRow[];
  /** It is null until the page image loads. */
  image: ImageData | null;
  onUse: (row: number, slot: Slot) => void;
}

/** One row for each line: the part of the image, result A, and result B. */
export function OcrDiff({ rows, image, onUse }: OcrDiffProps) {
  const { t } = useTranslation();
  return (
    <ol className="staff-diff" aria-label={t("staff.pageText.lines")}>
      {rows.map((row, index) => {
        const number = index + 1;
        return (
          <li key={index} aria-label={t("staff.pageText.lineNumber", { number })}>
            {image && row.box ? (
              <svg
                className="staff-crop"
                role="img"
                aria-label={t("staff.pageText.lineImage", { number })}
                viewBox={row.box.join(" ")}
                preserveAspectRatio="xMinYMid meet"
              >
                <image href={image.src} width={image.width} height={image.height} />
              </svg>
            ) : null}
            {(["a", "b"] as const).map((slot) => {
              const line = slot === "a" ? row.line_a : row.line_b;
              const name = slot.toUpperCase();
              return (
                <div key={slot} className="staff-reading">
                  <strong>{name}</strong>
                  {line === null ? (
                    <span className="staff-muted">{t("staff.pageText.noLine")}</span>
                  ) : (
                    <>
                      <span className="staff-verse" lang="sa" translate="no">
                        <Spans spans={slot === "a" ? row.spans_a : row.spans_b} />
                      </span>
                      <button
                        type="button"
                        className="button-secondary"
                        aria-label={t("staff.pageText.useLine", { name, number })}
                        onClick={() => onUse(index, slot)}
                      >
                        {t("staff.pageText.use", { name })}
                      </button>
                    </>
                  )}
                </div>
              );
            })}
          </li>
        );
      })}
    </ol>
  );
}
