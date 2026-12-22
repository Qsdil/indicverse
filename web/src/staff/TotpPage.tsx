import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, useLocation, useNavigate } from "react-router";
import { ApiError } from "../api/client";
import { Loading } from "../components/Loading";
import { PageTitle } from "./PageTitle";
import {
  errorKey,
  hasCode,
  isStaff,
  loginReason,
  safeStaffPath,
  StaffSessionContext,
  useMe,
  useStaffRequest,
  type AuthState,
} from "./session";
import { LoadError, LogoutButton, StaffBar, StaffGate } from "./StaffParts";

const CODE_LENGTH = 6;

interface StepProps {
  /** The path to open after the check. */
  from: string;
  /** Read the session again, because the TOTP state of the user changed. */
  onStale: () => void;
  /** A login in a second tab changed the session. Tell the user. */
  changed: boolean;
}

interface CodeFormProps extends StepProps {
  action: "confirm" | "verify";
  autoFocus?: boolean;
}

function isConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409;
}

function CodeForm({ action, autoFocus, from, onStale, changed }: CodeFormProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const request = useStaffRequest();
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"staff.totp.wrong" | ReturnType<typeof errorKey> | null>(
    changed ? "staff.sessionChanged" : null,
  );

  async function send(event: FormEvent) {
    event.preventDefault();
    // The server counts each wrong code, so a double click must not send two.
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await request(`/api/v1/auth/totp/${action}`, {
        method: "POST",
        body: JSON.stringify({ code }),
      });
      void navigate(from, { replace: true });
    } catch (cause) {
      if (isConflict(cause)) {
        onStale();
        return;
      }
      setBusy(false);
      if (hasCode(cause, "invalid_code")) {
        setError("staff.totp.wrong");
        setCode("");
        field.current?.focus();
      } else {
        setError(errorKey(cause));
      }
    }
  }

  return (
    <form className="staff-form" method="post" onSubmit={(event) => void send(event)}>
      <label htmlFor={`${id}-code`}>{t("staff.totp.code")}</label>
      <input
        ref={field}
        id={`${id}-code`}
        className="staff-code"
        name="code"
        type="text"
        inputMode="numeric"
        autoComplete="one-time-code"
        // eslint-disable-next-line jsx-a11y/no-autofocus -- The page chooses if the code field gets the focus.
        autoFocus={autoFocus}
        required
        value={code}
        // An app can show the code as "123 456". Keep only the digits of a pasted code.
        onChange={(event) => setCode(event.target.value.replace(/\D/g, "").slice(0, CODE_LENGTH))}
        aria-invalid={error === "staff.totp.wrong"}
        aria-describedby={`${id}-error`}
      />
      <div id={`${id}-error`}>
        {error ? (
          <div className="staff-error" role="alert">
            <p>{t(error)}</p>
            {error === "staff.totp.wrong" && action === "confirm" ? (
              <p>{t("staff.totp.earlier")}</p>
            ) : null}
          </div>
        ) : null}
      </div>
      <button
        type="submit"
        className="button-primary"
        disabled={code.length !== CODE_LENGTH}
        aria-busy={busy}
      >
        {busy ? t("staff.totp.submitting") : t("staff.totp.submit")}
      </button>
    </form>
  );
}

function VerifyStep(props: StepProps) {
  const { t } = useTranslation();
  return (
    <>
      <PageTitle title={t("staff.totp.verifyTitle")} focus={false} />
      <p>{t("staff.totp.verifyHelp")}</p>
      {/* eslint-disable-next-line jsx-a11y/no-autofocus -- The verify page has only this field. */}
      <CodeForm action="verify" autoFocus {...props} />
    </>
  );
}

interface Enrolment {
  otpauth_uri: string;
  qr_svg: string;
}

type EnrolState =
  | { status: "loading" }
  | { status: "done"; enrolment: Enrolment }
  | { status: "error"; error: unknown };

/** Give the key in groups of four letters, so that a user can type it. */
function typedKey(uri: string): string {
  const secret = new URL(uri).searchParams.get("secret") ?? "";
  return secret.match(/.{1,4}/g)?.join(" ") ?? "";
}

function EnrolStep(props: StepProps) {
  const { onStale } = props;
  const { t } = useTranslation();
  const request = useStaffRequest();
  const [state, setState] = useState<EnrolState>({ status: "loading" });
  const started = useRef(false);

  async function enrol() {
    setState({ status: "loading" });
    try {
      const enrolment = await request<Enrolment>("/api/v1/auth/totp/enroll", { method: "POST" });
      setState({ status: "done", enrolment });
    } catch (error) {
      if (isConflict(error)) onStale();
      else setState({ status: "error", error });
    }
  }

  useEffect(() => {
    // StrictMode runs this effect two times. A second call replaces the secret.
    if (started.current) return;
    started.current = true;
    void enrol();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- The effect must run one time. The started flag guards it. The function enrol changes in each render, and it uses the request function and the state setters. A run after each change would make a new secret each time.
  }, []);

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") {
    return <LoadError error={state.error} onRetry={() => void enrol()} />;
  }
  const { otpauth_uri, qr_svg } = state.enrolment;
  return (
    <>
      <PageTitle title={t("staff.totp.enrollTitle")} />
      <p>{t("staff.totp.scan")}</p>
      <p>{t("staff.totp.earlier")}</p>
      <img
        className="staff-qr"
        src={`data:image/svg+xml,${encodeURIComponent(qr_svg)}`}
        alt={t("staff.totp.qr")}
        width={220}
        height={220}
      />
      <p>
        {t("staff.totp.key")} <strong className="staff-key">{typedKey(otpauth_uri)}</strong>
      </p>
      <p>{t("staff.totp.then")}</p>
      <CodeForm action="confirm" {...props} />
    </>
  );
}

function TotpGate({ userName, children }: { userName?: string; children: ReactNode }) {
  const bar = (
    <StaffBar userName={userName}>
      <LogoutButton />
    </StaffBar>
  );
  return <StaffGate bar={bar}>{children}</StaffGate>;
}

export function TotpPage() {
  const from = safeStaffPath((useLocation().state as AuthState | null)?.from);
  const { state, reload, refresh } = useMe();

  if (state.status === "done") {
    const { me, changed } = state;
    // RequireStaff shows the no-access message to a user who has no staff role.
    if (me.totp_passed || !isStaff(me)) return <Navigate to={from} replace />;
    const Step = me.totp_enabled ? VerifyStep : EnrolStep;
    return (
      <StaffSessionContext value={{ me, from, refresh }}>
        <TotpGate userName={me.display_name}>
          {/* The key starts the step again for a different user. The old secret is not theirs. */}
          <Step key={me.id} from={from} onStale={reload} changed={changed} />
        </TotpGate>
      </StaffSessionContext>
    );
  }
  if (state.status === "error") {
    const reason = loginReason(state.error);
    if (reason) {
      return <Navigate to="/staff/login" replace state={{ from, reason } satisfies AuthState} />;
    }
    return (
      <TotpGate>
        <LoadError error={state.error} onRetry={reload} />
      </TotpGate>
    );
  }
  return (
    <TotpGate>
      <Loading />
    </TotpGate>
  );
}
