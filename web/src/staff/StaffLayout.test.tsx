import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, renderAt, stubApi } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const withRole = (role: string) => ({ body: { ...ME, roles: [{ role, area: null }] } });

async function menuItems() {
  const menu = await screen.findByRole("navigation", { name: "Staff pages" });
  return within(menu)
    .getAllByRole("link")
    .map((link) => link.textContent);
}

describe("StaffLayout", () => {
  it("hides Users for reviewer", async () => {
    stubApi({ me: withRole("reviewer") });
    renderAt("/staff");
    expect(await menuItems()).toEqual(["Register", "Intake", "Review", "Reading", "Knowledge", "Rule Forge", "Rule updates"]);
  });

  it("shows Audit, but not Releases or Users, to a developer", async () => {
    stubApi({ me: withRole("developer") });
    renderAt("/staff");
    expect(await menuItems()).toEqual(["Register", "Intake", "Review", "Reading", "Knowledge", "Rule Forge", "Rule updates", "Bin", "Audit"]);
  });

  it("shows all items to a superadmin", async () => {
    stubApi({ me: withRole("superadmin") });
    renderAt("/staff");
    expect(await menuItems()).toEqual(["Register", "Intake", "Review", "Reading", "Knowledge", "Rule Forge", "Rule updates", "Releases", "Bin", "Audit", "Users"]);
  });

  it("opens a page and marks it in the menu with one /auth/me check", async () => {
    const api = stubApi({ me: { body: ME } });
    renderAt("/staff");
    expect(await heading("Register")).toBeInTheDocument();
    const before = api.count("me");
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    expect(await heading("Review")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Register" })).not.toHaveAttribute("aria-current");
    expect(api.count("me")).toBe(before);
  });

  it("says that an unknown page does not exist", async () => {
    stubApi({ me: { body: ME } });
    renderAt("/staff/nothing");
    expect(await heading("This page does not exist.")).toBeInTheDocument();
  });

  it("shows the user name and logs out", async () => {
    const api = stubApi({ me: { body: ME }, logout: {} });
    renderAt("/staff");
    await heading("Register");
    expect(within(screen.getByRole("banner")).getByText("Asha Rao")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    expect(api.count("logout")).toBe(1);
  });

  it("goes to login when the session ended before the log out", async () => {
    stubApi({ me: { body: ME }, logout: NOT_LOGGED_IN });
    renderAt("/staff");
    await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
    expect(await heading("Staff log in")).toBeInTheDocument();
  });

  it("logs out with a new token when a second tab logged in", async () => {
    const api = stubApi({
      me: [{ body: ME }, { body: ME }, { body: { ...ME, csrf_token: "csrf-2" } }],
      logout: [errorAnswer(403, "csrf"), {}],
    });
    renderAt("/staff");
    await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(api.count("logout")).toBe(2);
    expect(new Headers(api.last("logout").headers).get("X-CSRF-Token")).toBe("csrf-2");
  });

  it("sends the log out again only one time", async () => {
    const api = stubApi({ me: { body: ME }, logout: errorAnswer(403, "csrf") });
    renderAt("/staff");
    await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The log out did not finish.");
    expect(api.count("logout")).toBe(2);
  });

  it("moves the focus to the title after a page change, but not after a language change", async () => {
    stubApi({ me: { body: ME } });
    renderAt("/staff");
    await heading("Register");
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    expect(await heading("Review")).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "हिन्दी" }));
    expect(await heading("समीक्षा")).not.toHaveFocus();
    expect(screen.getByRole("button", { name: "हिन्दी" })).toHaveFocus();
  });

  it("tells the user when the log out fails", async () => {
    stubApi({ me: { body: ME }, logout: errorAnswer(500, "server") });
    renderAt("/staff");
    await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The log out did not finish.");
    expect(screen.getByRole("navigation")).toBeInTheDocument();
  });
});
