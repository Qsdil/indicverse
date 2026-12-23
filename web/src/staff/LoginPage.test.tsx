import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, renderAt, stubApi } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

async function logIn(password = "a-long-password") {
  await userEvent.type(await screen.findByLabelText("Email"), "r@example.org");
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

describe("LoginPage", () => {
  it("goes to totp when next is totp", async () => {
    const api = stubApi({
      login: { body: { next: "totp", csrf_token: "csrf-1" } },
      me: { body: { ...ME, totp_passed: false } },
    });
    const router = renderAt("/staff/login");
    await logIn();
    expect(await heading("Enter your code")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/staff/totp");
    expect(JSON.parse(api.last("login").body as string)).toEqual({
      email: "r@example.org",
      password: "a-long-password",
    });
  });

  it("keeps the focus on the email field", async () => {
    stubApi({});
    renderAt("/staff/login");
    expect(await heading("Staff log in")).not.toHaveFocus();
    expect(screen.getByLabelText("Email")).toHaveFocus();
  });

  it("shows error on wrong password", async () => {
    stubApi({ login: errorAnswer(401, "invalid_credentials") });
    renderAt("/staff/login");
    await logIn();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The email or the password is not correct.",
    );
    const password = screen.getByLabelText("Password");
    expect(password).toHaveValue("");
    expect(password).toHaveFocus();
    expect(screen.getByLabelText("Email")).toHaveValue("r@example.org");
  });

  it("shows the wait message on 429", async () => {
    stubApi({ login: errorAnswer(429, "rate_limited") });
    renderAt("/staff/login");
    await logIn();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "There were too many attempts. Wait a maximum of 15 minutes, then try again.",
    );
  });

  it("shows the connection message when the network fails", async () => {
    stubApi({});
    renderAt("/staff/login");
    await logIn();
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not connect.");
  });

  it("returns to the Ask page of a reader", async () => {
    const reader = { body: { ...ME, roles: [{ role: "reader", area: null }] } };
    stubApi({
      me: [NOT_LOGGED_IN, NOT_LOGGED_IN, reader],
      login: { body: { next: "done", csrf_token: "csrf-1" } },
    });
    const router = renderAt("/ask");
    await logIn();
    expect(await heading("Ask")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/ask");
  });

  it("returns to the path that the user asked for", async () => {
    stubApi({
      me: [NOT_LOGGED_IN, NOT_LOGGED_IN, { body: { ...ME, totp_passed: false } }, { body: { ...ME, totp_passed: false } }, { body: ME }],
      login: { body: { next: "totp", csrf_token: "csrf-1" } },
      "totp/verify": {},
    });
    const router = renderAt("/staff/review?state=open");
    await logIn();
    await userEvent.type(await screen.findByLabelText("6-digit code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await heading("Review")).toBeInTheDocument();
    expect(router.state.location).toMatchObject({ pathname: "/staff/review", search: "?state=open" });
  });

  it("does not go to an external path", async () => {
    stubApi({ login: { body: { next: "done", csrf_token: "c" } }, me: { body: ME } });
    const router = renderAt({ pathname: "/staff/login", state: { from: "//evil.example/staff" } });
    await logIn();
    expect(await heading("Register")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/staff/register");
  });

  it("gives the fields to a password manager and keeps the password out of storage", async () => {
    stubApi({ login: errorAnswer(401, "invalid_credentials") });
    renderAt("/staff/login");
    expect(await screen.findByLabelText("Email")).toHaveAttribute("autocomplete", "username");
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    expect(password).toHaveAttribute("type", "password");
    await logIn("secret-value-1");
    await screen.findByRole("alert");
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("secret-value-1");
  });

  it("shows one top bar, and changes the language", async () => {
    stubApi({});
    renderAt("/staff/login");
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(screen.getAllByRole("banner")).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: "हिन्दी" }));
    expect(await heading("स्टाफ़ लॉग इन")).toBeInTheDocument();
    await waitFor(() => expect(document.title).toBe("स्टाफ़ लॉग इन | Jnana Graph"));
  });
});
