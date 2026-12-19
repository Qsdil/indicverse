import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, renderAt, stubApi } from "./test-utils";

const READER = { body: { ...ME, roles: [{ role: "reader", area: null }], totp_enabled: false, totp_passed: false } };

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

describe("RequireStaff", () => {
  it("redirects to login without session", async () => {
    stubApi({ me: NOT_LOGGED_IN });
    const router = renderAt("/staff/review");
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/staff/login");
    expect(screen.getByRole("status")).toHaveTextContent("You are not logged in.");
  });

  it("redirects to totp when the check is not passed", async () => {
    stubApi({ me: { body: { ...ME, totp_passed: false } } });
    const router = renderAt("/staff/review");
    expect(await heading("Enter your code")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/staff/totp");
  });

  it("shows a reader that there is no access, and lets the reader log out", async () => {
    const api = stubApi({ me: READER, logout: {} });
    renderAt("/staff/review");
    expect(await screen.findByText("You do not have access to the staff pages.")).toBeInTheDocument();
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(new Headers(api.last("logout").headers).get("X-CSRF-Token")).toBe("csrf-1");
  });

  it("offers a second try when the server does not answer", async () => {
    const down = errorAnswer(502, "bad_gateway");
    stubApi({ me: [down, down, { body: ME }] });
    renderAt("/staff/review");
    expect(await screen.findByRole("alert")).toHaveTextContent("The request did not finish.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await heading("Review")).toHaveFocus();
  });

  it("puts the focus on the button when the second try fails", async () => {
    const down = errorAnswer(502, "bad_gateway");
    const api = stubApi({ me: down });
    renderAt("/staff/review");
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.count("me")).toBe(3));
    expect(await screen.findByRole("button", { name: "Try again" })).toHaveFocus();
  });

  it("shows the connection message when the fetch fails", async () => {
    stubApi({});
    renderAt("/staff/review");
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not connect.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
