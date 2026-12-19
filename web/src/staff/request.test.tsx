import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode, useState } from "react";
import { createMemoryRouter, RouterProvider, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { RequireStaff } from "./RequireStaff";
import { errorKey, useStaffRequest, useStaffUser } from "./session";
import { errorAnswer, ME, NOT_LOGGED_IN, stubApi } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const CHANGE = "/api/v1/change";

/** A small page that sends a change request, as the Task 18 pages do. */
function ChangePage() {
  const request = useStaffRequest();
  const me = useStaffUser();
  const [message, setMessage] = useState("");
  async function send() {
    try {
      await request(CHANGE, { method: "POST", body: "{}" });
      setMessage("sent");
    } catch (error) {
      setMessage(i18n.t(errorKey(error)));
    }
  }
  return (
    <>
      <p>{me.display_name}</p>
      <input aria-label="Reason" />
      <button onClick={() => void send()}>Send</button>
      <p role="alert">{message}</p>
    </>
  );
}

function Where() {
  const location = useLocation();
  return <p>{`${location.pathname} ${JSON.stringify(location.state as unknown)}`}</p>;
}

async function sendChange() {
  const router = createMemoryRouter(
    [
      { element: <RequireStaff />, children: [{ path: "/staff/review", element: <ChangePage /> }] },
      { path: "*", element: <Where /> },
    ],
    { initialEntries: ["/staff/review?state=open"] },
  );
  render(
    <StrictMode>
      <RouterProvider router={router} />
    </StrictMode>,
  );
  await userEvent.type(await screen.findByLabelText("Reason"), "my entry");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
}

describe("useStaffRequest", () => {
  it("sends a change request with an old token one time only", async () => {
    const other = { ...ME, id: "u2", display_name: "Ravi Sen", csrf_token: "csrf-2" };
    const api = stubApi({
      me: [{ body: ME }, { body: ME }, { body: other }],
      [CHANGE]: [errorAnswer(403, "csrf"), {}],
    });
    await sendChange();
    expect(
      await screen.findByText("Your session changed. Check your entry and send it again."),
    ).toBeInTheDocument();
    expect(screen.getByText("Ravi Sen")).toBeInTheDocument();
    expect(screen.getByLabelText("Reason")).toHaveValue("my entry");
    expect(api.count(CHANGE)).toBe(1);

    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("sent")).toBeInTheDocument();
    expect(new Headers(api.last(CHANGE).headers).get("X-CSRF-Token")).toBe("csrf-2");
  });

  it("goes to login with the return path on 401", async () => {
    stubApi({ me: { body: ME }, [CHANGE]: NOT_LOGGED_IN });
    await sendChange();
    expect(
      await screen.findByText(
        '/staff/login {"from":"/staff/review?state=open","reason":"required"}',
      ),
    ).toBeInTheDocument();
  });

  it("goes to login when the new session read gives 401", async () => {
    stubApi({ me: [{ body: ME }, { body: ME }, NOT_LOGGED_IN], [CHANGE]: errorAnswer(403, "csrf") });
    await sendChange();
    expect(await screen.findByText(/^\/staff\/login /)).toBeInTheDocument();
  });

  it("goes to the TOTP page with the return path on totp_required", async () => {
    stubApi({ me: { body: ME }, [CHANGE]: errorAnswer(403, "totp_required") });
    await sendChange();
    expect(
      await screen.findByText('/staff/totp {"from":"/staff/review?state=open"}'),
    ).toBeInTheDocument();
  });

  it("gives each other error to the page", async () => {
    const api = stubApi({ me: { body: ME }, [CHANGE]: errorAnswer(403, "forbidden") });
    await sendChange();
    expect(await screen.findByText(/The request did not finish/)).toBeInTheDocument();
    expect(api.count(CHANGE)).toBe(1);
  });
});
