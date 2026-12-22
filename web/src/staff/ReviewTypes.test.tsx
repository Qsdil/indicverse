import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { ME, renderAt, stubApi, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const LIST = "/api/v1/review?status=open";
const COUNTS = "/api/v1/review/counts";

const base = (id: string, changes: object) => ({
  id,
  item_id: `i-${id}`,
  version: 1,
  area: "mathematics",
  risk: "normal",
  required_approvals: 1,
  status: "open",
  author_id: "author",
  created_at: "2026-12-01T10:00:00Z",
  approvals: [],
  issues: [],
  ...changes,
});

const PAGE_TEXT = base("r1", {
  item_type: "page_text",
  text: {
    ref: null,
    text: "पहली पंक्ति\nदूसरी पंक्ति",
    origin: "ocr_a",
    page_id: "pg1",
    page_number: 7,
    file_name: "book.pdf",
  },
});

const COMMENTARY = base("r2", {
  item_type: "commentary",
  text: {
    ref: "BG 2.47",
    commentator: "Shankara",
    school: "Advaita",
    language: "en",
    text: "The commentary text.",
    passage: null,
  },
});

const PASSAGE = base("r3", {
  item_type: "passage",
  text: { ref: "BG 2.48", padas: ["क ख"], text_dev: "क ख", iast: "ka kha" },
  issues: ["check_text"],
});

function open(items: object[], answers: Record<string, Answer | Answer[]> = {}, path = "/staff/review") {
  const api = stubApi({
    me: { body: ME },
    [LIST]: { body: items },
    "/api/v1/passages/i-r3/versions": { body: [] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}

const detail = (name: string) => screen.findByRole("region", { name });

describe("ReviewPage item types", () => {
  it("shows a page text with its file, page, and a link to the editor", async () => {
    open([PAGE_TEXT]);
    const panel = await detail("book.pdf, page 7");
    expect(within(panel).getByText(/दूसरी पंक्ति/)).toHaveAttribute("lang", "sa");
    expect(panel).toHaveTextContent("Page text");
    expect(
      within(panel).getByRole("link", { name: "Open the page text editor" }),
    ).toHaveAttribute("href", "/staff/pages/pg1/text");
  });

  it("shows a commentary with its commentator, school, language, and reference", async () => {
    open([COMMENTARY]);
    const panel = await detail("BG 2.47");
    expect(panel).toHaveTextContent("Commentary");
    expect(panel).toHaveTextContent("Shankara");
    expect(panel).toHaveTextContent("Advaita");
    expect(panel).toHaveTextContent("English");
    expect(within(panel).getByText("The commentary text.")).toHaveAttribute("lang", "en");
  });

  it("shows the import issues of a verse", async () => {
    open([PASSAGE]);
    const panel = await detail("BG 2.48");
    expect(panel).toHaveTextContent("Check the text: the verse can be cut");
  });

  it("shows a replaced item", async () => {
    const replaced = { ...PAGE_TEXT, status: "replaced" };
    open([], { "/api/v1/review?status=replaced": { body: [replaced] } }, "/staff/review?status=replaced");
    const panel = await detail("book.pdf, page 7");
    expect(panel).toHaveTextContent("Replaced");
    expect(within(panel).queryByRole("group", { name: "Decision" })).toBeNull();
  });
});

describe("ReviewPage type filter and pages", () => {
  const counts = { [COUNTS]: { body: { open: { passage: 3, page_text: 60 } } } };

  it("shows the number of open items for each type, and filters by type", async () => {
    const { api } = open([PASSAGE], {
      ...counts,
      [`${LIST}&item_type=page_text`]: { body: [PAGE_TEXT] },
    });
    const filter = await screen.findByRole("combobox", { name: "Type" });
    expect(await within(filter).findByRole("option", { name: "Page text (60)" })).toBeVisible();
    expect(within(filter).getByRole("option", { name: "All types (63)" })).toBeVisible();
    expect(within(filter).getByRole("option", { name: "Commentary (0)" })).toBeVisible();
    await userEvent.selectOptions(filter, "page_text");
    expect(await detail("book.pdf, page 7")).toBeInTheDocument();
    expect(api.count(`${LIST}&item_type=page_text`)).toBeGreaterThan(0);
  });

  it("moves between the pages of the list", async () => {
    const { router } = open([PASSAGE], { ...counts, [`${LIST}&offset=50`]: { body: [PAGE_TEXT] } });
    expect(await screen.findByText("Page 1 of 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await detail("book.pdf, page 7")).toBeInTheDocument();
    await waitFor(() => expect(router.state.location.search).toContain("offset=50"));
    expect(screen.getByText("Page 2 of 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  });

  it("shows no page controls for one page", async () => {
    open([PASSAGE], { [COUNTS]: { body: { open: { passage: 1 } } } });
    await detail("BG 2.48");
    expect(screen.queryByRole("button", { name: "Next page" })).toBeNull();
  });
});
