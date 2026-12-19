import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { QuoteCheckResponse, QuoteResult } from "../api/types";
import i18n from "../i18n";
import { QuoteChecker } from "./QuoteChecker";

const QUOTE = "कर्मण्येवाधिकारस्ते मा फलेषु सदा";
const edition = { code: "BG-GP", title: "Gita Press", year: 1923 };

const result: QuoteResult = {
  ref: "BG 2.47",
  match_kind: "chars",
  score: 96,
  nameboard: {
    dev: "भगवद्गीता २.४७",
    iast: "Bhagavad Gītā 2.47",
    en: "Bhagavad Gita 2.47",
    hi: "भगवद्गीता २.४७",
  },
  edition,
  padas: ["कर्मण्येवाधिकारस्ते", "मा फलेषु कदाचन"],
  comparison: [
    {
      pada_index: 0,
      stored: [{ text: "कर्मण्येवाधिकारस्ते", same: true }],
      user: [{ text: "कर्मण्येवाधिकारस्ते", same: true }],
    },
  ],
  translation: { text: "Your right is to the work only.", translator: "E. Arnold", language: "en" },
  credits: { edition: "Gita Press", translator: "E. Arnold", approver: "A. Reviewer", version: 1 },
  page_image_url: null,
};

const found: QuoteCheckResponse = {
  verdict: "found",
  input_script: "devanagari",
  editions_searched: [edition],
  results: [result],
  input_too_short: false,
};

const notFound: QuoteCheckResponse = { ...found, verdict: "not_found", results: [] };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubFetch(answer: () => Promise<Response>) {
  const fetchMock = vi.fn((_url: string, _init?: RequestInit) => answer());
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function sentBody(fetchMock: ReturnType<typeof stubFetch>, call = 0) {
  return JSON.parse(String(fetchMock.mock.calls[call][1]?.body));
}

const input = () => screen.getByRole("textbox", { name: "Paste or type a quote" });
const check = () => screen.getByRole("button", { name: "Check" });

async function submit(text = QUOTE) {
  fireEvent.change(input(), { target: { value: text } });
  await userEvent.click(check());
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

describe("QuoteChecker", () => {
  it("submits and shows found result", async () => {
    const fetchMock = stubFetch(async () => json(found));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByRole("heading", { name: "Found in Gita Press" })).toBeInTheDocument();
    expect(screen.getByText("Bhagavad Gītā 2.47")).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("Your right is to the work only.")).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/quote/check");
    expect(sentBody(fetchMock)).toEqual({ text: QUOTE, ui_language: "en", consent: false });
  });

  it("sends consent only when ticked", async () => {
    const fetchMock = stubFetch(async () => json(found));
    render(<QuoteChecker />);
    const consent = screen.getByRole("checkbox", { name: "Help improve this tool" });
    expect(consent).not.toBeChecked();
    await submit();
    expect(sentBody(fetchMock).consent).toBe(false);
    await userEvent.click(consent);
    await userEvent.click(check());
    expect(sentBody(fetchMock, 1).consent).toBe(true);
  });

  it("shows rate limit message on 429", async () => {
    stubFetch(async () => json({ error: { code: "rate_limited", message: "x" } }, 429));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Please wait one minute, then try again.",
    );
    expect(input()).toHaveValue(QUOTE);
  });

  it("shows a network message and keeps the text", async () => {
    stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "We could not connect. Check your connection, then try again.",
    );
    expect(input()).toHaveValue(QUOTE);
  });

  it("shows a server message for a 500", async () => {
    stubFetch(async () => json({}, 500));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The check did not finish. Try again.",
    );
  });

  it("blocks empty input", () => {
    render(<QuoteChecker />);
    expect(check()).toBeDisabled();
    fireEvent.change(input(), { target: { value: "  \n " } });
    expect(check()).toBeDisabled();
    fireEvent.change(input(), { target: { value: "a" } });
    expect(check()).toBeEnabled();
  });

  it("counts characters and blocks more than 1000", () => {
    render(<QuoteChecker />);
    // Each of these characters uses two UTF-16 units. The server counts one.
    fireEvent.change(input(), { target: { value: "𑌕".repeat(1000) } });
    expect(screen.getByText("1000 / 1000")).toBeInTheDocument();
    expect(check()).toBeEnabled();
    fireEvent.change(input(), { target: { value: "a".repeat(1001) } });
    expect(screen.getByText("1001 / 1000")).toBeInTheDocument();
    expect(screen.getByText("Use 1000 characters or fewer.")).toBeInTheDocument();
    expect(check()).toBeDisabled();
  });

  it("asks for a longer text and does not show a miss", async () => {
    stubFetch(async () => json({ ...notFound, input_too_short: true }));
    render(<QuoteChecker />);
    await submit("om");
    expect(
      await screen.findByText("Type a longer part of the verse to check it."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/not f(ind|ound)/i)).not.toBeInTheDocument();
  });

  it("shows the editions searched for a miss", async () => {
    stubFetch(async () => json(notFound));
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByRole("heading", { name: "Not found in editions searched" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("listitem")).toHaveTextContent("Gita Press");
  });

  it("shows the stored verse when there is no comparison", async () => {
    stubFetch(async () => json({ ...found, results: [{ ...result, comparison: [] }] }));
    render(<QuoteChecker />);
    await submit("BG 2.47");
    const pada = await screen.findByText("मा फलेषु कदाचन");
    expect(pada.closest("[lang]")).toHaveAttribute("lang", "sa");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows Not stated when there is no translation", async () => {
    stubFetch(async () => json({ ...found, results: [{ ...result, translation: null }] }));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByText("Not stated")).toBeInTheDocument();
  });

  it("shows one block for each close match and names each edition once", async () => {
    const second = {
      ...result,
      ref: "BG 2.48",
      edition: { code: "B", title: "Second Edition", year: null },
    };
    const third = { ...result, ref: "BG 2.49" };
    stubFetch(async () =>
      json({ ...found, verdict: "close_match", results: [result, second, third] }),
    );
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByRole("heading", { name: "Close match in Gita Press and Second Edition" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(3);
  });

  it("makes the citation and omits a missing year or translator", async () => {
    const noYear = { ...result, ref: "BG 2.48", edition: { ...edition, year: null } };
    const noTranslator = {
      ...result,
      ref: "BG 2.49",
      credits: { ...result.credits, translator: "Not stated" },
    };
    stubFetch(async () => json({ ...found, results: [result, noYear, noTranslator] }));
    render(<QuoteChecker />);
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    fireEvent.change(input(), { target: { value: QUOTE } });
    await user.click(check());
    const buttons = await screen.findAllByRole("button", { name: "Copy citation" });
    await user.click(buttons[0]);
    await user.click(buttons[1]);
    await user.click(buttons[2]);
    expect(writeText.mock.calls).toEqual([
      ["BG 2.47, Gita Press, 1923. E. Arnold."],
      ["BG 2.48, Gita Press. E. Arnold."],
      ["BG 2.49, Gita Press, 1923."],
    ]);
  });

  it("ignores an old response after a new submit", async () => {
    const answers: ((response: Response) => void)[] = [];
    const fetchMock = stubFetch(() => new Promise((resolve) => answers.push(resolve)));
    render(<QuoteChecker />);
    await submit("first quote");
    fireEvent.change(input(), { target: { value: "second quote" } });
    await userEvent.click(screen.getByRole("button", { name: "Checking…" }));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await act(async () => answers[1](json(notFound)));
    await act(async () => answers[0](json(found)));
    expect(screen.getByRole("heading", { name: "Not found in editions searched" })).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("does not send the same check twice while it waits", async () => {
    const fetchMock = stubFetch(() => new Promise(() => {}));
    render(<QuoteChecker />);
    await submit();
    await userEvent.click(screen.getByRole("button", { name: "Checking…" }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("announces the result in a live region that is always there", async () => {
    stubFetch(async () => json(found));
    render(<QuoteChecker />);
    const live = screen.getByRole("status");
    expect(live).toBeEmptyDOMElement();
    await submit();
    await screen.findByRole("article");
    expect(live).toHaveTextContent("The result is ready: Found. Verses: 1.");
  });

  it("shows the server message for a 200 that is not JSON", async () => {
    stubFetch(async () => new Response("<html>", { status: 200 }));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The check did not finish. Try again.",
    );
  });

  it("aborts the request when the page closes", async () => {
    const fetchMock = stubFetch(() => new Promise(() => {}));
    const { unmount } = render(<QuoteChecker />);
    await submit();
    const signal = fetchMock.mock.calls[0][1]?.signal;
    expect(signal?.aborted).toBe(false);
    unmount();
    expect(signal?.aborted).toBe(true);
  });

  it("sets the title and the description in the page language", async () => {
    await i18n.changeLanguage("hi");
    render(<QuoteChecker />);
    expect(document.title).toBe("उद्धरण जाँच | Jnana Graph");
    expect(document.querySelector('meta[name="description"]')).toHaveAttribute(
      "content",
      expect.stringContaining("उद्धरण"),
    );
  });
});
