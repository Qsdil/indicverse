import { act, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { createMemoryRouter, RouterProvider, type InitialEntry } from "react-router";
import { vi } from "vitest";
import { routes } from "../routes";

export interface Answer {
  status?: number;
  body?: unknown;
  /** Hold the answer until this promise ends. */
  after?: Promise<void>;
}

export const ME = {
  id: "u1",
  email: "r@example.org",
  display_name: "Asha Rao",
  roles: [{ role: "reviewer", area: "mathematics" }],
  totp_enabled: true,
  totp_passed: true,
  csrf_token: "csrf-1",
};

export const NOT_LOGGED_IN: Answer = {
  status: 401,
  body: { error: { code: "not_authenticated", message: "You must log in." } },
};

export function errorAnswer(status: number, code: string): Answer {
  return { status, body: { error: { code, message: "x" } } };
}

/** The answer for a decision of a person who had a part in the text. */
export function refusal(reason: string): Answer {
  return { status: 403, body: { error: { code: "author_cannot_approve", message: "x" }, reason } };
}

/** The answer for data that the server refuses. `loc` tells the place, for example a step. */
export function refusedAt(code: string, ...loc: (string | number)[]): Answer {
  return { status: 422, body: { error: { code, message: "x" }, detail: [{ loc, msg: "x" }] } };
}

// These pages are the start pages. Their lists are empty if a test gives no answer.
const EMPTY_LISTS: Record<string, Answer> = {
  "/api/v1/sources": { body: [] },
  "/api/v1/editions": { body: [] },
  "/api/v1/review?status=open": { body: [] },
  "/api/v1/review/counts": { body: {} },
  // The staff bar reads the notices on each staff page.
  "/api/v1/notifications": { body: [] },
};

/**
 * Answer each API path. A list gives one answer for each call, and then repeats the last one.
 * A key such as "POST /api/v1/sources" answers one method only.
 */
export function stubApi(answers: Record<string, Answer | Answer[]>) {
  const calls: { path: string; init: RequestInit }[] = [];
  const left = new Map(Object.entries({ ...EMPTY_LISTS, ...answers }).map(([path, a]) => [path, [a].flat()]));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const short = url.replace("/api/v1/auth/", "");
      const withMethod = `${init.method ?? "GET"} ${short}`;
      const path = left.has(withMethod) ? withMethod : short;
      calls.push({ path, init });
      const queue = left.get(path);
      if (!queue) throw new TypeError(`No answer for ${url}`);
      const answer = queue.length > 1 ? queue.shift()! : queue[0];
      await answer.after;
      const { status = 200, body = { status: "ok" } } = answer;
      return new Response(JSON.stringify(body), { status });
    }),
  );
  return {
    count: (path: string) => calls.filter((call) => call.path === path).length,
    last: (path: string) => calls.filter((call) => call.path === path).at(-1)!.init,
  };
}

/** The JSON that the page sent in its last request to this path. */
export function sentJson(api: ReturnType<typeof stubApi>, path: string): unknown {
  return JSON.parse(api.last(path).body as string);
}

/** Give a session with these roles. A superadmin has no area. */
export const withRoles = (...roles: string[]): Answer => ({
  body: {
    ...ME,
    roles: roles.map((role) => ({ role, area: role === "superadmin" ? null : "mathematics" })),
  },
});

/** Make an answer that waits. The test releases it. */
export function held(answer: Answer) {
  let release = () => {};
  const after = new Promise<void>((resolve) => (release = resolve));
  return { answer: { ...answer, after }, release: () => act(async () => release()) };
}

/** Replace XMLHttpRequest. The test controls the progress and the answer of each upload. */
export function stubUpload() {
  class FakeRequest {
    method = "";
    url = "";
    status = 0;
    responseText = "";
    withCredentials = false;
    headers = new Headers();
    body: FormData | null = null;
    aborted = false;
    upload: { onprogress: ((event: object) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;

    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }
    setRequestHeader(name: string, value: string) {
      this.headers.set(name, value);
    }
    send(body: FormData) {
      this.body = body;
      uploads.push(this);
    }
    abort() {
      this.aborted = true;
    }
    progress(loaded: number, total: number) {
      act(() => this.upload.onprogress?.({ lengthComputable: true, loaded, total }));
    }
    async answer(status: number, body: unknown) {
      this.status = status;
      this.responseText = typeof body === "string" ? body : JSON.stringify(body);
      await act(async () => this.onload?.());
    }
    async fail() {
      await act(async () => this.onerror?.());
    }
  }
  const uploads: FakeRequest[] = [];
  vi.stubGlobal("XMLHttpRequest", FakeRequest);
  return uploads;
}

/** Show the real route table in StrictMode, as main.tsx does. */
export function renderAt(entry: InitialEntry) {
  const router = createMemoryRouter(routes, { initialEntries: [entry] });
  render(
    <StrictMode>
      <RouterProvider router={router} />
    </StrictMode>,
  );
  return router;
}

export const heading = (name: string) => screen.findByRole("heading", { level: 1, name });
