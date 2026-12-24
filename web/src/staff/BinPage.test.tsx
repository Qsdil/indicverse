import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, held, ME, NOT_LOGGED_IN, renderAt, sentJson, stubApi, withRoles, type Answer } from "./test-utils";

const BIN = "/api/v1/bin?offset=0";
const FIND = "/staff/bin?edition=GITA&chapter=2&verse=47";
const READING = "/api/v1/reading/GITA?limit=1&chapter=2&verse=47";
const IMPACT = "/api/v1/bin/impact/passage/p1";
const DELETE = "POST /api/v1/bin";
const LINES = "/api/v1/bin/b1/purge-lines";
const PURGE = "POST /api/v1/bin/b1/purge";
const RESTORE = "POST /api/v1/bin/b1/restore";

const impact = (change: object = {}) => ({
  rules: [{ code: "RULE-0001", version: 2, effect: "suspended" }],
  links: ["l1"],
  summaries: [{ type: "translation", item_id: "t1", effect: "deleted" }],
  answers: 3,
  personal_rules: 1,
  drafts: 0,
  token: "token-1",
  ...change,
});
const row = (change: object = {}) => ({
  id: "b1",
  item_type: "passage",
  item_id: "p1",
  ref: "BG 2.47",
  area: "gita_yoga",
  reason: "Wrong verse in the source file",
  impact: impact(),
  deleted_by: "u9",
  deleted_at: "2026-12-20T10:00:00Z",
  restored_at: null,
  restore_reason: null,
  purged_at: null,
  ...change,
});
const reading = {
  items: [
    {
      item_id: "p1",
      ref: "BG 2.47",
      chapter: 2,
      verse: 47,
      text_dev: "कर्मण्येवाधिकारस्ते",
      iast: "karmaṇy",
      status: "released",
      version: 1,
      translations: [{ item_id: "t1", language: "en", text: "Thy business is with the action.", translator: "Besant" }],
      commentaries: [],
      pages: [],
    },
  ],
  next: null,
};

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

function open(path = "/staff/bin", answers: Record<string, Answer | Answer[]> = {}, role = "developer") {
  const api = stubApi({
    me: withRoles(role),
    [BIN]: { body: [row()] },
    [READING]: { body: reading },
    [IMPACT]: { body: impact() },
    "/api/v1/editions": { body: [{ code: "GITA", title: "Bhagavad Gita" }] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}
const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const dialog = (name: string) => screen.findByRole("dialog", { name });
const reasonField = () => screen.getByRole("textbox", { name: "Reason for the delete" });
const confirmDelete = () => screen.getByRole("button", { name: "Move to the bin" });

describe("delete", () => {
  it("delete button needs reason and impact list", async () => {
    const wait = held({ body: impact() });
    const { api } = open(FIND, { [IMPACT]: wait.answer, [DELETE]: { status: 201, body: row() } });
    await click("Delete the verse BG 2.47");
    const box = await dialog("Delete BG 2.47 (verse)");
    await userEvent.type(reasonField(), "Wrong verse");
    expect(confirmDelete()).toBeDisabled();
    await wait.release();
    expect((await within(box).findByText(/RULE-0001 v2/)).closest("li")).toHaveTextContent("Stops");
    expect(box).toHaveTextContent("Stored answers that used it: 3");
    await userEvent.clear(reasonField());
    expect(confirmDelete()).toBeDisabled();
    await userEvent.type(reasonField(), "Wrong verse");
    await userEvent.click(confirmDelete());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sentJson(api, DELETE)).toEqual({
      item_type: "passage",
      item_id: "p1",
      reason: "Wrong verse",
      impact_token: "token-1",
    });
    expect(screen.getByText("BG 2.47 is in the bin.")).toBeInTheDocument();
  });

  it("loads the list again after impact_changed, and keeps the reason", async () => {
    const { api } = open(FIND, {
      // StrictMode reads the list two times at the start.
      [IMPACT]: [{ body: impact() }, { body: impact() }, { body: impact({ token: "token-2", answers: 9 }) }],
      [DELETE]: [errorAnswer(409, "impact_changed"), { status: 201, body: row() }],
    });
    await click("Delete the verse BG 2.47");
    await userEvent.type(reasonField(), "Wrong verse");
    await waitFor(() => expect(confirmDelete()).toBeEnabled());
    await userEvent.click(confirmDelete());
    const box = await dialog("Delete BG 2.47 (verse)");
    expect(await within(box).findByText("Stored answers that used it: 9")).toBeInTheDocument();
    expect(within(box).getByRole("alert")).toHaveTextContent("The effect changed. Read the list again, then confirm again.");
    expect(reasonField()).toHaveValue("Wrong verse");
    expect(reasonField()).toHaveFocus();
    expect(api.count(DELETE)).toBe(1);
    await userEvent.click(confirmDelete());
    await waitFor(() => expect(sentJson(api, DELETE)).toMatchObject({ impact_token: "token-2" }));
  });

  it("keeps the reason after an ended session", async () => {
    const { router } = open(FIND, { [DELETE]: NOT_LOGGED_IN });
    await click("Delete the verse BG 2.47");
    await userEvent.type(reasonField(), "Wrong verse");
    await waitFor(() => expect(confirmDelete()).toBeEnabled());
    await userEvent.click(confirmDelete());
    expect(await heading("Staff log in")).toBeInTheDocument();
    await router.navigate(FIND);
    await click("Delete the verse BG 2.47");
    expect(reasonField()).toHaveValue("Wrong verse");
  });

  it("deletes a translation, and does not lose text during the request", async () => {
    const wait = held(errorAnswer(500, "server"));
    open(FIND, { "/api/v1/bin/impact/translation/t1": { body: impact() }, [DELETE]: wait.answer });
    await click("Delete the translation by Besant (English)");
    await userEvent.type(reasonField(), "Wrong");
    await waitFor(() => expect(confirmDelete()).toBeEnabled());
    await userEvent.click(confirmDelete());
    expect(reasonField()).toHaveAttribute("readonly");
    await wait.release();
    expect(await screen.findByRole("alert")).toHaveTextContent("The request did not finish.");
    expect(reasonField()).toHaveValue("Wrong");
  });

  it("gives the focus back to the button after a cancel with Escape", async () => {
    open(FIND);
    await click("Delete the verse BG 2.47");
    const box = await dialog("Delete BG 2.47 (verse)");
    expect(within(box).getByRole("heading", { name: "Delete BG 2.47 (verse)" })).toHaveFocus();
    box.dispatchEvent(new Event("cancel", { cancelable: true }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByRole("button", { name: "Delete the verse BG 2.47" })).toHaveFocus();
  });
});

describe("the bin", () => {
  it("shows a deleted reference as a struck row with its reason", async () => {
    open();
    await heading("Bin");
    const items = await screen.findByRole("list", { name: "Deleted references" });
    expect(within(items).getByText("BG 2.47").closest("s")).not.toBeNull();
    expect(items).toHaveTextContent("Wrong verse in the source file");
    expect(items).toHaveTextContent("In the bin");
    expect(within(items).getByRole("link", { name: /RULE-0001/ })).toHaveAttribute("href", "/staff/updates?code=RULE-0001");
  });

  it("restores with a reason", async () => {
    const { api } = open("/staff/bin", { [RESTORE]: { body: row({ restored_at: "2026-12-21T10:00:00Z" }) } });
    await click("Restore BG 2.47");
    await dialog("Restore BG 2.47");
    const confirm = screen.getByRole("button", { name: "Restore the reference" });
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: "Reason for the restore" }), "Correct after all");
    await userEvent.click(confirm);
    await waitFor(() => expect(sentJson(api, RESTORE)).toEqual({ reason: "Correct after all" }));
    expect(await screen.findByText("BG 2.47 is restored.")).toBeInTheDocument();
  });

  it("purge is hidden for developers", async () => {
    open();
    await screen.findByRole("button", { name: "Restore BG 2.47" });
    expect(screen.queryByRole("button", { name: /Purge/ })).toBeNull();
  });
});

describe("purge", () => {
  const lines = (token: string, removed: string[]) => ({ body: { removed, unclear: ["a similar line"], token } });
  const purged = {
    body: { row: row({ purged_at: "2026-12-22T10:00:00Z" }), lost: ["RULE-0001"], remaining: ["public.audit.reason"], removed_lines: 1, unclear: ["a similar line"] },
  };
  const confirmPurge = () => screen.getByRole("button", { name: "Purge for all time" });
  const code = () => screen.getByRole("textbox", { name: "Type BG 2.47 to confirm" });

  it("purge needs the typed reference", async () => {
    const { api } = open("/staff/bin", { [LINES]: lines("lines-1", ["old line"]), [PURGE]: purged }, "superadmin");
    await click("Purge BG 2.47");
    const box = await dialog("Purge BG 2.47 for all time");
    expect(box).toHaveTextContent("You cannot undo a purge.");
    expect(box).toHaveTextContent("page images and uploaded PDF files");
    expect(await within(box).findByRole("list", { name: "Lines that go away" })).toHaveTextContent("old line");
    expect(within(box).getByRole("list", { name: "Lines that are not clear" })).toHaveTextContent("a similar line");
    expect(confirmPurge()).toBeDisabled();
    await userEvent.type(code(), "BG 2.4");
    expect(confirmPurge()).toBeDisabled();
    await userEvent.type(code(), "7");
    await userEvent.click(confirmPurge());
    await waitFor(() => expect(sentJson(api, PURGE)).toEqual({ confirm_code: "BG 2.47", lines_token: "lines-1" }));
    const result = await screen.findByRole("region", { name: "Result of the purge of BG 2.47" });
    expect(result).toHaveTextContent("RULE-0001");
    expect(result).toHaveTextContent("public.audit.reason");
    expect(result).toHaveTextContent("a similar line");
  });

  it("loads the lines again after purge_changed, and asks again", async () => {
    const { api } = open("/staff/bin", {
      // StrictMode reads the lists two times at the start.
      [LINES]: [lines("lines-1", ["old line"]), lines("lines-1", ["old line"]), lines("lines-2", ["new line"])],
      [PURGE]: [errorAnswer(409, "purge_changed"), purged],
    }, "superadmin");
    await click("Purge BG 2.47");
    await screen.findByText("old line");
    await userEvent.type(code(), "BG 2.47");
    await userEvent.click(confirmPurge());
    expect(await screen.findByText("new line")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("The lines changed. Read the lists again, then confirm again.");
    expect(code()).toHaveValue("");
    // The button cannot have the focus now.
    expect(code()).toHaveFocus();
    expect(confirmPurge()).toBeDisabled();
    expect(api.count(PURGE)).toBe(1);
  });

  async function openResult(answers: Record<string, Answer | Answer[]> = {}) {
    const opened = open("/staff/bin", {
      [BIN]: { body: [row(), row({ id: "b2", ref: "BG 3.1" })] },
      [LINES]: lines("lines-1", ["old line"]),
      [PURGE]: purged,
      ...answers,
    }, "superadmin");
    await click("Purge BG 2.47");
    await screen.findByText("old line");
    await userEvent.type(code(), "BG 2.47");
    await userEvent.click(confirmPurge());
    await screen.findByRole("region", { name: "Result of the purge of BG 2.47" });
    return opened;
  }
  const result = () => screen.queryByRole("region", { name: "Result of the purge of BG 2.47" });
  const question = () => screen.findByRole("alertdialog", { name: "The result of the purge is open" });

  it("keeps the result until the user closes it", async () => {
    const { router } = await openResult();
    expect(result()).toHaveTextContent("The page shows this result only one time.");
    await click("Restore BG 3.1");
    await question();
    expect(screen.queryByRole("dialog")).toBeNull();
    await click("Go back to the result");
    expect(result()).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Audit" }));
    await question();
    await click("Go back to the result");
    expect(router.state.location.pathname).toBe("/staff/bin");
    const reload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(reload);
    expect(reload.defaultPrevented).toBe(true);
    await click("Restore BG 3.1");
    await click("Close the result and continue");
    expect(await dialog("Restore BG 3.1")).toBeInTheDocument();
    expect(result()).toBeNull();
  });

  it("closes the result with its button, and does not store the lines", async () => {
    await openResult();
    const stored = JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage });
    expect(stored).not.toContain("a similar line");
    await click("Close the result");
    expect(result()).toBeNull();
    await click("Restore BG 3.1");
    expect(await dialog("Restore BG 3.1")).toBeInTheDocument();
  });

  it("copies the lines that are not clear", async () => {
    await openResult();
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("no"));
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    fireEvent.click(screen.getByRole("button", { name: "Copy the lines that are not clear" }));
    expect(await screen.findByText("The lines are copied.")).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("a similar line");
    fireEvent.click(screen.getByRole("button", { name: "Copy the lines that are not clear" }));
    expect(await screen.findByText(/The browser did not copy the lines/)).toBeInTheDocument();
  });

  it("asks before the result goes away because the session ended", async () => {
    const list = { body: [row()] };
    // The router needs one more render before it can stop a new page. A real answer comes later.
    const ended = held(NOT_LOGGED_IN);
    const { router } = await openResult({ [BIN]: [list, list, ended.answer] });
    await ended.release();
    await question();
    expect(result()).toHaveTextContent("a similar line");
    expect(router.state.location.pathname).toBe("/staff/bin");
  });

  it.each([
    ["an error of the server", errorAnswer(502, "bad_gateway"), /The purge possibly occurred/],
    ["not_in_bin", errorAnswer(409, "not_in_bin"), /A different person restored or purged this item/],
  ])("loads the list again after %s", async (_name, answer, text) => {
    const { api } = open("/staff/bin", { [LINES]: lines("lines-1", ["old line"]), [PURGE]: answer }, "superadmin");
    await click("Purge BG 2.47");
    await screen.findByText("old line");
    await userEvent.type(code(), "BG 2.47");
    const before = api.count(BIN);
    await userEvent.click(confirmPurge());
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    await waitFor(() => expect(api.count(BIN)).toBe(before + 1));
  });

  it("opens the dialog again if the browser closes it during the request", async () => {
    const wait = held(purged);
    open("/staff/bin", { [LINES]: lines("lines-1", ["old line"]), [PURGE]: wait.answer }, "superadmin");
    await click("Purge BG 2.47");
    const box = (await dialog("Purge BG 2.47 for all time")) as HTMLDialogElement;
    await screen.findByText("old line");
    await userEvent.type(code(), "BG 2.47");
    await userEvent.click(confirmPurge());
    box.close();
    fireEvent(box, new Event("close"));
    expect(box.open).toBe(true);
    await wait.release();
    expect(await screen.findByRole("region", { name: "Result of the purge of BG 2.47" })).toBeInTheDocument();
  });
});

it("shows the bin page in Hindi", async () => {
  await i18n.changeLanguage("hi");
  stubApi({ me: { body: { ...ME, roles: [{ role: "superadmin", area: null }] } }, [BIN]: { body: [row()] } });
  renderAt("/staff/bin");
  expect(await heading("बिन")).toBeInTheDocument();
});
