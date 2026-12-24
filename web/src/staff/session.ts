import { createContext, use, useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ApiError, apiFetch, apiUpload, setCsrfToken } from "../api/client";

// These roles match TOTP_ROLES in backend/app/modules/auth/models.py.
export type StaffRole = "reviewer" | "expert" | "developer" | "superadmin";
const STAFF_ROLES: string[] = ["reviewer", "expert", "developer", "superadmin"] satisfies StaffRole[];

export type StaffPage =
  | "register"
  | "intake"
  | "review"
  | "reading"
  | "knowledge"
  | "forge"
  | "updates"
  | "releases"
  | "bin"
  | "audit"
  | "users";

/** The roles that the server permits for each page. */
export const PAGE_ROLES: Record<StaffPage, StaffRole[]> = {
  register: ["reviewer", "expert", "developer", "superadmin"],
  intake: ["reviewer", "expert", "developer", "superadmin"],
  review: ["reviewer", "expert", "developer", "superadmin"],
  reading: ["reviewer", "expert", "developer", "superadmin"],
  knowledge: ["reviewer", "expert", "developer", "superadmin"],
  forge: ["reviewer", "expert", "developer", "superadmin"],
  updates: ["reviewer", "expert", "developer", "superadmin"],
  releases: ["superadmin"],
  bin: ["developer", "superadmin"],
  audit: ["developer", "superadmin"],
  users: ["superadmin"],
};

/** The JSON of GET /api/v1/auth/me. */
export interface Me {
  id: string;
  email: string;
  display_name: string;
  roles: { role: string; area: string | null }[];
  totp_enabled: boolean;
  totp_passed: boolean;
  csrf_token: string;
}

/** Why the login page opens: no session, or a session that too many wrong codes closed. */
export type LoginReason = "required" | "closed";

/** The router state of the login page and the TOTP page. `from` is the path to open after them. */
export interface AuthState {
  from?: string;
  reason?: LoginReason;
}

interface StaffSession {
  me: Me;
  /** The path to open after a new login or TOTP check. */
  from: string;
  /** Read the session again, and keep the page and its entries. */
  refresh: () => Promise<void>;
}

/** RequireStaff, ReaderLayout, and TotpPage give this value. */
export const StaffSessionContext = createContext<StaffSession | null>(null);

export function useStaffSession(): StaffSession {
  const session = use(StaffSessionContext);
  if (!session) throw new Error("This hook needs RequireStaff, ReaderLayout, or TotpPage.");
  return session;
}

export function useStaffUser(): Me {
  return useStaffSession().me;
}

export function hasCode(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.code === code;
}

export function hasRole(me: Me, roles: string[]): boolean {
  return me.roles.some(({ role }) => roles.includes(role));
}

export function isStaff(me: Me): boolean {
  return hasRole(me, STAFF_ROLES);
}

/** Give a reason if the error means that the session is not valid. */
export function loginReason(error: unknown): LoginReason | null {
  if (!(error instanceof ApiError) || error.status !== 401) return null;
  return error.code === "session_closed" ? "closed" : "required";
}

/** Give the i18n key of the message for an error that has no special message. */
export function errorKey(error: unknown) {
  if (!(error instanceof ApiError)) return "staff.network";
  if (error.code === "csrf") return "staff.sessionChanged";
  if (error.code === "not_found") return "staff.itemNotFound";
  if (error.status === 422) return "staff.invalid";
  return error.status === 429 ? "staff.tooManyAttempts" : "staff.server";
}

/** The pages for each user with an account. */
const READER_PATH = /^\/(ask|my-rules|forge(\/[0-9a-f-]{36})?)$/;

export function isReaderPath(path: string): boolean {
  return READER_PATH.test(path);
}

/** Accept only an internal staff path or reader path. Give the staff start page for each other value. */
export function safeStaffPath(path: unknown): string {
  if (typeof path !== "string") return "/staff";
  if (isReaderPath(path)) return path;
  if (!path.startsWith("/staff")) return "/staff";
  // The URL parser removes ".." parts, so the test is on the path that the browser opens.
  const { pathname, search, hash } = new URL(path, window.location.origin);
  const accepted = /^\/staff(\/|$)/.test(pathname) && !/^\/staff\/(login|totp)(\/|$)/.test(pathname);
  return accepted ? pathname + search + hash : "/staff";
}

export type MeState =
  | { status: "loading" }
  // `changed` is true after a refresh: a login in a second tab changed the session.
  | { status: "done"; me: Me; changed: boolean }
  | { status: "error"; error: unknown };

export function readMe(): Promise<Me> {
  return apiFetch<Me>("/api/v1/auth/me");
}

/** Read the session, and keep its CSRF token in memory. */
export function useMe() {
  const [state, setState] = useState<MeState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    readMe().then(
      (me) => {
        if (!active) return;
        setCsrfToken(me.csrf_token);
        setState({ status: "done", me, changed: false });
      },
      (error: unknown) => {
        if (active) setState({ status: "error", error });
      },
    );
    return () => {
      active = false;
    };
  }, [attempt]);

  /** Show the loading text, and start the page again. */
  function reload() {
    setState({ status: "loading" });
    setAttempt((value) => value + 1);
  }

  const refresh = useCallback(async () => {
    const me = await readMe();
    setCsrfToken(me.csrf_token);
    setState({ status: "done", me, changed: true });
  }, []);

  return { state, reload, refresh };
}

/**
 * Give the function that sends a request and handles the session errors.
 *
 * - 401: it opens the login page with the return path.
 * - 403 `totp_required`: it opens the TOTP page with the return path.
 * - 403 `csrf`: it reads the session again, and then throws the error. It never sends the request
 *   again, because the session can have a different user. The user must check the entry first.
 */
export function useStaffSend() {
  const { from, refresh } = useStaffSession();
  const navigate = useNavigate();
  const mounted = useRef(false);
  // A change of the query string changes `from`. It must not change the function.
  const latestFrom = useRef(from);

  useEffect(() => {
    latestFrom.current = from;
  }, [from]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  return useCallback(
    async <T>(send: () => Promise<T>): Promise<T> => {
      try {
        return await send();
      } catch (error) {
        let cause = error;
        if (hasCode(error, "csrf")) {
          await refresh().catch((refreshError: unknown) => {
            cause = refreshError;
          });
        }
        const reason = loginReason(cause);
        const target = reason
          ? "/staff/login"
          : hasCode(cause, "totp_required")
            ? "/staff/totp"
            : null;
        // A late answer must not move a user who left the page.
        if (!target || !mounted.current) throw cause;
        const path = latestFrom.current;
        const state: AuthState = reason ? { from: path, reason } : { from: path };
        void navigate(target, { replace: true, state });
        // The page closes now. Do not let it show an error before that.
        return new Promise<never>(() => {});
      }
    },
    [refresh, navigate],
  );
}

/** Give the request function of the staff pages. Show each error that it throws with `errorKey`. */
export function useStaffRequest() {
  const guard = useStaffSend();
  return useCallback(
    <T>(path: string, init?: RequestInit) => guard(() => apiFetch<T>(path, init)),
    [guard],
  );
}

/** Give the upload function of the staff pages. It handles errors as `useStaffRequest` does. */
export function useStaffUpload() {
  const guard = useStaffSend();
  return useCallback(
    <T>(...upload: Parameters<typeof apiUpload>) => guard(() => apiUpload<T>(...upload)),
    [guard],
  );
}
