import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import {
  errorAnswer,
  heading,
  ME,
  renderAt,
  sentJson,
  stubApi,
  type Answer,
} from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

const PATH = "/staff/pages/pg1/text";
const PAGE = "/api/v1/pages/pg1";
const TEXT = `${PAGE}/text`;
const OCR = `${PAGE}/ocr`;
const DIFF = `${PAGE}/diff`;
const PUT = `PUT ${TEXT}`;

const run = (text: string) => ({ text, lines: [] });
const RUNS = {
  page_id: "pg1",
  status: "done",
  error: null,
  a: run("कर्म ते\nमा फलेषु"),
  b: run("कर्म मे\nमा फलेषु"),
};
const same = (text: string) => [{ text, same: true }];
const ROWS = {
  page_id: "pg1",
  agreement: 0.9,
  rows: [
    {
      line_a: "कर्म ते",
      line_b: "कर्म मे",
      box: [10, 20, 300, 40],
      spans_a: [{ text: "कर्म ", same: true }, { text: "ते", same: false }],
      spans_b: [{ text: "कर्म ", same: true }, { text: "मे", same: false }],
    },
    {
      line_a: "मा फलेषु",
      line_b: "मा फलेषु",
      box: [10, 70, 300, 40],
      spans_a: same("मा फलेषु"),
      spans_b: same("मा फलेषु"),
    },
  ],
};

const version = (n: number, status: string, text: string, changes: object = {}) => ({
  id: `v${n}`,
  item_id: "item",
  page_id: "pg1",
  version: n,
  text,
  origin: "edited",
  status,
  created_by: "other",
  created_at: `2026-11-0${n}T10:00:00Z`,
  reason: null,
  ...changes,
});

function open(answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: { body: ME },
    [PAGE]: {
      body: { id: "pg1", number: 3, file_name: "book.pdf", text_layer: null, has_clean_image: true },
    },
    [TEXT]: { body: [] },
    [OCR]: { body: RUNS },
    [DIFF]: { body: ROWS },
    ...answers,
  });
  return { api, router: renderAt(PATH) };
}

const editor = () => screen.findByRole("textbox", { name: "Page text" });
// The router changes before React draws the page. Wait until the editor is not there.
const editorGone = () =>
  waitFor(() => expect(screen.queryByRole("textbox", { name: "Page text" })).toBeNull());
const save = () => userEvent.click(screen.getByRole("button", { name: "Save the text" }));
const row = async (n: number) => screen.findByRole("listitem", { name: `Line ${n}` });

describe("PageTextPage", () => {
  it("shows the page image, the lines, and result A in the editor", async () => {
    open();
    await heading("Page 3 of book.pdf");
    expect(await editor()).toHaveValue("कर्म ते\nमा फलेषु");
    expect(screen.getByRole("img", { name: "Image of page 3" })).toHaveAttribute(
      "src",
      "/api/v1/pages/pg1/image?variant=clean",
    );
    expect(await row(2)).toBeInTheDocument();
  });

  it("marks differences without colour only", async () => {
    open();
    const first = await row(1);
    const marks = [...first.querySelectorAll("mark.diff")];
    expect(marks.map((mark) => mark.firstChild?.textContent)).toEqual(["ते", "मे"]);
    for (const mark of marks) expect(mark).toHaveTextContent("(different)");
    expect((await row(2)).querySelector("mark")).toBeNull();
  });

  it("shows the crop of each line after the image loads", async () => {
    open();
    await row(1);
    const image = screen.getByRole("img", { name: "Image of page 3" });
    Object.defineProperty(image, "naturalWidth", { value: 1000 });
    Object.defineProperty(image, "naturalHeight", { value: 1500 });
    fireEvent.load(image);
    const crop = screen.getByRole("img", { name: "Image of line 1" });
    expect(crop).toHaveAttribute("viewBox", "10 20 300 40");
  });

  it("changes the zoom of the image", async () => {
    open();
    await row(1);
    const image = screen.getByRole("img", { name: "Image of page 3" });
    expect(image).toHaveStyle({ width: "100%" });
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(image).toHaveStyle({ width: "150%" });
    await userEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.getByRole("button", { name: "Zoom out" })).toBeDisabled();
  });

  it("use A copies the line", async () => {
    open();
    const text = await editor();
    await userEvent.clear(text);
    await userEvent.type(text, "पहली");
    await userEvent.click(within(await row(1)).getByRole("button", { name: "Use A for line 1" }));
    expect(text).toHaveValue("पहली\nकर्म ते");
  });

  it("use B changes the line of result A to result B", async () => {
    open();
    const text = await editor();
    await userEvent.click(within(await row(1)).getByRole("button", { name: "Use B for line 1" }));
    expect(text).toHaveValue("कर्म मे\nमा फलेषु");
    // The line is in the text now, so a second click does not add it again.
    await userEvent.click(screen.getByRole("button", { name: "Use B for line 1" }));
    expect(text).toHaveValue("कर्म मे\nमा फलेषु");
  });

  const speaker = "अर्जुन उवाच";
  const wrong = "अर्जुन उबाच";
  const line = (a: string, b: string) => ({
    line_a: a,
    line_b: b,
    box: [0, 0, 10, 10],
    spans_a: same(a),
    spans_b: same(b),
  });
  const repeated = (editorText: string) => ({
    [OCR]: { body: { ...RUNS, a: run(editorText), b: run("x") } },
    [DIFF]: {
      body: { ...ROWS, rows: [line(speaker, speaker), line("क", "क"), line(wrong, speaker)] },
    },
  });

  it("use B corrects a line that is also in a different place", async () => {
    open(repeated(`${speaker}\nक\n${wrong}`));
    const text = await editor();
    await userEvent.click(within(await row(3)).getByRole("button", { name: "Use B for line 3" }));
    expect(text).toHaveValue(`${speaker}\nक\n${speaker}`);
    await userEvent.click(screen.getByRole("button", { name: "Use B for line 3" }));
    expect(text).toHaveValue(`${speaker}\nक\n${speaker}`);
  });

  it("use B adds a repeated line that the text does not have", async () => {
    open(repeated(`${speaker}\nक`));
    const text = await editor();
    await userEvent.click(within(await row(3)).getByRole("button", { name: "Use B for line 3" }));
    expect(text).toHaveValue(`${speaker}\nक\n${speaker}`);
  });

  const oneReading = (b: string) => ({
    line_a: null,
    line_b: b,
    box: [0, 0, 10, 10],
    spans_a: [],
    spans_b: same(b),
  });
  const missing = (editorText: string, rows: object[]) => ({
    [OCR]: { body: { ...RUNS, a: run(editorText), b: run("x") } },
    [DIFF]: { body: { ...ROWS, rows } },
  });
  const twoClicks = async (number: number) => {
    const button = within(await row(number)).getByRole("button", {
      name: `Use B for line ${number}`,
    });
    await userEvent.click(button);
    await userEvent.click(button);
  };

  it("use B puts a line that the text does not have in its row order, one time", async () => {
    open(missing("क\nग", [line("क", "क"), oneReading("ख"), line("ग", "ग")]));
    const text = await editor();
    // The cursor is at the end of the text. That is not the place of the row.
    await userEvent.click(text);
    await twoClicks(2);
    expect(text).toHaveValue("क\nख\nग");
  });

  it("use B adds a line one time when a different row has the same reading", async () => {
    open(missing("क", [line("क", "क"), oneReading("ख"), oneReading("ख")]));
    const text = await editor();
    await twoClicks(3);
    expect(text).toHaveValue("क\nख");
    // The line comes again after the user removes it.
    await userEvent.clear(text);
    await userEvent.type(text, "क");
    await twoClicks(3);
    expect(text).toHaveValue("क\nख");
  });

  it.each([
    ["login", errorAnswer(401, "not_authenticated")],
    ["totp", errorAnswer(403, "totp_required")],
  ])("opens the %s page with unsaved text, and keeps the text", async (target, refused) => {
    const saved = version(1, "draft", "मेरा");
    const { api, router } = open({ [PUT]: [refused, { body: saved }] });
    const text = await editor();
    await userEvent.clear(text);
    await userEvent.type(text, "मेरा");
    await save();
    await waitFor(() => expect(router.state.location.pathname).toBe(`/staff/${target}`));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await editorGone();
    await router.navigate(PATH);
    expect(await editor()).toHaveValue("मेरा");
    expect(screen.getByText("The text that you did not save is in the editor again.")).toBeInTheDocument();
    await save();
    await screen.findByText("Version 1 is saved. It waits for a review.");
    expect(sentJson(api, PUT)).toMatchObject({ text: "मेरा", base_version: null });
  });

  it("logs out with unsaved text, and keeps the text for the same user", async () => {
    const { router } = open({ logout: {} });
    await userEvent.type(await editor(), " क");
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/staff/login"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await editorGone();
    await router.navigate(PATH);
    expect(await editor()).toHaveValue("कर्म ते\nमा फलेषु क");
  });

  it("saves with the base version and the origin of the text", async () => {
    const saved = version(1, "draft", "कर्म ते\nमा फलेषु", { origin: "ocr_a" });
    const { api } = open({ [PUT]: { body: saved } });
    await editor();
    await save();
    expect(await screen.findByText("Version 1 is saved. It waits for a review.")).toBeInTheDocument();
    expect(sentJson(api, PUT)).toEqual({
      text: "कर्म ते\nमा फलेषु",
      origin: "ocr_a",
      base_version: null,
      reason: null,
    });
    expect(screen.getByRole("list", { name: "Versions" })).toHaveTextContent("Version 1");
  });

  it("keeps my text on a version conflict", async () => {
    const first = version(1, "draft", "पुराना");
    const theirs = version(2, "draft", "दूसरे का पाठ");
    const { api } = open({
      // StrictMode sends the first request of a new component two times.
      [TEXT]: [{ body: [first] }, { body: [first] }, { body: [first, theirs] }],
      [PUT]: [errorAnswer(409, "stale_version"), { body: version(3, "draft", "पुराना मेरा") }],
    });
    const text = await editor();
    await userEvent.type(text, " मेरा");
    await save();
    const conflict = await screen.findByRole("region", { name: "Version 2 from a different person" });
    expect(conflict).toHaveTextContent("दूसरे का पाठ");
    expect(text).toHaveValue("पुराना मेरा");
    await save();
    await screen.findByText("Version 3 is saved. It waits for a review.");
    expect(sentJson(api, PUT)).toMatchObject({ base_version: 2, text: "पुराना मेरा" });
    expect(screen.queryByRole("region", { name: /from a different person/ })).toBeNull();
  });

  it("warns before leaving with unsaved text", async () => {
    const { router } = open();
    const text = await editor();
    const unload = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(unload()).toBe(false);
    await userEvent.type(text, " क");
    expect(unload()).toBe(true);
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    const warning = await screen.findByRole("alertdialog", { name: "The text is not saved" });
    await userEvent.click(within(warning).getByRole("button", { name: "Stay on this page" }));
    expect(router.state.location.pathname).toBe(PATH);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    await userEvent.click(await screen.findByRole("button", { name: "Leave without saving" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/staff/review"));
  });

  it("shows old versions as struck rows", async () => {
    const rows = [
      version(1, "replaced", "एक"),
      version(2, "rejected", "दो", { reason: "Second read." }),
      version(3, "approved", "तीन"),
      version(4, "draft", "चार"),
    ];
    open({ [TEXT]: { body: rows } });
    const list = await screen.findByRole("list", { name: "Versions" });
    const [four, three, two, one] = within(list).getAllByRole("listitem");
    expect(four.querySelector("s")).toBeNull();
    expect(three.querySelector("s")).toBeNull();
    expect(two.querySelector("s")).toHaveTextContent("दो");
    expect(two).toHaveTextContent("Rejected");
    expect(two).toHaveTextContent("Second read.");
    expect(one.querySelector("s")).toHaveTextContent("एक");
    expect(one).toHaveTextContent("Replaced by v2");
    expect(await editor()).toHaveValue("चार");
  });

  it("works without OCR results", async () => {
    const { api } = open({
      [PAGE]: {
        body: { id: "pg1", number: 3, file_name: "book.pdf", text_layer: "पाठ", has_clean_image: false },
      },
      [OCR]: { body: { page_id: "pg1", status: null, error: null, a: null, b: null } },
      [PUT]: { body: version(1, "draft", "पाठ", { origin: "etext" }) },
    });
    expect(await editor()).toHaveValue("पाठ");
    expect(screen.getByText("This page has no OCR results to compare.")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Image of page 3" })).toHaveAttribute(
      "src",
      "/api/v1/pages/pg1/image?variant=original",
    );
    expect(api.count(DIFF)).toBe(0);
    await save();
    await screen.findByText("Version 1 is saved. It waits for a review.");
    expect(sentJson(api, PUT)).toMatchObject({ origin: "etext" });
  });

  it("refuses a text that is too long before it sends it", async () => {
    const { api } = open();
    const text = await editor();
    fireEvent.change(text, { target: { value: "क".repeat(10001) } });
    await save();
    expect(screen.getByRole("alert")).toHaveTextContent("The maximum is 10000 characters.");
    expect(api.count(PUT)).toBe(0);
  });
});
