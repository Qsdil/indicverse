import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { errorKey, useStaffRequest } from "./session";

/** Give an i18n key for each special error code or HTTP status of an action. */
export type ErrorTexts = Record<string, string>;

export interface Load<T> {
  data?: T;
  error?: unknown;
  /** Read the data again. The old data stays until the answer arrives. */
  reload: () => void;
  /** Change the data after an action, without a new request. */
  update: (change: (data: T) => T) => void;
}

/** Read one API path. A null path reads nothing. */
export function useLoad<T>(path: string | null): Load<T> {
  const request = useStaffRequest();
  const [state, setState] = useState<{ path: string | null; data?: T; error?: unknown }>({ path });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (path === null) return;
    let active = true;
    request<T>(path).then(
      (data) => {
        if (active) setState({ path, data });
      },
      (error: unknown) => {
        if (active) setState((old) => ({ path, data: old.path === path ? old.data : undefined, error }));
      },
    );
    return () => {
      active = false;
    };
  }, [path, attempt, request]);

  const reload = useCallback(() => {
    setState((old) => ({ ...old, error: undefined }));
    setAttempt((value) => value + 1);
  }, []);
  const update = useCallback((change: (data: T) => T) => {
    setState((old) => (old.data === undefined ? old : { ...old, data: change(old.data) }));
  }, []);

  // After a path change, the old data is for a different path.
  const current = state.path === path ? state : undefined;
  return { data: current?.data, error: current?.error, reload, update };
}

/** Run one action at a time, and keep the i18n key of its error. */
export function useAction(texts: ErrorTexts = {}) {
  const running = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<void>): Promise<void> {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (cause) {
      const special = cause instanceof ApiError ? (texts[cause.code] ?? texts[cause.status]) : null;
      setError(special ?? errorKey(cause));
    }
    running.current = false;
    setBusy(false);
  }

  return { busy, error, setError, run };
}
