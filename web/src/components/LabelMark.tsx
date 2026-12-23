import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { AnswerLabel, LineLabel } from "../api/engine";
import "./LabelMark.css";

const ICONS = {
  check: <path d="M3 8.5l3.5 3.5L13 4.5" />,
  cross: <path d="M4 4l8 8M12 4l-8 8" />,
  question: <path d="M5.5 6a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .8-1 1.5M8 12.6v.4" />,
  page: <path d="M4 2h5.5L12 4.5V14H4zM6.5 7.5h3M6.5 10.5h3" />,
  text: <path d="M2.5 4h11M2.5 8h11M2.5 12h7" />,
  person: <path d="M10.5 5a2.5 2.5 0 1 1-5 0a2.5 2.5 0 0 1 5 0zM3 14c.5-3 2.3-4.5 5-4.5s4.5 1.5 5 4.5" />,
  arrow: <path d="M3 8h10M9 4l4 4l-4 4" />,
  clock: <path d="M14 8a6 6 0 1 1-12 0a6 6 0 0 1 12 0zM8 4.5V8l2.5 1.5" />,
  info: <path d="M14 8a6 6 0 1 1-12 0a6 6 0 0 1 12 0zM8 7.5v4M8 4.5v.3" />,
} satisfies Record<string, ReactNode>;
export type IconName = keyof typeof ICONS;

interface MarkProps {
  icon: IconName;
  /** Green is only for an approved state. Amber is only for a state that waits. */
  tone?: "approved" | "pending";
  children: string;
}

/** A short state with an icon and a text. */
export function Mark({ icon, tone, children }: MarkProps) {
  return (
    <span className={`mark${tone ? ` mark-${tone}` : ""}`}>
      <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
        {ICONS[icon]}
      </svg>
      {children}
    </span>
  );
}

export const LABELS = [
  "PAGE",
  "APPROVED",
  "RECALLED",
  "UNKNOWN",
  "TEXT",
  "COMMENTATOR",
  "INFERENCE",
] as const satisfies (AnswerLabel | LineLabel)[];

const LABEL_ICONS: Record<AnswerLabel | LineLabel, IconName> = {
  PAGE: "page",
  APPROVED: "check",
  RECALLED: "clock",
  UNKNOWN: "question",
  TEXT: "text",
  COMMENTATOR: "person",
  INFERENCE: "arrow",
};

interface LabelMarkProps {
  label: AnswerLabel | LineLabel;
  /** The reference of the passage of a TEXT line. */
  reference?: string;
}

/** The label of a statement or of a line: where its text comes from. */
export function LabelMark({ label, reference }: LabelMarkProps) {
  const { t } = useTranslation();
  const text = t(`labels.${label}`);
  return (
    <Mark icon={LABEL_ICONS[label]} tone={label === "APPROVED" ? "approved" : undefined}>
      {reference ? `${text} ${reference}` : text}
    </Mark>
  );
}
