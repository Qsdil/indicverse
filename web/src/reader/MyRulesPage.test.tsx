import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { KnowledgeRule } from "../api/engine";
import i18n from "../i18n";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, renderAt, stubApi } from "../staff/test-utils";
import "./ReaderRoutes";
import { line } from "./test-data";

const LIST = "/api/v1/knowledge?type=rule&offset=0";
const READER = { body: { ...ME, roles: [{ role: "reader", area: null }], totp_passed: false } };

function personal(change: Partial<KnowledgeRule> = {}): KnowledgeRule {
  return {
    item_id: "n1",
    version: 2,
    code: "RULE-0100",
    label: "Speak softly",
    data: { school: "Not stated", do: line("Speak softly at home.") },
    area: "gita_yoga",
    status: "approved",
    library: "personal",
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
