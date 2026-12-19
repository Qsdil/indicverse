import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiFetch, setCsrfToken } from "./client";

afterEach(() => vi.unstubAllGlobals());

function stubFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("apiFetch", () => {
  it("sends csrf header on post", async () => {
    const fetchMock = stubFetch(200, { ok: true });
    setCsrfToken("token-1");
    await apiFetch("/api/v1/x", { method: "POST", body: "{}" });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get("X-CSRF-Token")).toBe("token-1");
    expect(init.credentials).toBe("include");
  });

  it("does not send csrf header on get", async () => {
    const fetchMock = stubFetch(200, { ok: true });
    setCsrfToken("token-1");
    await apiFetch("/api/v1/x");
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get("X-CSRF-Token")).toBeNull();
  });

  it("throws ApiError with code", async () => {
    stubFetch(429, { error: { code: "rate_limited", message: "Too many requests." } });
    const error = await apiFetch("/api/v1/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 429,
      code: "rate_limited",
      message: "Too many requests.",
    });
  });

  it("leaves content type unset for a FormData body", async () => {
    const fetchMock = stubFetch(200, { ok: true });
    await apiFetch("/api/v1/x", { method: "POST", body: new FormData() });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).has("Content-Type")).toBe(false);
  });

  it("sets json content type for a string body", async () => {
    const fetchMock = stubFetch(200, { ok: true });
    await apiFetch("/api/v1/x", { method: "POST", body: "{}" });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
  });

  it("gives a message for an HTML 502", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>Bad</html>", { status: 502, statusText: "" })));
    const error = await apiFetch("/api/v1/x").catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 502, code: "unknown_error", message: "Request failed (502)" });
  });

  it("gives a message for a FastAPI 422 detail body", async () => {
    stubFetch(422, { detail: [{ loc: ["body", "text"], msg: "bad", type: "x" }] });
    const error = await apiFetch("/api/v1/x").catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 422, code: "unknown_error", message: "Request failed (422)" });
  });

  it("throws bad_response for a 200 that is not JSON", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>", { status: 200 })));
    const error = await apiFetch("/api/v1/x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 200, code: "bad_response" });
  });

  it("returns undefined for 204", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
    await expect(apiFetch("/api/v1/x", { method: "DELETE" })).resolves.toBeUndefined();
  });
});
