import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import {
  errorAnswer,
  ME,
  renderAt,
  sentJson,
  stubApi,
  withRoles,
  type Answer,
} from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const FILES = "/api/v1/files?edition=e1";
const PARSE = "/api/v1/files/f1/parse";

const file = (id: string, changes: object = {}) => ({
  id,
  file_name: `${id}.txt`,
  kind: "etext",
  page_count: null,
  intake_status: "done",
  intake_error: null,
  ocr_problems: [],
  ocr_active: false,
  ...changes,
});

const passage = (ref: string, changes: object = {}) => ({
  ref,
  padas: ["अ ब ।", "क ख"],
  page_number: null,
  ...changes,
});

const PREVIEW = {
  kind: "etext",
  passages: [passage("BG 2.47"), passage("BG 2.48"), passage("BG 2.49")],
  issues: [
    { line: 7, code: "duplicate_ref", text: "BG 2.47 क" },
    { line: 9, code: "no_reference", text: "ग घ" },
  ],
  ocr_pages: [],
};

let router: ReturnType<typeof renderAt>;

async function open(answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: withRoles("developer"),
    "/api/v1/editions": { body: [{ id: "e1", code: "BG-GP", title: "Gita Press edition" }] },
    [FILES]: { body: [file("f1")] },
    [PARSE]: { body: PREVIEW },
    ...answers,
  });
  router = renderAt("/staff/intake");
  await screen.findByRole("option", { name: "BG-GP: Gita Press edition" });
  await userEvent.selectOptions(screen.getByLabelText("Edition"), "e1");
  return api;
}

const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));
const showVerses = async (name = "f1.txt") =>
  userEvent.click(await screen.findByRole("button", { name: `Show the verses: ${name}` }));
const row = (name: string) => within(screen.getByRole("table", { name: "Files" })).getByRole("row", { name: new RegExp(name) });

describe("IntakePage files", () => {
  it("shows the kind, the page count, and the status", async () => {
    await open({
      [FILES]: {
        body: [
          file("f1", { kind: "pdf_text", page_count: 12 }),
          file("f2", { kind: null, intake_status: "queued" }),
        ],
      },
    });
    await screen.findByRole("table", { name: "Files" });
    expect(row("f1")).toHaveTextContent("PDF with text");
    expect(row("f1")).toHaveTextContent("12");
    expect(row("f1")).toHaveTextContent("Done");
    expect(row("f2")).toHaveTextContent("Not known yet");
    expect(row("f2")).toHaveTextContent("Waiting");
    expect(screen.queryByRole("button", { name: "Show the verses: f2.txt" })).toBeNull();
  });

  it("shows the failure reason", async () => {
    const failed = file("f1", { intake_status: "failed", intake_error: "The PDF has a password." });
    const api = await open({
      // StrictMode sends the first request of a new component two times.
      [FILES]: [{ body: [failed] }, { body: [failed] }, { body: [file("f1")] }],
      "POST /api/v1/files/f1/intake": { status: 202 },
    });
    await screen.findByRole("table", { name: "Files" });
    expect(row("f1")).toHaveTextContent("Failed");
    expect(row("f1")).toHaveTextContent("The PDF has a password.");
    await click("Run again: f1.txt");
    await waitFor(() => expect(row("f1")).toHaveTextContent("Done"));
    expect(api.count("POST /api/v1/files/f1/intake")).toBe(1);
  });

  it("stops the status requests when all files are done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = await open({
      [FILES]: [
        { body: [file("f1", { intake_status: "queued" })] },
        { body: [file("f1", { intake_status: "queued" })] },
        { body: [file("f1", { intake_status: "running" })] },
        { body: [file("f1")] },
      ],
    });
    await screen.findByText("Waiting");
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByText("Running")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByText("Done")).toBeInTheDocument();
    const count = api.count(FILES);
    await act(() => vi.advanceTimersByTimeAsync(30000));
    expect(api.count(FILES)).toBe(count);
  });

  it("reads the files again while an OCR job waits or runs", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const active = file("f1", { kind: "scan", page_count: 2, ocr_active: true });
    const failed = file("f1", {
      kind: "scan",
      page_count: 2,
      ocr_problems: [{ page_id: "p1", page_number: 1, status: "failed", error: "Too slow." }],
    });
    const api = await open({ [FILES]: [{ body: [active] }, { body: [active] }, { body: [failed] }] });
    await screen.findByRole("table", { name: "Files" });
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByText("Too slow.")).toBeInTheDocument();
    const count = api.count(FILES);
    await act(() => vi.advanceTimersByTimeAsync(30000));
    expect(api.count(FILES)).toBe(count);
  });

  it("shows the pages with a failed OCR, and runs them again", async () => {
    const problems = [
      { page_id: "p1", page_number: 1, status: "failed", error: "Too slow." },
      { page_id: "p3", page_number: 3, status: "queued", error: "No language." },
    ];
    const api = await open({
      [FILES]: { body: [file("f1", { kind: "scan", page_count: 3, ocr_problems: problems })] },
      "POST /api/v1/pages/p1/ocr": { status: 202 },
      "POST /api/v1/pages/p3/ocr": { status: 202 },
    });
    const table = await screen.findByRole("table", { name: "Pages of f1.txt with an OCR problem" });
    const [, first, second] = within(table).getAllByRole("row");
    expect(first).toHaveTextContent("Too slow.");
    expect(first).toHaveTextContent("Failed");
    expect(second).toHaveTextContent("Waits for a new attempt");
    expect(second).toHaveTextContent("No language.");
    await click("Run again: page 3 of f1.txt");
    await waitFor(() => expect(api.count("POST /api/v1/pages/p3/ocr")).toBe(1));
    await click("Run all again: f1.txt");
    await waitFor(() => expect(api.count("POST /api/v1/pages/p3/ocr")).toBe(2));
    expect(api.count("POST /api/v1/pages/p1/ocr")).toBe(1);
    expect(api.count(FILES)).toBeGreaterThan(1);
  });

  it("shows no action that changes data to a reviewer", async () => {
    await open({
      me: { body: ME },
      [FILES]: { body: [file("f1"), file("f2", { intake_status: "failed" })] },
    });
    await showVerses();
    await screen.findByRole("table", { name: "Verses" });
    expect(screen.queryByRole("button", { name: /again/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Send to review" })).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});

describe("IntakePage preview", () => {
  it("shows issues with line numbers", async () => {
    await open();
    await showVerses();
    const issues = await screen.findByRole("table", { name: "Issues" });
    const [, first, second] = within(issues).getAllByRole("row");
    expect(within(first).getByRole("rowheader")).toHaveTextContent("7");
    expect(first).toHaveTextContent("This reference is in the file two times.");
    expect(first).toHaveTextContent("BG 2.47 क");
    expect(within(second).getByRole("rowheader")).toHaveTextContent("9");
    expect(second).toHaveTextContent("This text has no reference.");
  });

  it("sends only selected passages", async () => {
    const api = await open({ "POST /api/v1/files/f1/import-parsed": { body: { passages: 2 } } });
    await showVerses();
    await screen.findByRole("table", { name: "Verses" });
    await userEvent.selectOptions(screen.getByLabelText("Area"), "gita_yoga");
    await click("Send to review");
    expect(await screen.findByText("Select one or more verses first.")).toBeInTheDocument();
    expect(api.count("POST /api/v1/files/f1/import-parsed")).toBe(0);
    await userEvent.click(screen.getByRole("checkbox", { name: "Select BG 2.47" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Select BG 2.49" }));
    await click("Send to review");
    expect(await screen.findByText("Verses sent to review: 2.")).toBeInTheDocument();
    expect(sentJson(api, "POST /api/v1/files/f1/import-parsed")).toEqual({
      area: "gita_yoga",
      refs: ["BG 2.47", "BG 2.49"],
    });
    expect(screen.getByRole("checkbox", { name: "Select BG 2.47" })).not.toBeChecked();
  });

  it("selects and clears all verses that can be sent", async () => {
    const issues = [{ line: 1, code: "over_limit", text: "BG 2.47" }];
    await open({ [PARSE]: { body: { ...PREVIEW, issues } } });
    await showVerses();
    const all = await screen.findByRole("checkbox", { name: "Select all" });
    await userEvent.click(all);
    expect(all).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select BG 2.48" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select BG 2.49" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select BG 2.47" })).not.toBeChecked();
    await userEvent.click(screen.getByRole("checkbox", { name: "Select BG 2.49" }));
    expect(all).not.toBeChecked();
    expect((all as HTMLInputElement).indeterminate).toBe(true);
    await userEvent.click(all);
    await userEvent.click(all);
    expect(screen.getByRole("checkbox", { name: "Select BG 2.48" })).not.toBeChecked();
  });

  it("does not let the user select a verse that is over an import limit", async () => {
    const issues = [{ line: 1, code: "over_limit", text: "BG 2.47" }];
    await open({ [PARSE]: { body: { ...PREVIEW, issues } } });
    await showVerses();
    expect(await screen.findByRole("checkbox", { name: "Select BG 2.47" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Select BG 2.48" })).toBeEnabled();
  });

  it("names the ref of a refused import", async () => {
    const refused = errorAnswer(409, "ref_exists");
    await open({
      "POST /api/v1/files/f1/import-parsed": {
        ...refused,
        body: { ...(refused.body as object), ref: "BG 2.47" },
      },
    });
    await showVerses();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Select BG 2.47" }));
    await userEvent.selectOptions(screen.getByLabelText("Area"), "gita_yoga");
    await click("Send to review");
    expect(await screen.findByText("The edition has the verse BG 2.47 now. Remove it from the selection.")).toBeInTheDocument();
  });

  it("previews and imports a range of pages of a scan", async () => {
    const range = "/api/v1/files/f1/passages?page_from=2&page_to=3";
    const unapproved = {
      status: 409,
      body: { error: { code: "page_not_approved", message: "x" }, page_number: 3 },
    };
    const api = await open({
      [FILES]: { body: [file("f1", { kind: "scan", page_count: 3 })] },
      [range]: [
        unapproved,
        unapproved,
        { body: { passages: [passage("BG 1.1", { page_number: 2 })], issues: [] } },
      ],
      "POST /api/v1/files/f1/passages": {
        body: { passages: 1, issues: [{ line: 4, code: "check_text", text: "cut verse" }] },
      },
    });
    await showVerses();
    expect(api.count(PARSE)).toBe(0);
    await userEvent.type(screen.getByLabelText("First page"), "2");
    await userEvent.type(screen.getByLabelText("Last page"), "3");
    await click("Read these pages");
    expect(await screen.findByText("Page 3 has no approved text.")).toBeInTheDocument();
    await click("Read these pages");
    await userEvent.click(await screen.findByRole("checkbox", { name: "Select BG 1.1" }));
    await userEvent.selectOptions(screen.getByLabelText("Area"), "gita_yoga");
    await click("Send to review");
    expect(await screen.findByText("Verses sent to review: 1.")).toBeInTheDocument();
    expect(sentJson(api, "POST /api/v1/files/f1/passages")).toEqual({
      page_from: 2,
      page_to: 3,
      area: "gita_yoga",
      refs: ["BG 1.1"],
    });
    const found = screen.getByRole("table", { name: "Issues of the sent pages" });
    expect(found).toHaveTextContent("cut verse");
    expect(found).toHaveTextContent("Compare this text with the source.");
  });

  it("opens the page text editor of a page", async () => {
    await open({
      [FILES]: { body: [file("f1", { kind: "scan", page_count: 3 })] },
      "/api/v1/files/f1/pages": { body: [{ id: "pg1", number: 1 }, { id: "pg2", number: 2 }] },
    });
    await showVerses();
    await userEvent.type(screen.getByLabelText("Page number"), "2");
    await click("Open the page text editor");
    await waitFor(() => expect(router.state.location.pathname).toBe("/staff/pages/pg2/text"));
  });

  it("names the pages that need OCR", async () => {
    await open({
      [FILES]: { body: [file("f1", { kind: "pdf_text", page_count: 3 })] },
      [PARSE]: { body: { ...PREVIEW, ocr_pages: [2, 3] } },
    });
    await showVerses();
    expect(await screen.findByText("Pages with no text, which need OCR: 2, 3.")).toBeInTheDocument();
  });
});
