import { useId, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router";
import { apiFetch, setCsrfToken } from "../api/client";
import { PageTitle } from "./PageTitle";
import { errorKey, isReaderPath, loginReason, safeStaffPath, type AuthState } from "./session";
import { StaffGate } from "./StaffParts";

interface LoginResponse {
  next: "done" | "totp" | "totp_enroll";
  csrf_token: string;
}

export function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const state = useLocation().state as AuthState | null;
  const from = safeStaffPath(state?.from);
  const id = useId();
  const password = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"staff.login.wrong" | ReturnType<typeof errorKey> | null>(null);

  async function logIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const { next, csrf_token } = await apiFetch<LoginResponse>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: fields.get("email"), password: fields.get("password") }),
      });
      setCsrfToken(csrf_token);
      if (next === "done") void navigate(from, { replace: true });
      else void navigate("/staff/totp", { replace: true, state: { from } satisfies AuthState });
    } catch (cause) {
      setBusy(false);
      // Here, a 401 means that the email or the password is wrong.
      if (loginReason(cause)) {
        setError("staff.login.wrong");
        if (password.current) {
          password.current.value = "";
          password.current.focus();
        }
      } else {
        setError(errorKey(cause));
      }
    }
  }

  const wrong = error === "staff.login.wrong";
  return (
    <StaffGate>
      <PageTitle title={t(isReaderPath(from) ? "login.title" : "staff.login.title")} focus={false} />
      <p id={`${id}-notice`} className="staff-notice" role="status">
        {state?.reason && !error ? t(`staff.login.${state.reason}`) : null}
      </p>
      <form className="staff-form" method="post" onSubmit={(event) => void logIn(event)}>
        <label htmlFor={`${id}-email`}>{t("staff.login.email")}</label>
        <input
          id={`${id}-email`}
          name="email"
          type="email"
          autoComplete="username"
          maxLength={320}
          required
          // eslint-disable-next-line jsx-a11y/no-autofocus -- The first field of the login page gets the focus.
          autoFocus
          aria-invalid={wrong}
          aria-describedby={`${id}-notice`}
        />
        <label htmlFor={`${id}-password`}>{t("staff.login.password")}</label>
        <input
          ref={password}
          id={`${id}-password`}
          name="password"
          type="password"
          autoComplete="current-password"
          required
          aria-invalid={wrong}
          aria-describedby={`${id}-error`}
        />
        <div id={`${id}-error`}>
          {error ? (
            <p className="staff-error" role="alert">
              {t(error)}
            </p>
          ) : null}
        </div>
        <button type="submit" className="button-primary" aria-busy={busy}>
          {busy ? t("staff.login.submitting") : t("staff.login.submit")}
        </button>
      </form>
    </StaffGate>
  );
}
