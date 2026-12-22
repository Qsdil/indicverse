import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { QuoteCheckResponse, QuotePart, QuoteResult } from "../api/types";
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
  page_images: [],
  page_numbers: [],
  is_part: false,
  typed_ref: null,
  matched_language: null,
};

const found: QuoteCheckResponse = {
  verdict: "found",
  input_script: "devanagari",
  editions_searched: [edition],
  results: [result],
  input_too_short: false,
  semantic_skipped: false,
  parts: [],
  compared_text: null,
};

const notFound: QuoteCheckResponse = { ...found, verdict: "not_found", results: [] };

const next: QuoteResult = {
  ...result,
  ref: "BG 2.48",
  nameboard: { ...result.nameboard, iast: "Bhagavad Gītā 2.48" },
};
const partOf = (text: string, part: Partial<QuotePart> = {}): QuotePart => ({
  text,
  verdict: "found",
  input_script: "devanagari",
  input_too_short: false,
  results: [result],
  compared_text: null,
  ...part,
});
const inParts = (verdict: QuoteCheckResponse["verdict"], parts: QuotePart[]) => ({
  ...found,
  verdict,
  results: [],
  parts,
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubFetch(answer: () => Promise<Response>) {
  const fetchMock = vi.fn((_url: string, _init?: RequestInit) => answer());
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function sentBody(fetchMock: ReturnType<typeof stubFetch>, call = 0) {
  return JSON.parse(fetchMock.mock.calls[call][1]?.body as string) as { consent: boolean };
}

// The copy button of each result also has a status region.
const pageStatus = () => screen.getAllByRole("status")[0];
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

  it("shows page link only with images", async () => {
    const pages = { page_images: ["/api/v1/public/page-images/a"], page_numbers: [12] };
    stubFetch(async () => json({ ...found, results: [{ ...result, ...pages }, next] }));
    render(<QuoteChecker />);
    await submit();
    const [withPages, without] = await screen.findAllByRole("article");
    expect(within(without).queryByRole("button", { name: "Show the page" })).not.toBeInTheDocument();
    const show = within(withPages).getByRole("button", { name: "Show the page" });
    expect(show).toHaveAttribute("aria-expanded", "false");
    // The browser loads the image only when the user asks for it.
    expect(screen.queryByRole("img", { name: /page/ })).not.toBeInTheDocument();
    await userEvent.click(show);
    expect(show).toHaveAttribute("aria-expanded", "true");
    const image = within(withPages).getByRole("img", { name: "BG 2.47, page 12" });
    expect(image).toHaveAttribute("src", "/api/v1/public/page-images/a");
    await userEvent.click(show);
    expect(screen.queryByRole("img", { name: "BG 2.47, page 12" })).not.toBeInTheDocument();
  });

  it("tells when a page image does not load", async () => {
    const pages = {
      page_images: ["/api/v1/public/page-images/a", "/api/v1/public/page-images/b"],
      page_numbers: [12, 13],
    };
    stubFetch(async () => json({ ...found, results: [{ ...result, ...pages }] }));
    render(<QuoteChecker />);
    await submit();
    const show = await screen.findByRole("button", { name: "Show the page" });
    await userEvent.click(show);
    fireEvent.error(screen.getByRole("img", { name: "BG 2.47, page 12" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The image of page 12 did not load. To try again, close the page and show it again.",
    );
    expect(screen.queryByRole("img", { name: "BG 2.47, page 12" })).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: "BG 2.47, page 13" })).toBeInTheDocument();
    // A second request can be correct.
    await userEvent.click(show);
    await userEvent.click(show);
    expect(screen.getByRole("img", { name: "BG 2.47, page 12" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the page link and the image text in Hindi", async () => {
    await i18n.changeLanguage("hi");
    const pages = { page_images: ["/api/v1/public/page-images/a"], page_numbers: [12] };
    stubFetch(async () => json({ ...found, results: [{ ...result, ...pages }] }));
    render(<QuoteChecker />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: QUOTE } });
    await userEvent.click(screen.getByRole("button", { name: "जाँचें" }));
    await userEvent.click(await screen.findByRole("button", { name: "पृष्ठ देखें" }));
    const image = screen.getByRole("img", { name: "BG 2.47, पृष्ठ 12" });
    fireEvent.error(image);
    expect(screen.getByRole("alert")).toHaveTextContent("पृष्ठ 12 का चित्र नहीं खुला।");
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

  it("shows a summary and one block for each part", async () => {
    const parts = [
      partOf("पहला भाग"),
      partOf("दूसरा भाग", { verdict: "close_match", results: [next] }),
      partOf("Good morning", { verdict: "not_found", input_script: "latin", results: [] }),
      partOf("न", { verdict: "not_found", input_too_short: true, results: [] }),
    ];
    stubFetch(async () => json(inParts("close_match", parts)));
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "Close match: some parts are different or not found",
      }),
    ).toBeInTheDocument();
    expect(pageStatus()).toHaveTextContent(
      "The result is ready: Close match. Parts: 4.",
    );
    const regions = screen.getAllByRole("region");
    const verdicts = regions.map((region) => within(region).getByRole("heading", { level: 3 }));
    expect(verdicts.map((heading) => heading.textContent)).toEqual([
      "Found in Gita Press",
      "Close match in Gita Press",
      "Not found in editions searched",
      "We cannot confirm this short text",
    ]);
    // The name has the heading, and not the detail text of a miss.
    regions.forEach((region, index) => {
      expect(region).toHaveAccessibleName(`Part ${index + 1} ${verdicts[index].textContent}`);
    });
    parts.forEach((part, index) => {
      expect(within(regions[index]).getByText(part.text)).toBeInTheDocument();
    });
    expect(within(regions[1]).getByText("Bhagavad Gītā 2.48")).toBeInTheDocument();
    // The list of editions shows one time.
    expect(screen.getAllByText("Gita Press (year: 1923)")).toHaveLength(1);
    expect(document.body.textContent).not.toMatch(/fake/i);
  });

  it("marks the language of each part text", async () => {
    const hindi = { text: "कर्म", translator: "A", language: "hi" };
    const parts = [
      partOf("a"),
      partOf("b", { input_script: "iast", results: [{ ...result, match_kind: "chars" }] }),
      partOf("c", {
        results: [{ ...result, match_kind: "translation", translation: hindi, matched_language: "hi" }],
      }),
      // The API tells the language of the matched translation. The UI translation can differ.
      partOf("g", {
        input_script: "latin",
        results: [
          {
            ...result,
            match_kind: "translation",
            translation: hindi,
            matched_language: "en",
          },
        ],
      }),
      partOf("h", {
        results: [{ ...result, match_kind: "translation", translation: hindi, matched_language: null }],
      }),
      partOf("d", { results: [{ ...result, match_kind: "semantic" }] }),
      partOf("e", { results: [{ ...result, match_kind: "reference" }] }),
      partOf("f", { verdict: "not_found", results: [] }),
    ];
    stubFetch(async () => json(inParts("close_match", parts)));
    render(<QuoteChecker />);
    await submit();
    await screen.findAllByRole("region");
    const langs = parts.map((part) => screen.getByText(part.text).getAttribute("lang"));
    expect(langs).toEqual(["sa", "sa-Latn", "hi", "en", null, null, null, null]);
  });

  it("keeps the headings in a correct sequence", async () => {
    const parts = [
      partOf("a", { verdict: "not_found", results: [] }),
      partOf("b"),
      partOf("c", { results: [{ ...next, comparison: [] }] }),
    ];
    stubFetch(async () => json(inParts("close_match", parts)));
    render(<QuoteChecker />);
    await submit();
    await screen.findAllByRole("region");
    const levels = screen.getAllByRole("heading").map((heading) => Number(heading.tagName[1]));
    expect(levels[0]).toBe(1);
    levels.slice(1).forEach((level, index) => expect(level - levels[index]).toBeLessThanOrEqual(1));
    expect(screen.getAllByRole("heading", { level: 2 })).toHaveLength(1);
  });

  it("shows a summary for parts that are all found", async () => {
    const speaker = partOf("श्रीभगवानुवाच", { results: [] });
    stubFetch(async () => json(inParts("found", [speaker, partOf("a")])));
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByRole("heading", { level: 2, name: "Found: each part of your text" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 3, name: "The speaker of the next verse" }),
    ).toBeInTheDocument();
  });

  it("explains a close match when each part is found", async () => {
    stubFetch(async () => json(inParts("close_match", [partOf("a"), partOf("b")])));
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "Close match: each part is found, but the parts are not together in the text",
      }),
    ).toBeInTheDocument();
  });

  it("lists the editions one time when no part is found", async () => {
    const miss = { verdict: "not_found", results: [] } satisfies Partial<QuotePart>;
    stubFetch(async () =>
      json(inParts("not_found", [partOf("a", miss), partOf("b", miss)])),
    );
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByRole("heading", { level: 2, name: "Not found in editions searched" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Gita Press (year: 1923)")).toHaveLength(1);
  });

  it("tells that a found quote is a part of the verse", async () => {
    stubFetch(async () => json({ ...found, results: [{ ...result, is_part: true }] }));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByText("Your quote is a part of this verse.")).toBeInTheDocument();
  });

  it("tells that a short exact part is not a sure result", async () => {
    const short = { ...result, is_part: true, score: 100 };
    stubFetch(async () => json({ ...found, verdict: "close_match", results: [short] }));
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByText("Your quote is too short for a sure result."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Your quote is a part of this verse.")).not.toBeInTheDocument();
  });

  it("tells that the typed reference is wrong", async () => {
    stubFetch(async () => json({ ...found, results: [{ ...result, typed_ref: "BG 12.5" }] }));
    render(<QuoteChecker />);
    await submit();
    expect(
      await screen.findByText("You typed BG 12.5. This verse is BG 2.47."),
    ).toBeInTheDocument();
  });

  it("shows no note when there is nothing to tell", async () => {
    stubFetch(async () => json(found));
    render(<QuoteChecker />);
    await submit();
    await screen.findByRole("article");
    expect(screen.queryByText(/You typed|a part of this|too short/)).not.toBeInTheDocument();
  });

  it("shows the parts and the notes in Hindi", async () => {
    await i18n.changeLanguage("hi");
    const parts = [
      partOf("a", { results: [{ ...result, is_part: true, typed_ref: "BG 12.5" }] }),
      partOf("b", { verdict: "not_found", input_too_short: true, results: [] }),
    ];
    stubFetch(async () => json(inParts("close_match", parts)));
    render(<QuoteChecker />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: QUOTE } });
    await userEvent.click(screen.getByRole("button", { name: "जाँचें" }));
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "मिलता-जुलता पाठ: कुछ भाग अलग हैं या नहीं मिले",
      }),
    ).toBeInTheDocument();
    expect(screen.getByText("आपका उद्धरण इस श्लोक का एक अंश है।")).toBeInTheDocument();
    expect(screen.getByText("आपने BG 12.5 लिखा है। यह श्लोक BG 2.47 है।")).toBeInTheDocument();
    expect(screen.getByText("हम इस छोटे पाठ की पुष्टि नहीं कर सकते")).toBeInTheDocument();
    expect(screen.getAllByRole("region")[1]).toHaveAccessibleName(
      "भाग 2 हम इस छोटे पाठ की पुष्टि नहीं कर सकते",
    );
    expect(pageStatus()).toHaveTextContent(
      "परिणाम तैयार है: मिलता-जुलता पाठ। भाग: 2।",
    );
  });
});

describe("QuoteChecker without the meaning search", () => {
  const en = "The search by meaning did not run, so this result can be incomplete.";
  const hi = "अर्थ के आधार पर खोज नहीं हो सकी, इसलिए यह परिणाम अधूरा हो सकता है।";

  it.each([
    ["a miss", notFound],
    ["a close match", { ...found, verdict: "close_match" as const }],
    ["a paste with parts", inParts("close_match", [partOf("a"), partOf("b", { verdict: "not_found", results: [] })])],
  ])("tells it one time for %s", async (_, response) => {
    stubFetch(async () => json({ ...response, semantic_skipped: true }));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByText(en)).toBeVisible();
    expect(pageStatus()).toHaveTextContent(en);
  });

  it("tells it in Hindi", async () => {
    await i18n.changeLanguage("hi");
    stubFetch(async () => json({ ...notFound, semantic_skipped: true }));
    render(<QuoteChecker />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: QUOTE } });
    await userEvent.click(screen.getByRole("button", { name: "जाँचें" }));
    expect(await screen.findByText(hi)).toBeVisible();
  });

  it("does not tell it after a complete search", async () => {
    stubFetch(async () => json(notFound));
    render(<QuoteChecker />);
    await submit();
    await screen.findByRole("heading", { name: "Not found in editions searched" });
    expect(screen.queryByText(/search by meaning/)).not.toBeInTheDocument();
  });
});

describe("QuoteChecker compared text and empty comparison", () => {
  it("tells which part of a mixed text was compared", async () => {
    stubFetch(async () => json({ ...found, compared_text: "कर्मण्येवाधिकारस्ते" }));
    render(<QuoteChecker />);
    await submit("Verse: कर्मण्येवाधिकारस्ते");
    const note = await screen.findByText(/The check used only this part of your text/);
    expect(note).toHaveTextContent("कर्मण्येवाधिकारस्ते");
    expect(within(note).getByText("कर्मण्येवाधिकारस्ते")).toHaveAttribute("lang", "sa");
  });

  it("shows no sentence when the whole text was compared", async () => {
    stubFetch(async () => json(found));
    render(<QuoteChecker />);
    await submit();
    await screen.findByRole("heading", { name: "Found in Gita Press" });
    expect(screen.queryByText(/The check used only this part/)).not.toBeInTheDocument();
  });

  it("marks the compared part as Sanskrit, also when the first result is a translation", async () => {
    const hindi = { text: "कर्म", translator: "A", language: "hi" };
    const first = { ...result, match_kind: "translation" as const, translation: hindi, matched_language: "hi" };
    stubFetch(async () =>
      json({ ...found, results: [first, result], compared_text: "कर्मण्येवाधिकारस्ते" }),
    );
    render(<QuoteChecker />);
    await submit("Verse: कर्मण्येवाधिकारस्ते");
    const note = await screen.findByText(/The check used only this part of your text/);
    expect(within(note).getByText("कर्मण्येवाधिकारस्ते")).toHaveAttribute("lang", "sa");
  });

  it("tells the compared part of one part of a paste", async () => {
    stubFetch(async () => json(inParts("found", [partOf("a b", { compared_text: "a" })])));
    render(<QuoteChecker />);
    await submit();
    expect(await screen.findByText(/The check used only this part/)).toHaveTextContent("a");
  });

  const empty: QuoteResult = { ...result, match_kind: "semantic", comparison: [] };
  const hollow = [{ pada_index: 0, stored: [], user: [] }];

  it.each([
    ["no rows", []],
    ["rows without text", hollow],
  ])("shows the stored verse and no comparison for a semantic result with %s", async (_, comparison) => {
    stubFetch(async () => json({ ...found, verdict: "close_match", results: [{ ...empty, comparison }] }));
    render(<QuoteChecker />);
    await submit();
    await screen.findByText("Bhagavad Gītā 2.47");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText("मा फलेषु कदाचन")).toBeInTheDocument();
  });
});
