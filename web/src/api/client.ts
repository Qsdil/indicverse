export class ApiError extends Error {
  status: number;
  code: string;
  /** The full JSON of the answer. Some errors have more fields. */
  body: unknown;

  constructor(status: number, code: string, message: string, body?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

let csrfToken = "";

export function setCsrfToken(token: string): void {
  csrfToken = token;
}

/** Add the CSRF token to a request that changes data. */
function addCsrf(headers: Headers): void {
  if (csrfToken) headers.set("X-CSRF-Token", csrfToken);
}

/** Give the JSON of an answer, or throw its error. */
function readAnswer<T>(status: number, text: string): T {
  if (status === 204) return undefined as T;
  const ok = status >= 200 && status < 300;
  let body: unknown = null;
  try {
    body = JSON.parse(text);
  } catch {
    if (ok) throw new ApiError(status, "bad_response", "The response is not JSON.");
  }
  if (!ok) {
    const detail = (body as { error?: { code?: string; message?: string } } | null)?.error;
    throw new ApiError(
      status,
      detail?.code ?? "unknown_error",
      detail?.message || `Request failed (${status})`,
      body,
    );
  }
  return body as T;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method ?? "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD") addCsrf(headers);
  if (typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers, credentials: "include" });
  return readAnswer<T>(response.status, await response.text().catch(() => ""));
}

/**
 * Send a form with POST. `onProgress` gets the sent part, from 0 to 1. Fetch cannot give it.
 * The signal stops the upload, and the promise then fails with the reason of the signal.
 */
export function apiUpload<T>(
  path: string,
  body: FormData,
  onProgress: (part: number) => void,
  signal: AbortSignal,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const headers = new Headers();
    addCsrf(headers);
    const upload = new XMLHttpRequest();
    upload.open("POST", path);
    upload.withCredentials = true;
    headers.forEach((value, name) => upload.setRequestHeader(name, value));
    upload.upload.onprogress = ({ lengthComputable, loaded, total }) => {
      if (lengthComputable) onProgress(loaded / total);
    };
    upload.onload = () => {
      try {
        resolve(readAnswer<T>(upload.status, upload.responseText));
      } catch (error) {
        // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors -- readAnswer throws an ApiError. The caller gets it unchanged.
        reject(error);
      }
    };
    upload.onerror = () => reject(new TypeError("The upload did not connect."));
    signal.addEventListener("abort", () => {
      upload.abort();
      // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors -- The caller must get the abort reason unchanged.
      reject(signal.reason);
    });
    upload.send(body);
  });
}
