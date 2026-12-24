import { useCallback, useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useBlocker } from "react-router";

// The app opens these pages when the session ends, or when it needs a code.
const SESSION_PAGES = ["/staff/login", "/staff/totp"];

/** Keep the unsaved entries of a page in the tab while the user logs in again. */
export function useKept<T>(key: string) {
  const [kept] = useState<T | null>(() => {
    try {
      return JSON.parse(sessionStorage.getItem(key) ?? "null") as T | null;
    } catch {
      return null;
    }
  });

  // The page has the kept entries now.
  useEffect(() => {
    try {
      sessionStorage.removeItem(key);
    } catch {
      // Storage is blocked.
    }
  }, [key]);

  /** Give false if the browser cannot keep the entries. */
  const keep = useCallback(
    (value: T): boolean => {
      try {
        sessionStorage.setItem(key, JSON.stringify(value));
        return true;
      } catch {
        return false;
      }
    },
    [key],
  );
  return { kept, keep };
}

interface QuestionTexts {
  title: string;
  stay: string;
  leave: string;
}

/** Ask the user before something goes away. The safe choice gets the focus. */
export function LeaveQuestion({ title, stay, leave, onStay, onLeave }: QuestionTexts & { onStay: () => void; onLeave: () => void }) {
  const id = useId();
  return (
    <div className="staff-leave" role="alertdialog" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      <div className="staff-actions">
        <button
          type="button"
          className="button-primary"
          // eslint-disable-next-line jsx-a11y/no-autofocus -- The safe choice gets the focus.
          autoFocus
          onClick={onStay}
        >
          {stay}
        </button>
        <button type="button" className="button-danger" onClick={onLeave}>
          {leave}
        </button>
      </div>
    </div>
  );
}

interface LeaveWarningProps {
  dirty: boolean;
  /** Give false if the browser does not keep the entries. */
  keep: () => boolean;
  /** Other texts, if the page does not lose a text that the user wrote. */
  texts?: QuestionTexts;
  /** The parameter of the URL that selects the item of the page. */
  param?: string;
}

/**
 * Ask before the page with unsaved text goes away. Do not stop a session page: a request waits
 * for that page, and the editor cannot work without a session. Keep the text instead.
 */
export function LeaveWarning({ dirty, keep, param, texts }: LeaveWarningProps) {
  const { t } = useTranslation();
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    const valueOf = ({ search }: { search: string }) => param && new URLSearchParams(search).get(param);
    if (!dirty) return false;
    if (
      currentLocation.pathname === nextLocation.pathname &&
      valueOf(currentLocation) === valueOf(nextLocation)
    ) {
      return false;
    }
    // If the browser cannot keep the text, the user must decide.
    return !(SESSION_PAGES.includes(nextLocation.pathname) && keep());
  });

  useEffect(() => {
    if (!dirty) return;
    // The browser shows its own question before a reload or a close of the tab.
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (blocker.state !== "blocked") return null;
  return (
    <LeaveQuestion
      title={t("staff.pageText.notSaved")}
      stay={t("staff.pageText.stay")}
      leave={t("staff.pageText.leave")}
      {...texts}
      onStay={() => blocker.reset()}
      onLeave={() => blocker.proceed()}
    />
  );
}
