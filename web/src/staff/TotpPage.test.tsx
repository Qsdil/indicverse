import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, renderAt, stubApi } from "./test-utils";

const SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><path d="M0 0h9"/></svg>';
const ENROLLED = {
  body: {
    otpauth_uri: "otpauth://totp/Jnana%20Graph:r%40example.org?secret=ABCDEFGHIJ234567&issuer=Jnana%20Graph",
    qr_svg: SVG,
  },
};
const toVerify = { body: { ...ME, totp_passed: false } };
const toEnroll = { body: { ...ME, totp_enabled: false, totp_passed: false } };

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const code = () => screen.findByLabelText("6-digit code");

async function sendCode(value = "123456") {
  await userEvent.type(await code(), value);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
}

describe("TotpPage", () => {
  it("enrols one time in StrictMode, and shows the QR image and the key", async () => {
    const api = stubApi({ me: toEnroll, "totp/enroll": ENROLLED });
    renderAt("/staff/totp");
    const image = await screen.findByRole("img", { name: "QR code for your authenticator app" });
    expect(image).toHaveAttribute("src", `data:image/svg+xml,${encodeURIComponent(SVG)}`);
    expect(screen.getByText("ABCD EFGH IJ23 4567")).toBeInTheDocument();
    expect(await heading("Set up your authenticator app")).toBeInTheDocument();
    expect(api.count("totp/enroll")).toBe(1);
  });

  it("confirms the new secret with the CSRF token from /auth/me", async () => {
    const api = stubApi({
      me: [toEnroll, toEnroll, { body: ME }],
      "totp/enroll": ENROLLED,
      "totp/confirm": {},
    });
    renderAt("/staff/totp");
    await sendCode();
    expect(await heading("Register")).toBeInTheDocument();
    expect(JSON.parse(api.last("totp/confirm").body as string)).toEqual({ code: "123456" });
    expect(new Headers(api.last("totp/confirm").headers).get("X-CSRF-Token")).toBe("csrf-1");
  });

  it("tells the user to delete the entry of an earlier QR code", async () => {
    const help = "If you scanned an earlier QR code, delete that entry in the app. Then scan this code.";
    stubApi({
      me: toEnroll,
      "totp/enroll": ENROLLED,
      "totp/confirm": errorAnswer(400, "invalid_code"),
    });
    renderAt("/staff/totp");
    expect(await screen.findByText(help)).toBeInTheDocument();
    expect(await heading("Set up your authenticator app")).toHaveFocus();
    await sendCode();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The code is not correct, or you used it before.");
    expect(alert).toHaveTextContent(help);
  });

  it("lets the user log out", async () => {
    const api = stubApi({ me: toVerify, logout: {} });
    renderAt("/staff/totp");
    await code();
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(api.count("logout")).toBe(1);
  });

  it("keeps the code and sends it one time when the session changed", async () => {
    const api = stubApi({
      me: [toVerify, toVerify, { body: { ...toVerify.body, csrf_token: "csrf-2" } }],
      "totp/verify": [errorAnswer(403, "csrf"), errorAnswer(400, "invalid_code")],
    });
    renderAt("/staff/totp");
    await sendCode();
    expect(await screen.findByRole("alert")).toHaveTextContent("Your session changed.");
    expect(await code()).toHaveValue("123456");
    expect(api.count("totp/verify")).toBe(1);
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(api.count("totp/verify")).toBe(2));
    expect(new Headers(api.last("totp/verify").headers).get("X-CSRF-Token")).toBe("csrf-2");
  });

  it("starts a new set-up when the session has a different user", async () => {
    const other = { ...toEnroll.body, id: "u2", display_name: "Ravi Sen", csrf_token: "csrf-2" };
    const api = stubApi({
      me: [toEnroll, toEnroll, { body: other }],
      "totp/enroll": [
        ENROLLED,
        { body: { ...ENROLLED.body, otpauth_uri: "otpauth://totp/x?secret=ZZZZYYYY" } },
      ],
      "totp/confirm": errorAnswer(403, "csrf"),
    });
    renderAt("/staff/totp");
    await sendCode();
    expect(await screen.findByText("ZZZZ YYYY")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Your session changed.");
    expect(within(screen.getByRole("banner")).getByText("Ravi Sen")).toBeInTheDocument();
    expect(api.count("totp/confirm")).toBe(1);
  });

  it("tells about the session, not the entry, when the first enrol request has an old token", async () => {
    stubApi({ me: [toEnroll, toEnroll], "totp/enroll": errorAnswer(403, "csrf") });
    renderAt("/staff/totp");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Your session changed.");
    expect(alert).not.toHaveTextContent("Check your entry");
  });

  it("does not enrol a user who has TOTP", async () => {
    const api = stubApi({ me: toVerify });
    renderAt("/staff/totp");
    const field = await code();
    expect(field).toHaveFocus();
    expect(field).toHaveAttribute("autocomplete", "one-time-code");
    expect(field).toHaveAttribute("inputmode", "numeric");
    expect(api.count("totp/enroll")).toBe(0);
  });

  it("keeps the page and clears the field on a wrong code", async () => {
    const api = stubApi({ me: toVerify, "totp/verify": errorAnswer(400, "invalid_code") });
    renderAt("/staff/totp");
    await sendCode();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The code is not correct, or you used it before.",
    );
    expect(await code()).toHaveValue("");
    expect(await code()).toHaveFocus();
    expect(await code()).toBeInvalid();
    expect(api.count("totp/verify")).toBe(1);
  });

  it("goes to login with a message when the session is closed", async () => {
    stubApi({ me: toVerify, "totp/verify": errorAnswer(401, "session_closed") });
    renderAt("/staff/totp");
    await sendCode();
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("There were too many wrong codes.");
  });

  it("goes to login with a message when the session ended", async () => {
    stubApi({ me: toVerify, "totp/verify": NOT_LOGGED_IN });
    renderAt("/staff/totp");
    await sendCode();
    expect(await heading("Staff log in")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("You are not logged in.");
  });

  it("goes to login when the session ends before the set-up", async () => {
    stubApi({ me: toEnroll, "totp/enroll": NOT_LOGGED_IN });
    renderAt("/staff/totp");
    expect(await heading("Staff log in")).toBeInTheDocument();
  });

  it("shows the wait message on 429", async () => {
    stubApi({ me: toVerify, "totp/verify": errorAnswer(429, "rate_limited") });
    renderAt("/staff/totp");
    await sendCode();
    expect(await screen.findByRole("alert")).toHaveTextContent("Wait a maximum of 15 minutes");
  });

  it("accepts a pasted code with a space and needs 6 digits", async () => {
    stubApi({ me: toVerify });
    renderAt("/staff/totp");
    await userEvent.click(await code());
    await userEvent.paste("12a 34");
    expect(await code()).toHaveValue("1234");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    await userEvent.clear(await code());
    await userEvent.paste("123 456");
    expect(await code()).toHaveValue("123456");
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
  });

  it("offers a second try when the set-up does not start", async () => {
    const api = stubApi({
      me: toEnroll,
      "totp/enroll": [errorAnswer(500, "server"), ENROLLED],
    });
    renderAt("/staff/totp");
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("img")).toBeInTheDocument();
    expect(api.count("totp/enroll")).toBe(2);
  });

  it("changes to verify when a different tab completed the set-up", async () => {
    stubApi({
      me: [toEnroll, toEnroll, toVerify],
      "totp/enroll": ENROLLED,
      "totp/confirm": errorAnswer(409, "already_enrolled"),
    });
    renderAt("/staff/totp");
    await sendCode();
    expect(await heading("Enter your code")).toBeInTheDocument();
  });

  it("leaves the page when the check is already passed", async () => {
    stubApi({ me: { body: ME } });
    renderAt({ pathname: "/staff/totp", state: { from: "/staff/review" } });
    expect(await heading("Review")).toBeInTheDocument();
  });

  it("does not set up TOTP for a reader", async () => {
    const reader = { ...ME, roles: [{ role: "reader", area: null }], totp_enabled: false, totp_passed: false };
    const api = stubApi({ me: { body: reader } });
    renderAt("/staff/totp");
    expect(await screen.findByText("You do not have access to the staff pages.")).toBeInTheDocument();
    expect(api.count("totp/enroll")).toBe(0);
  });
});
