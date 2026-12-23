import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { apiFetch, setCsrfToken } from "../api/client";
import { LanguageSwitch, Wordmark } from "../components/TopBar";
import { errorKey, hasCode, loginReason, readMe, type AuthState } from "./session";
import "./Staff.css";

interface StaffBarProps {
  userName?: string;
  /** The user controls. */
  children?: ReactNode;
}

/** The 48px top bar of each staff page. On a phone, the user name is in a line below the bar. */
export function StaffBar({ userName, children }: StaffBarProps) {
  return (
    <>
      <header className="top-bar staff-bar">
        <Wordmark />
        <div className="staff-bar-controls">
          {userName ? <span className="staff-user">{userName}</span> : null}
          {children}
          <LanguageSwitch />
        </div>
      </header>
      {userName ? <p className="staff-user-line">{userName}</p> : null}
    </>
  );
}

interface StaffGateProps {
  bar?: ReactNode;
  children: ReactNode;
}

/** One narrow column below the bar: login, TOTP, and messages. */
export function StaffGate({ bar = <StaffBar />, children }: StaffGateProps) {
  return (
    <>
      {bar}
      <main className="staff-gate">{children}</main>
    </>
  );
}

interface LoadErrorProps {
  error: unknown;
  onRetry: () => void;
}

export function LoadError({ error, onRetry }: LoadErrorProps) {
  const { t } = useTranslation();
  // A load has no entry of the user to check. A changed session needs only a new load.
  const key = errorKey(error);
  return (
    <>
      <p className="staff-error" role="alert">
        {t(key === "staff.sessionChanged" ? "staff.sessionChangedNoEntry" : key)}
      </p>
      {/* If a second try fails, the new button gets the focus of the old button. */}
      {/* eslint-disable-next-line jsx-a11y/no-autofocus -- See the comment above. */}
      <button type="button" className="button-primary" autoFocus onClick={onRetry}>
        {t("staff.retry")}
      </button>
    </>
  );
}

/** End the session. It is safe to send a log out again, so an old CSRF token gets a second try. */
async function endSession(): Promise<void> {
  const send = () => apiFetch("/api/v1/auth/logout", { method: "POST" });
  try {
    await send();
  } catch (error) {
    if (!hasCode(error, "csrf")) throw error;
    setCsrfToken((await readMe()).csrf_token);
    await send();
  }
}

interface LogoutButtonProps {
  /** The path to open after the next login. */
  from?: string;
}

export function LogoutButton({ from }: LogoutButtonProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function logOut() {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try {
      await endSession();
    } catch (error) {
      // A 401 means that the session ended before. The user is logged out.
      if (!loginReason(error)) {
        setBusy(false);
        setFailed(true);
        return;
      }
    }
    setCsrfToken("");
    void navigate("/staff/login", { state: { from } satisfies AuthState });
  }

  return (
    <>
      {failed ? (
        <p className="staff-logout-error" role="alert">
          {t("staff.logoutFailed")}
        </p>
      ) : null}
      <button type="button" className="staff-logout" aria-busy={busy} onClick={() => void logOut()}>
        {t("staff.logout")}
      </button>
    </>
  );
}
