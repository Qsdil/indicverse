import { useId, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { NOT_STATED } from "../api/types";
import { Loading } from "../components/Loading";
import { useAction, type Load } from "./hooks";
import { errorKey } from "./session";
import "./StaffPages.css";

/** The title of the section that holds this element. It gets the focus when a control goes away. */
export function sectionTitle(element: Element | null): HTMLElement | null {
  return element?.closest("section")?.querySelector("h2") ?? null;
}

interface PartProps<T> {
  title: string;
  load: Load<T>;
  children: (data: T) => ReactNode;
}

/** One section of a page with its own loading text and error. An error does not move the focus. */
export function Part<T>({ title, load, children }: PartProps<T>) {
  const { t } = useTranslation();
  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const { data, error, reload } = load;

  function retry() {
    // The button goes away now, so the title gets the focus.
    heading.current?.focus();
    reload();
  }

  return (
    <section className="staff-part" aria-labelledby={id}>
      <h2 id={id} ref={heading} tabIndex={-1}>
        {title}
      </h2>
      {error !== undefined ? (
        <div className="staff-part-error">
          <ErrorText>{t(errorKey(error))}</ErrorText>
          <button type="button" className="button-secondary" onClick={retry}>
            {t("staff.retry")}
          </button>
        </div>
      ) : null}
      {data !== undefined ? children(data) : error === undefined ? <Loading /> : null}
    </section>
  );
}

export function ErrorText({ children }: { children: ReactNode }) {
  return children ? (
    <p className="staff-error" role="alert">
      {children}
    </p>
  ) : null;
}

/** The message after a good action. The element stays, so that a screen reader reads a new text. */
export function DoneText({ children }: { children: ReactNode }) {
  return (
    <p className="staff-done" role="status">
      {children}
    </p>
  );
}

/** Show a text of the API in the user language when it has no value. */
export function Stated({ value, lang }: { value: string | number | null; lang?: string }) {
  const { t } = useTranslation();
  if (value === null || value === "" || value === NOT_STATED) {
    return <span className="staff-muted">{t("notStated")}</span>;
  }
  return <span lang={lang}>{value}</span>;
}

export function DateTime({ value }: { value: string }) {
  const { i18n } = useTranslation();
  const format = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
  return <time dateTime={value}>{format.format(new Date(value))}</time>;
}

const ICONS = {
  ok: <path d="M3.5 8.5l3 3 6-7" />,
  pending: <path d="M8 4.5V8l2.5 1.5M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0z" />,
  closed: <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />,
  danger: <path d="M8 2.5l6 11H2zM8 6.5v3M8 11.4v.1" />,
  plain: <path d="M4 8h8" />,
};

/** A state with an icon and a text. The colour is only on the icon. */
export function Badge({ kind, children }: { kind: keyof typeof ICONS; children: string }) {
  return (
    <span className={`staff-badge staff-badge-${kind}`}>
      <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
        {ICONS[kind]}
      </svg>
      {children}
    </span>
  );
}

interface DataTableProps {
  title: string;
  /** The text of each column title. */
  columns: string[];
  children: ReactNode;
}

/** A wide table scrolls in its own container. The container takes the focus for the arrow keys. */
export function DataTable({ title, columns, children }: DataTableProps) {
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- A keyboard user must scroll this region with the arrow keys.
    <div className="staff-table" role="region" aria-label={title} tabIndex={0}>
      <table aria-label={title}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

interface FormPanelProps {
  title: string;
  children: ReactNode;
}

/** A form that opens below its title. */
export function FormPanel({ title, children }: FormPanelProps) {
  return (
    <details className="staff-panel">
      <summary>{title}</summary>
      {children}
    </details>
  );
}

interface ConfirmButtonProps {
  label: string;
  /** The effect of the action. */
  question: string;
  confirmLabel: string;
  onConfirm: () => Promise<void>;
}

/** A button for an action that is hard to undo. It asks for one confirmation in the same place. */
export function ConfirmButton({ label, question, confirmLabel, onConfirm }: ConfirmButtonProps) {
  const { t } = useTranslation();
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState<"start" | "open" | "cancelled">("start");
  const action = useAction();

  function cancel() {
    if (action.busy) return;
    action.setError(null);
    setStep("cancelled");
  }

  function confirm() {
    // The row loses its buttons after the action. Find the title while they are there.
    const title = sectionTitle(box.current);
    void action.run(async () => {
      await onConfirm();
      title?.focus();
    });
  }

  if (step !== "open") {
    return (
      <button
        type="button"
        className="button-danger"
        // eslint-disable-next-line jsx-a11y/no-autofocus -- After a cancel, the focus returns to the opening button.
        autoFocus={step === "cancelled"}
        onClick={() => setStep("open")}
      >
        {label}
      </button>
    );
  }
  return (
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions -- The box only catches Escape from the buttons inside it.
    <div
      ref={box}
      className="staff-confirm"
      onKeyDown={(event) => {
        if (event.key === "Escape") cancel();
      }}
    >
      <p id={id}>{question}</p>
      <ErrorText>{action.error ? t(action.error) : null}</ErrorText>
      <div className="staff-actions">
        <button
          type="button"
          className="button-danger"
          aria-describedby={id}
          aria-busy={action.busy}
          onClick={confirm}
        >
          {confirmLabel}
        </button>
        <button
          type="button"
          className="button-secondary"
          aria-describedby={id}
          // eslint-disable-next-line jsx-a11y/no-autofocus -- The safe choice gets the focus when the confirm box opens.
          autoFocus
          onClick={cancel}
        >
          {t("staff.cancel")}
        </button>
      </div>
    </div>
  );
}
