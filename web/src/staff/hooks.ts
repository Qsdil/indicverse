import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import type { KnowledgeItem, PassageRef } from "../api/knowledge";
import { errorKey, hasCode, useStaffRequest } from "./session";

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

type Request = ReturnType<typeof useStaffRequest>;

/**
 * Read data with a function. A null key reads nothing. The function must be stable, for example a
 * function of the module.
 */
export function useRead<T>(
  key: string | null,
  read: (request: Request, key: string) => Promise<T>,
): Load<T> {
  const request = useStaffRequest();
  const [state, setState] = useState<{ key: string | null; data?: T; error?: unknown }>({ key });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (key === null) return;
    let active = true;
    read(request, key).then(
      (data) => {
        if (active) setState({ key, data });
      },
      (error: unknown) => {
        if (active) setState((old) => ({ key, data: old.key === key ? old.data : undefined, error }));
      },
    );
    return () => {
      active = false;
    };
  }, [key, attempt, request, read]);

  const reload = useCallback(() => {
    setState((old) => ({ ...old, error: undefined }));
    setAttempt((value) => value + 1);
  }, []);
  const update = useCallback((change: (data: T) => T) => {
    setState((old) => (old.data === undefined ? old : { ...old, data: change(old.data) }));
  }, []);

  // After a key change, the old data is for a different key.
  const current = state.key === key ? state : undefined;
  return { data: current?.data, error: current?.error, reload, update };
}

const readPath = <T>(request: Request, path: string) => request<T>(path);

/** Read one API path. A null path reads nothing. */
export function useLoad<T>(path: string | null): Load<T> {
  return useRead<T>(path, readPath);
}

// LIST_LIMIT of the knowledge items, the rule updates, and the bin in the backend.
const LIST_PART = 200;

async function readParts<T>(request: Request, path: string): Promise<T[]> {
  const found: T[] = [];
  for (;;) {
    const part = await request<T[]>(`${path}offset=${found.length}`);
    found.push(...part);
    if (part.length < LIST_PART) return found;
  }
}

/** Read all the parts of a list. The path ends with "?" or "&". */
export function useAll<T>(path: string): Load<T[]> {
  return useRead<T[]>(path, readParts);
}

/** Read all the parts of the knowledge list. An empty type reads each type. */
export function useKnowledge(type: string): Load<KnowledgeItem[]> {
  return useAll(`/api/v1/knowledge?${type ? `type=${type}&` : ""}`);
}

/** A verse for a staff user. The text is null if the verse does not exist now. */
export interface SourceVerse extends PassageRef {
  text: string | null;
  iast: string;
  status: string | null;
}

interface VerseVersion {
  ref: string;
  text_dev: string;
  iast: string;
  status: string;
}

function readVerses(request: Request, key: string): Promise<SourceVerse[]> {
  const ids = key ? key.split(" ") : [];
  return Promise.all(
    ids.map(async (item_id) => {
      const versions = await request<VerseVersion[]>(`/api/v1/passages/${item_id}/versions`).catch(
        (error: unknown) => {
          if (hasCode(error, "not_found")) return [];
          throw error;
        },
      );
      // The public uses the released version. Without one, the newest version is the best one.
      const shown = versions.find(({ status }) => status === "released") ?? versions.at(-1);
      return shown
        ? { item_id, ref: shown.ref, text: shown.text_dev, iast: shown.iast, status: shown.status }
        : { item_id, ref: item_id, text: null, iast: "", status: null };
    }),
  );
}

/** Read the verses of an item by their ids. Only staff can do this. */
export function useVerses(ids: string[]): Load<SourceVerse[]> {
  return useRead(ids.join(" "), readVerses);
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

/** A locked button loses the focus. Give it back after the lock, if no other element has it. */
export function useKeepFocus(locked: boolean): void {
  const last = useRef<Element | null>(null);
  useLayoutEffect(() => {
    if (locked) last.current = document.activeElement;
    else if (last.current instanceof HTMLElement) {
      if (document.activeElement === document.body) last.current.focus();
      last.current = null;
    }
  }, [locked]);
}

/** Give the verses of the data and the verses that the user adds. */
export function usePassages(first: () => string[]) {
  // A verse that the user selects later is in `added`, so the ids do not change with each line.
  const [ids, setIds] = useState(first);
  const verses = useVerses(ids);
  const [added, setAdded] = useState<PassageRef[]>([]);
  const known = verses.data ?? ids.map((item_id) => ({ item_id, ref: item_id }));
  const passages: PassageRef[] = [
    ...added,
    ...known.filter(({ item_id }) => !added.some((other) => other.item_id === item_id)),
  ];
  const add = (passage: PassageRef) =>
    setAdded((old) => [...old.filter(({ item_id }) => item_id !== passage.item_id), passage]);
  const addIds = (more: string[]) => setIds((old) => [...new Set([...old, ...more])]);
  return { verses, passages, add, addIds };
}

/**
 * Keep an entry of the user in the tab. It stays after an error, a click on a link, and a new
 * login. `clear` removes it after the server has the entry.
 */
export function useStored<T>(key: string, first: () => T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const kept = sessionStorage.getItem(key);
      if (kept !== null) return JSON.parse(kept) as T;
    } catch {
      // Storage is blocked.
    }
    return first();
  });
  const set = (next: T) => {
    setValue(next);
    try {
      sessionStorage.setItem(key, JSON.stringify(next));
    } catch {
      // Storage is blocked. The entry stays only on this page.
    }
  };
  const clear = () => {
    try {
      sessionStorage.removeItem(key);
    } catch {
      // Storage is blocked.
    }
  };
  return [value, set, clear] as const;
}
