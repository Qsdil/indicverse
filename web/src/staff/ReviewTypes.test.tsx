import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { ruleData } from "./forge-test-data";
import { errorAnswer, heading, held, ME, NOT_LOGGED_IN, renderAt, sentJson, stubApi, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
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
  can_decide: true,
  cannot_decide_reason: null,
  created_at: "2026-12-01T10:00:00Z",
  approvals: [],
  issues: [],
  judgement_needed: false,
  judgement_item_id: null,
  judgements: [],
  sources: [],
  no_source: false,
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
    const replaced = { ...PAGE_TEXT, status: "replaced", can_decide: false, cannot_decide_reason: "not_open" };
    open([], { "/api/v1/review?status=replaced": { body: [replaced] } }, "/staff/review?status=replaced");
    const panel = await detail("book.pdf, page 7");
    expect(panel).toHaveTextContent("Replaced");
    expect(within(panel).queryByRole("group", { name: "Decision" })).toBeNull();
  });
});

const VERSE = { item_id: "p1", ref: "BG 2.47", text_dev: "कर्मण्येवाधिकारस्ते", iast: "karma", version: 1, status: "released", edition_code: "BG-1" };
const NODE_TEXT = { ref: "RULE-0001", type: "rule", label: "Work and its fruit", text: "Work and its fruit", data: ruleData(), passage: null };
const JUDGEMENT = { approver_id: "u1", role: "reviewer", text: "Act without a claim.", at: "2026-12-02T10:00:00Z" };
/** The item after the judgement of the user. */
const NODE = base("r4", {
  item_type: "node", risk: "high", required_approvals: 2, text: NODE_TEXT, sources: [VERSE], judgements: [JUDGEMENT],
});
const NO_TEXT = { ref: "RULE-0001", type: "rule", label: null, text: null, data: null, passage: null };
const HIDDEN = { ...NODE, text: NO_TEXT, judgement_needed: true, judgement_item_id: "r4", judgements: [] };
const LINK_TEXT = {
  ref: null, type: "contradicts", text: "RULE-0001 contradicts RULE-0002", weight: 0.5, passage: null,
  from_item_id: "n1", to_item_id: "n2", evidence_passage_id: "p1", origin_source: "Not stated", origin_version: "Not stated",
};
const NO_LINK_TEXT = { ...Object.fromEntries(Object.keys(LINK_TEXT).map((name) => [name, null])), evidence_passage_id: "p1" };

describe("ReviewPage high risk", () => {
  const JUDGE = "/api/v1/review/r4/judgement";
  const DECIDE = "/api/v1/review/r4/decision";
  const FIELD = { name: "Your judgement of the verses" };
  const RECORD = { name: "Record the judgement and show the text" };

  it("high risk hides ai text before judgement", async () => {
    const { api } = open([HIDDEN], { [JUDGE]: { body: NODE } });
    const panel = await detail("RULE-0001");
    expect(within(panel).getByText("कर्मण्येवाधिकारस्ते")).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Approve" })).toBeNull();
    // The keys must not decide on a hidden text.
    await userEvent.keyboard("aarr");
    expect(api.count(DECIDE)).toBe(0);
    await userEvent.type(within(panel).getByRole("textbox", FIELD), "Act without a claim.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    expect(await within(panel).findByText("Do the next task.")).toBeInTheDocument();
    expect(sentJson(api, JUDGE)).toEqual({ judgement: "Act without a claim." });
    expect(api.count(DECIDE)).toBe(0);
    expect(within(panel).getByRole("button", { name: /Approve/ })).toBeInTheDocument();
    expect(within(panel).getByText("TEXT BG 2.47")).toBeInTheDocument();
    expect(screen.getByText("RULE-0001: the judgement is saved.")).toBeInTheDocument();
    // The text of the judgement does not go into the note of the decision.
    expect(within(panel).getByRole("textbox", { name: "Note (optional)" })).toHaveValue("");
    expect(within(panel).getByRole("list", { name: "Judgements of the verses" })).toHaveTextContent("Act without a claim.");
  });

  it.each([
    ["study_starter", "You started this study run.", 0],
    ["already_decided", "You already approved or rejected this item.", 1],
  ])("asks for a judgement only if the server accepts it: %s", async (reason, text, fields) => {
    open([{ ...HIDDEN, can_decide: false, cannot_decide_reason: reason }]);
    const panel = await detail("RULE-0001");
    expect(within(panel).getByText("कर्मण्येवाधिकारस्ते")).toBeInTheDocument();
    expect(panel).toHaveTextContent(text);
    expect(within(panel).queryAllByRole("textbox", FIELD)).toHaveLength(fields);
    expect(within(panel).queryByRole("button", { name: /Approve/ })).toBeNull();
  });

  it("reads the verses from the item, without more requests", async () => {
    const { api } = open([HIDDEN]);
    await detail("RULE-0001");
    expect(api.count("/api/v1/passages/p1/versions")).toBe(0);
  });

  it("does not record an empty judgement", async () => {
    const { api } = open([HIDDEN]);
    const panel = await detail("RULE-0001");
    await userEvent.click(await within(panel).findByRole("button", RECORD));
    expect(await within(panel).findByText("Write your judgement first.")).toBeInTheDocument();
    expect(api.count(JUDGE)).toBe(0);
  });

  it("does not show the text if the server did not store the judgement", async () => {
    open([HIDDEN], { [JUDGE]: errorAnswer(500, "server") });
    const panel = await detail("RULE-0001");
    await userEvent.type(within(panel).getByRole("textbox", FIELD), "Act.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    expect(await within(panel).findByRole("alert")).toBeInTheDocument();
    expect(within(panel).getByRole("textbox", FIELD)).toHaveValue("Act.");
    expect(within(panel).queryByRole("button", { name: /Approve/ })).toBeNull();
  });

  it("keeps the text of a second judgement as a note", async () => {
    open([HIDDEN], { [JUDGE]: errorAnswer(409, "already_judged"), "/api/v1/review/r4": { body: NODE } });
    const panel = await detail("RULE-0001");
    await userEvent.type(within(panel).getByRole("textbox", FIELD), "A second text.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    expect(await within(panel).findByRole("textbox", { name: "Note (optional)" })).toHaveValue("A second text.");
    expect(within(panel).getByRole("alert")).toHaveTextContent("You recorded a judgement before. It cannot change. Your new text is in the note.");
  });

  it("hides the text again if the server needs a judgement before a decision", async () => {
    const { api } = open([{ ...NODE, judgements: [] }], {
      [DECIDE]: errorAnswer(409, "judgement_required"),
      "/api/v1/review/r4": { body: HIDDEN },
    });
    const panel = await detail("RULE-0001");
    await userEvent.type(within(panel).getByRole("textbox"), "My note.");
    await userEvent.click(within(panel).getByRole("button", { name: /Approve/ }));
    expect(await within(panel).findByRole("textbox", FIELD)).toHaveValue("My note.");
    expect(panel).not.toHaveTextContent("Do the next task.");
    expect(within(panel).getByRole("alert")).toHaveTextContent("Read the verses, and record your judgement first.");
    expect(api.count(DECIDE)).toBe(1);
  });

  it("tells clearly that no source verse is there, and permits a judgement", async () => {
    const none = { ...NODE, sources: [], no_source: true, judgements: [] };
    const added = { approver_id: "u1", role: "reviewer", decision: "add_detail", note: "No source.", at: JUDGEMENT.at };
    const { api } = open([none], { [DECIDE]: { body: { ...none, approvals: [added] } } });
    const panel = await detail("RULE-0001");
    expect(within(panel).getByText(/The page has no source verse to show/)).toBeInTheDocument();
    expect(panel).not.toHaveTextContent("Read the verses first");
    expect(panel).not.toHaveTextContent("Do the next task.");
    await userEvent.type(within(panel).getByRole("textbox", FIELD), "No source.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    // The server refuses a judgement of an item with no source. A detail keeps the text.
    expect(await within(panel).findByText("Do the next task.")).toBeInTheDocument();
    expect(sentJson(api, DECIDE)).toEqual({ decision: "add_detail", note: "No source." });
    expect(api.count(JUDGE)).toBe(0);
  });

  it.each([
    ["rule", { ...NODE, sources: [], no_source: true, judgements: [] }, "RULE-0001", "Do the next task."],
    ["link", base("r7", { item_type: "link", risk: "high", no_source: true, text: { ...LINK_TEXT, evidence_passage_id: null } }), "Link i-r7", "Weight: 0.5"],
  ])("needs a judgement also for a %s with no source verse", async (_type, item, name, text) => {
    open([item]);
    const panel = await detail(name);
    expect(within(panel).getByText("This item has no source verse.")).toBeInTheDocument();
    expect(within(panel).getByRole("textbox", FIELD)).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(text);
    expect(within(panel).queryByRole("button", { name: /Approve/ })).toBeNull();
  });

  it("locks the judgement and the note during the request, so that no text is lost", async () => {
    const [first, second] = [held({ body: NODE }), held(errorAnswer(500, "server"))];
    open([HIDDEN], { [JUDGE]: first.answer, [DECIDE]: second.answer });
    const panel = await detail("RULE-0001");
    const judgement = within(panel).getByRole("textbox", FIELD);
    await userEvent.type(judgement, "Act.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    expect(judgement).toHaveAttribute("readonly");
    await first.release();
    const note = await within(panel).findByRole("textbox", { name: "Note (optional)" });
    expect(note).not.toHaveAttribute("readonly");
    await userEvent.click(within(panel).getByRole("button", { name: /Approve/ }));
    expect(note).toHaveAttribute("readonly");
    await second.release();
    await waitFor(() => expect(note).not.toHaveAttribute("readonly"));
  });

  it("sends the judgement of an older draft to the item that takes it", async () => {
    const old = { ...HIDDEN, id: "r3", status: "replaced", can_decide: false, cannot_decide_reason: "not_open" };
    const path = "/staff/review?status=replaced";
    const { api } = open([], {
      "/api/v1/review?status=replaced": { body: [old] },
      [JUDGE]: { body: NODE },
      "/api/v1/review/r3": { body: { ...old, text: NODE_TEXT, judgement_needed: false, judgement_item_id: null } },
    }, path);
    const panel = await detail("RULE-0001");
    await userEvent.type(within(panel).getByRole("textbox", FIELD), "Act.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    expect(await within(panel).findByText("Do the next task.")).toBeInTheDocument();
    expect(sentJson(api, JUDGE)).toEqual({ judgement: "Act." });
  });

  it("keeps the judgement when the session ends", async () => {
    const { router } = open([HIDDEN], { [JUDGE]: NOT_LOGGED_IN });
    const panel = await detail("RULE-0001");
    await userEvent.type(within(panel).getByRole("textbox", FIELD), "Act.");
    await userEvent.click(within(panel).getByRole("button", RECORD));
    await heading("Staff log in");
    await act(() => router.navigate("/staff/review"));
    expect(within(await detail("RULE-0001")).getByRole("textbox", FIELD)).toHaveValue("Act.");
  });

  it("shows the text to a reviewer who recorded a judgement before", async () => {
    open([NODE]);
    expect(await within(await detail("RULE-0001")).findByText("Do the next task.")).toBeInTheDocument();
  });

  it("shows a link that waits for a judgement only with its verse", async () => {
    open([base("r6", { item_type: "link", risk: "high", text: NO_LINK_TEXT, sources: [VERSE], judgement_needed: true, judgement_item_id: "r6" })]);
    const panel = await detail("Link i-r6");
    expect(within(panel).getByText("कर्मण्येवाधिकारस्ते")).toBeInTheDocument();
    expect(within(panel).getByRole("textbox", FIELD)).toBeInTheDocument();
  });

  it("shows a link with its two ends and its evidence", async () => {
    open([base("r5", { item_type: "link", text: LINK_TEXT, sources: [VERSE] })]);
    const panel = await detail("RULE-0001 contradicts RULE-0002");
    expect(await within(panel).findByText("कर्मण्येवाधिकारस्ते")).toBeInTheDocument();
    expect(panel).toHaveTextContent("Weight: 0.5");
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

  it("counts the items of the selected state, with the knowledge types", async () => {
    const body = { open: { passage: 3, node: 2 }, approved: { passage: 7, link: 4 } };
    open([PASSAGE], { [COUNTS]: { body }, "/api/v1/review?status=approved": { body: [] } });
    const filter = await screen.findByRole("combobox", { name: "Type" });
    expect(await within(filter).findByRole("option", { name: "Knowledge item (2)" })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Show" }), "approved");
    expect(await within(filter).findByRole("option", { name: "Verse (7)" })).toBeInTheDocument();
    expect(within(filter).getByRole("option", { name: "Link (4)" })).toBeInTheDocument();
    expect(within(filter).getByRole("option", { name: "All types (11)" })).toBeInTheDocument();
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
