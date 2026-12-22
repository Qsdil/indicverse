import { screen, waitFor, within } from "@testing-library/react";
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
  withRoles,
  type Answer,
} from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const CANDIDATES = "/api/v1/releases/candidates";
const PAST = "/api/v1/releases";
const POST = "POST /api/v1/releases";

const VERSE = { type: "passage", item_id: "p1", version: 2, ref: "BG 2.47" };
const TRANSLATION = { type: "translation", item_id: "t1", version: 1, ref: "BG 2.47" };
const release = (id: string, changes: object = {}) => ({
  id,
  at: "2026-12-05T10:00:00Z",
  releaser_id: "u1",
  note: null,
  valid: true,
  manifest_sha256: "ab".repeat(32),
  manifest: { items: [{ type: "passage", item_id: "p1", version: 1 }] },
  ...changes,
});

function open(answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: withRoles("superadmin"),
    [CANDIDATES]: { body: [VERSE, TRANSLATION] },
    [PAST]: { body: [release("old-1"), release("old-2", { valid: false, note: "second" })] },
    ...answers,
  });
  renderAt("/staff/releases");
  return api;
}

const verseBox = () => screen.findByRole("checkbox", { name: "BG 2.47, Verse, version 2" });
const send = () => userEvent.click(screen.getByRole("button", { name: "Release selected" }));

describe("ReleasesPage", () => {
  it("shows independence error", async () => {
    open({ [POST]: errorAnswer(403, "releaser_not_independent") });
    await userEvent.click(await verseBox());
    await userEvent.type(screen.getByLabelText("Note (optional)"), "first release");
    await send();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You approved or wrote one of these items. Another SuperAdmin must release it.",
    );
    expect(await verseBox()).toBeChecked();
    expect(screen.getByLabelText("Note (optional)")).toHaveValue("first release");
    expect(screen.getByRole("button", { name: "Release selected" })).toHaveFocus();
  });

  it.each([
    [409, "passage_not_released", /Release the verse of each translation and commentary/],
    [409, "not_approved", /is not approved now/],
    [409, "older_version", /same or a newer version/],
    [422, "invalid_items", /one version of each item/],
  ])("explains %s %s", async (status, code, text) => {
    open({ [POST]: errorAnswer(status, code) });
    await userEvent.click(await verseBox());
    await send();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  it("releases only the selected items and shows the new release", async () => {
    const api = open({
      [CANDIDATES]: { body: [VERSE, TRANSLATION] },
      [POST]: { status: 201, body: release("new", { note: "first release" }) },
    });
    await userEvent.click(await verseBox());
    await userEvent.type(screen.getByLabelText("Note (optional)"), "first release");
    await send();
    expect(await screen.findByText("The release is complete.")).toBeInTheDocument();
    expect(sentJson(api, POST)).toEqual({
      items: [{ type: "passage", item_id: "p1", version: 2 }],
      note: "first release",
    });
    expect(screen.queryByRole("checkbox", { name: /Verse/ })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Translation/ })).not.toBeChecked();
    const rows = within(screen.getByRole("table", { name: "Past releases" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("first release");
    expect(screen.getByLabelText("Note (optional)")).toHaveValue("");
  });

  it.each(["not_approved", "older_version"])("loads the candidates again after %s", async (code) => {
    open({
      [CANDIDATES]: [
        { body: [VERSE, TRANSLATION] },
        { body: [VERSE, TRANSLATION] },
        { body: [TRANSLATION] },
      ],
      [POST]: errorAnswer(409, code),
    });
    await userEvent.click(await verseBox());
    await send();
    await waitFor(() =>
      expect(screen.queryByRole("checkbox", { name: /Verse/ })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("checkbox", { name: /Translation/ })).toBeInTheDocument();
    expect(screen.getByRole("alert")).not.toBeEmptyDOMElement();
    expect(screen.getByRole("button", { name: "Release selected" })).toHaveFocus();
  });

  it("keeps the message when the new list has no candidates", async () => {
    open({
      [CANDIDATES]: [{ body: [VERSE] }, { body: [VERSE] }, { body: [] }],
      [POST]: errorAnswer(409, "not_approved"),
    });
    await userEvent.click(await verseBox());
    await send();
    expect(await screen.findByText(/There are no approved items to release/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("is not approved now");
    expect(screen.getByRole("heading", { name: "Approved items" })).toHaveFocus();
  });

  it("does not load the candidates again after a different error", async () => {
    const api = open({ [POST]: errorAnswer(403, "releaser_not_independent") });
    await userEvent.click(await verseBox());
    const before = api.count(CANDIDATES);
    await send();
    await screen.findByRole("alert");
    expect(api.count(CANDIDATES)).toBe(before);
  });

  it("moves the focus to the section title when no candidate stays", async () => {
    open({ [CANDIDATES]: { body: [VERSE] }, [POST]: { status: 201, body: release("new") } });
    await userEvent.click(await verseBox());
    await send();
    await screen.findByText("The release is complete.");
    expect(screen.getByRole("heading", { name: "Approved items" })).toHaveFocus();
  });

  it("asks for a selection before it sends", async () => {
    const api = open({ [POST]: { body: release("new") } });
    await verseBox();
    await send();
    expect(screen.getByRole("alert")).toHaveTextContent("Select one or more items first.");
    expect(api.count(POST)).toBe(0);
  });

  it("sends one release for a double click", async () => {
    let finish = () => {};
    const after = new Promise<void>((resolve) => (finish = resolve));
    const api = open({ [POST]: { after, body: release("new") } });
    await userEvent.click(await verseBox());
    await send();
    await userEvent.click(screen.getByRole("button", { name: "Releasing…" }));
    finish();
    await screen.findByText("The release is complete.");
    expect(api.count(POST)).toBe(1);
  });

  it("shows a text and an icon for a valid and a not valid release", async () => {
    open();
    const table = await screen.findByRole("table", { name: "Past releases" });
    const valid = within(table).getByText("Valid");
    const invalid = within(table).getByText("Not valid");
    expect(valid.querySelector("svg")).not.toBeNull();
    expect(invalid.querySelector("svg")).not.toBeNull();
  });

  it("says when both lists are empty", async () => {
    open({ [CANDIDATES]: { body: [] }, [PAST]: { body: [] } });
    expect(await screen.findByText(/There are no approved items to release/)).toBeInTheDocument();
    expect(await screen.findByText("There are no releases yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Release selected" })).not.toBeInTheDocument();
  });

  it("keeps the candidates when the past releases do not load", async () => {
    open({ [PAST]: errorAnswer(500, "x") });
    expect(await screen.findByRole("alert")).toHaveTextContent("The request did not finish.");
    expect(await verseBox()).toBeInTheDocument();
  });

  it("is not open to a reviewer", async () => {
    const api = open({ me: { body: ME } });
    expect(await heading("You do not have access to this page.")).toBeInTheDocument();
    expect(api.count(CANDIDATES)).toBe(0);
  });
});

describe("ReleasesPage names", () => {
  it("shows the name of the releaser, and You for the user", async () => {
    open({
      [PAST]: {
        body: [
          release("a", { releaser_id: "u9", releaser_name: "Ravi Sen" }),
          release("b", { releaser_id: "u1", releaser_name: "Asha Rao" }),
        ],
      },
    });
    const table = await screen.findByRole("table", { name: "Past releases" });
    const [, first, second] = within(table).getAllByRole("row");
    expect(first).toHaveTextContent("Ravi Sen");
    expect(first).toHaveTextContent("u9");
    expect(second).toHaveTextContent("You");
    expect(second).not.toHaveTextContent("Asha Rao");
  });
});
