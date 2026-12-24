import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { KnowledgeItem } from "../api/knowledge";
import i18n from "../i18n";
import { DRAFT, DRAFT_ID, forgeDraft } from "../staff/forge-test-data";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, renderAt, sentJson, stubApi } from "../staff/test-utils";
import "./ReaderRoutes";
import { line } from "./test-data";

const LIST = "/api/v1/knowledge?type=rule&offset=0";
const READER = { body: { ...ME, roles: [{ role: "reader", area: null }], totp_passed: false } };

function personal(change: Partial<KnowledgeItem> = {}): KnowledgeItem {
  return {
    item_id: "n1",
    version: 2,
    code: "RULE-0100",
    label: "Speak softly",
    data: { school: "Not stated", do: line("Speak softly at home.") },
    area: "gita_yoga",
    status: "approved",
    library: "personal",
    type: "rule",
    owner_id: "u1",
    created_by: "u1",
    created_at: "2026-12-20T10:00:00Z",
    reason: null,
  had_release: false,
  judgement_needed: false,
  review_item_id: null,
  source_passage_ids: [],
    ...change,
  };
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

describe("MyRulesPage", () => {
  it("lists the personal rules and their expert status", async () => {
    stubApi({
      me: READER,
      [LIST]: {
        body: [
          personal(),
          personal({ item_id: "n2", code: "RULE-0101", label: "Old rule", status: "suspended" }),
          personal({ item_id: "n3", code: "RULE-0102", label: "Shared rule", library: "shared" }),
        ],
      },
    });
    renderAt("/my-rules");
    await heading("My rules");
    const items = within(await screen.findByRole("list", { name: "My rules" })).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Speak softly");
    expect(items[0]).toHaveTextContent("RULE-0100 v2");
    expect(items[0]).toHaveTextContent("An expert approved this rule");
    expect(items[0]).toHaveTextContent("Speak softly at home.");
    expect(items[0]).toHaveTextContent("School: Not stated");
    expect(within(items[0]).getByText("Do not", { selector: "dt" }).nextElementSibling).toHaveTextContent("Not stated");
    expect(items[0].querySelector("svg")).not.toBeNull();
    expect(items[1]).toHaveTextContent("Stopped");
    expect(screen.getByText("A language model possibly wrote this text.")).toBeInTheDocument();
  });

  it("stops a personal rule after a confirmation", async () => {
    const stopped = personal({ status: "suspended" });
    const api = stubApi({
      me: READER,
      [LIST]: [{ body: [personal()] }, { body: [personal()] }, { body: [stopped] }],
      "/api/v1/knowledge/RULE-0100/stop": { body: [stopped] },
    });
    renderAt("/my-rules");
    await userEvent.click(await screen.findByRole("button", { name: "Stop the rule Speak softly" }));
    expect(api.count("/api/v1/knowledge/RULE-0100/stop")).toBe(0);
    await userEvent.click(screen.getByRole("button", { name: "Stop it" }));
    expect(await screen.findByText("Stopped")).toBeInTheDocument();
    expect(api.last("/api/v1/knowledge/RULE-0100/stop").method).toBe("POST");
    expect(screen.queryByRole("button", { name: "Stop the rule Speak softly" })).toBeNull();
  });

  it("starts a new draft with the text of a rule", async () => {
    const old = personal({ status: "suspended", data: { ...personal().data, evidence_groups: [["p1", "p2"], ["p1"]] } });
    const draft = forgeDraft({ label: "Speak softly" });
    const api = stubApi({
      me: READER,
      [LIST]: { body: [old] },
      "POST /api/v1/forge/drafts": { body: draft },
      [`PUT ${DRAFT}`]: { body: draft },
      [DRAFT]: { body: draft },
    });
    const router = renderAt("/my-rules");
    await userEvent.click(await screen.findByRole("button", { name: "Make a new draft from Speak softly" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/forge/${DRAFT_ID}`));
    expect(sentJson(api, "POST /api/v1/forge/drafts")).toEqual({
      passage_item_ids: ["p1", "p2"],
      area: "gita_yoga",
      label: "Speak softly",
    });
    expect(sentJson(api, `PUT ${DRAFT}`)).toEqual({ rule: old.data, revision: 4 });
  });

  it("uses the same draft again after a network error, and tells what is missing", async () => {
    const draft = forgeDraft({ label: "Speak softly" });
    const old = personal({ data: { ...personal().data, evidence_groups: [["p1"]] } });
    const api = stubApi({
      me: READER,
      [LIST]: { body: [old] },
      "POST /api/v1/forge/drafts": { body: draft },
      [`PUT ${DRAFT}`]: [errorAnswer(502, "bad_gateway"), { body: draft }],
      [DRAFT]: { body: draft },
    });
    const router = renderAt("/my-rules");
    const copy = await screen.findByRole("button", { name: "Make a new draft from Speak softly" });
    await userEvent.click(copy);
    expect(await screen.findByRole("alert")).toHaveTextContent("The new draft is there, but it does not have the text of the rule.");
    expect(router.state.location.pathname).toBe("/my-rules");
    await userEvent.click(copy);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/forge/${DRAFT_ID}`));
    expect(api.count("POST /api/v1/forge/drafts")).toBe(1);
    expect(sentJson(api, `PUT ${DRAFT}`)).toEqual({ rule: old.data, revision: 4 });
  });

  it("opens the draft if the first try copied the text, but its answer did not arrive", async () => {
    const draft = forgeDraft({ label: "Speak softly" });
    stubApi({
      me: READER,
      [LIST]: { body: [personal({ data: { ...personal().data, evidence_groups: [["p1"]] } })] },
      "POST /api/v1/forge/drafts": { body: draft },
      [`PUT ${DRAFT}`]: [errorAnswer(502, "bad_gateway"), errorAnswer(409, "stale_version")],
      [DRAFT]: { body: { ...draft, revision: 5 } },
    });
    const router = renderAt("/my-rules");
    const copy = await screen.findByRole("button", { name: "Make a new draft from Speak softly" });
    await userEvent.click(copy);
    await screen.findByRole("alert");
    await userEvent.click(copy);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/forge/${DRAFT_ID}`));
    await screen.findByRole("textbox", { name: "Name of the rule" });
    expect(screen.queryByText(/The new draft does not have the text of the rule/)).toBeNull();
  });

  it("announces that the server refused the text of the rule", async () => {
    const draft = forgeDraft({ label: "Speak softly" });
    stubApi({
      me: READER,
      [LIST]: { body: [personal({ data: { ...personal().data, evidence_groups: [["p1"]] } })] },
      "POST /api/v1/forge/drafts": { body: draft },
      [`PUT ${DRAFT}`]: errorAnswer(422, "unknown_passage"),
      [DRAFT]: { body: draft },
    });
    renderAt("/my-rules");
    await userEvent.click(await screen.findByRole("button", { name: "Make a new draft from Speak softly" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The new draft does not have the text of the rule.");
  });

  it("tells that a new draft does not have the verses after number 20", async () => {
    const ids = Array.from({ length: 22 }, (_, n) => `p${n}`);
    stubApi({ me: READER, [LIST]: { body: [personal({ data: { ...personal().data, evidence_groups: [ids] } })] } });
    renderAt("/my-rules");
    expect(await screen.findByText(/Verses that the new draft does not have: 2/)).toBeInTheDocument();
  });

  it("reads all the parts of a long list", async () => {
    const full = Array.from({ length: 200 }, (_, n) => personal({ item_id: `s${n}`, library: "shared" }));
    stubApi({
      me: READER,
      [LIST]: { body: full },
      "/api/v1/knowledge?type=rule&offset=200": { body: [personal()] },
    });
    renderAt("/my-rules");
    expect(await screen.findByText("Speak softly")).toBeInTheDocument();
  });

  it("shows a text when there is no rule", async () => {
    stubApi({ me: READER, [LIST]: { body: [] } });
    renderAt("/my-rules");
    expect(await screen.findByText("You have no personal rules.")).toBeInTheDocument();
  });

  it("can try again after an error", async () => {
    const failed = errorAnswer(500, "server");
    stubApi({ me: READER, [LIST]: [failed, failed, { body: [personal()] }] });
    renderAt("/my-rules");
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Speak softly")).toBeInTheDocument();
  });

  it("opens the login page when there is no session", async () => {
    stubApi({ me: NOT_LOGGED_IN });
    const router = renderAt("/my-rules");
    expect(await heading("Log in")).toBeInTheDocument();
    expect(router.state.location.state).toMatchObject({ from: "/my-rules" });
  });

  it("has a menu with the public pages", async () => {
    stubApi({ me: READER, [LIST]: { body: [] } });
    renderAt("/my-rules");
    await heading("My rules");
    const menu = screen.getByRole("navigation", { name: "Pages" });
    expect(within(menu).getByRole("link", { name: "Ask" })).toHaveAttribute("href", "/ask");
    expect(within(menu).getByRole("link", { name: "My rules" })).toHaveAttribute("aria-current", "page");
    expect(within(menu).getByRole("link", { name: "Quote Checker" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
  });

  it("gives the public page a link to the Ask page", async () => {
    renderAt("/");
    const menu = await screen.findByRole("navigation", { name: "Pages" });
    expect(within(menu).getByRole("link", { name: "Ask" })).toHaveAttribute("href", "/ask");
    expect(within(menu).queryByRole("link", { name: "My rules" })).not.toBeInTheDocument();
  });

  it("gives a reader on the staff pages a link to the Ask page", async () => {
    stubApi({ me: READER });
    renderAt("/staff/review");
    await screen.findByText("You do not have access to the staff pages.", {}, { timeout: 5000 });
    expect(screen.getByRole("link", { name: "Ask" })).toHaveAttribute("href", "/ask");
  });
});
