import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, held, renderAt, sentJson, stubApi, withRoles, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const USERS = "/api/v1/users";
const KEYS = "/api/v1/api-keys";
const SECRET = "jg_abcd1234_secret-value";

const user = (id: string, name: string, changes: object = {}) => ({
  id,
  email: `${id}@example.org`,
  display_name: name,
  is_active: true,
  roles: [{ role: "expert", area: "gita_yoga" }],
  ...changes,
});
const key = (id: string, name: string, revoked_at: string | null = null) => ({
  id,
  name,
  prefix: "abcd1234",
  created_at: "2026-12-05T10:00:00Z",
  revoked_at,
});

function open(answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: withRoles("superadmin"),
    [USERS]: {
      body: [
        user("u1", "Asha Rao", { roles: [{ role: "superadmin", area: null }] }),
        user("u2", "Ravi Sen"),
      ],
    },
    [KEYS]: { body: [key("k1", "Old app")] },
    ...answers,
  });
  return { api, router: renderAt("/staff/users") };
}

const row = (name: RegExp) => screen.findByRole("row", { name });
const button = (name: string | RegExp) => screen.getByRole("button", { name });

async function fillUser() {
  await userEvent.click(await screen.findByText("Add a user"));
  await userEvent.type(screen.getByLabelText("Name"), "Mira Das");
  await userEvent.type(screen.getByLabelText("Email"), "m@example.org");
  await userEvent.type(screen.getByLabelText(/^First password/), "long password 1");
}

describe("UsersPage users", () => {
  it("shows the users with their roles and areas", async () => {
    open();
    const ravi = await row(/Ravi Sen/);
    expect(ravi).toHaveTextContent("u2@example.org");
    expect(ravi).toHaveTextContent("Expert: Gita and Yoga");
    expect(ravi).toHaveTextContent("Active");
  });

  it("creates a user with role and area rows", async () => {
    const { api } = open({
      [`POST ${USERS}`]: { status: 201, body: user("u3", "Mira Das") },
    });
    await fillUser();
    const first = screen.getByRole("group", { name: "Role 1" });
    await userEvent.selectOptions(within(first).getByLabelText("Role"), "Reviewer");
    await userEvent.selectOptions(within(first).getByLabelText("Area"), "Mathematics");
    await userEvent.click(button("Add a role"));
    const second = screen.getByRole("group", { name: "Role 2" });
    await userEvent.selectOptions(within(second).getByLabelText("Role"), "Reader");
    expect(within(second).queryByLabelText("Area")).not.toBeInTheDocument();
    await userEvent.click(button("Create user"));
    expect(await screen.findByText("Mira Das is now a user.")).toBeInTheDocument();
    expect(sentJson(api, `POST ${USERS}`)).toEqual({
      display_name: "Mira Das",
      email: "m@example.org",
      password: "long password 1",
      roles: [
        { role: "reviewer", area: "mathematics" },
        { role: "reader", area: null },
      ],
    });
    expect(await row(/Mira Das/)).toBeInTheDocument();
    expect(screen.getByLabelText(/^First password/)).toHaveValue("");
  });

  it("removes a role row and keeps the focus in the form", async () => {
    open();
    await fillUser();
    await userEvent.click(button("Add a role"));
    expect(
      within(screen.getByRole("group", { name: "Role 2" })).getByLabelText("Role"),
    ).toHaveFocus();
    await userEvent.click(button("Remove role 2"));
    expect(screen.queryByRole("group", { name: "Role 2" })).not.toBeInTheDocument();
    expect(button("Add a role")).toHaveFocus();
    // A user needs one role, so the last row stays.
    expect(screen.queryByRole("button", { name: "Remove role 1" })).not.toBeInTheDocument();
  });

  it.each([
    [409, "email_exists", "A user with this email exists."],
    [422, "invalid_role", "Use each role and area pair only one time."],
    [422, "unknown", "The server did not accept an entry."],
  ])("keeps the entries after %s %s", async (status, code, text) => {
    open({ [`POST ${USERS}`]: errorAnswer(status, code) });
    await fillUser();
    await userEvent.click(button("Create user"));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByLabelText("Name")).toHaveValue("Mira Das");
  });

  it("deactivates a user after one confirmation", async () => {
    const { api } = open({
      "/api/v1/users/u2/deactivate": { body: user("u2", "Ravi Sen", { is_active: false }) },
    });
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Deactivate" }));
    expect(api.count("/api/v1/users/u2/deactivate")).toBe(0);
    expect(ravi).toHaveTextContent("Ravi Sen cannot log in after this.");
    expect(within(ravi).getByRole("button", { name: "Cancel" })).toHaveFocus();
    await userEvent.click(within(ravi).getByRole("button", { name: "Deactivate Ravi Sen" }));
    await waitFor(() => expect(ravi).toHaveTextContent("Not active"));
    expect(within(ravi).queryByRole("button", { name: /Deactivate/ })).not.toBeInTheDocument();
    expect(within(ravi).getByRole("button", { name: "Activate Ravi Sen" })).toBeInTheDocument();
    expect(api.count("/api/v1/users/u2/deactivate")).toBe(1);
    expect(screen.getByRole("heading", { level: 2, name: "Users" })).toHaveFocus();
  });

  it("cancels the confirmation", async () => {
    open();
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Deactivate" }));
    await userEvent.click(within(ravi).getByRole("button", { name: "Cancel" }));
    expect(within(ravi).getByRole("button", { name: "Deactivate" })).toHaveFocus();
    await userEvent.keyboard("{Enter}{Escape}");
    expect(within(ravi).getByRole("button", { name: "Deactivate" })).toHaveFocus();
  });

  it("keeps the confirmation when the request fails", async () => {
    open({ "/api/v1/users/u2/deactivate": errorAnswer(500, "x") });
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Deactivate" }));
    await userEvent.click(within(ravi).getByRole("button", { name: "Deactivate Ravi Sen" }));
    expect(await within(ravi).findByRole("alert")).toHaveTextContent("The request did not finish.");
    expect(within(ravi).getByRole("button", { name: "Deactivate Ravi Sen" })).toHaveFocus();
  });

  it("does not let users deactivate themselves", async () => {
    open();
    expect(within(await row(/Asha Rao/)).queryByRole("button")).not.toBeInTheDocument();
  });

  it("is not open to a developer", async () => {
    const { api } = open({ me: withRoles("developer") });
    expect(await heading("You do not have access to this page.")).toBeInTheDocument();
    expect(api.count(USERS)).toBe(0);
  });
});

describe("UsersPage API keys", () => {
  async function createKey() {
    await userEvent.type(await screen.findByLabelText("Key name"), "New app");
    await userEvent.click(button("Create API key"));
  }
  const created = {
    [`POST ${KEYS}`]: { status: 201, body: { id: "k2", key: SECRET } },
    [KEYS]: [
      { body: [key("k1", "Old app")] },
      { body: [key("k1", "Old app")] },
      { body: [key("k1", "Old app"), key("k2", "New app")] },
    ],
  };

  it("shows key once", async () => {
    const log = vi.spyOn(console, "log");
    const { router } = open(created);
    await createKey();
    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    expect(
      screen.getByText("Copy this key now. You cannot see it again."),
    ).toBeInTheDocument();
    expect(await row(/New app/)).not.toHaveTextContent(SECRET);
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain(SECRET);
    expect(log).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    await heading("Review");
    await router.navigate("/staff/users");
    expect(await row(/New app/)).toBeInTheDocument();
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
  });

  it("copies the key and says so", async () => {
    open(created);
    const writeText = vi.fn(async () => {});
    await createKey();
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    await userEvent.click(await screen.findByRole("button", { name: "Copy key" }));
    expect(writeText).toHaveBeenCalledWith(SECRET);
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });

  it("tells the user to copy by hand when the browser refuses", async () => {
    open(created);
    await createKey();
    vi.stubGlobal("navigator", {});
    await userEvent.click(await screen.findByRole("button", { name: "Copy key" }));
    expect(await screen.findByText(/Select the key, then copy it/)).toBeInTheDocument();
    expect(screen.getByText(SECRET)).toBeInTheDocument();
  });

  it("removes the key from the page when the user closes it", async () => {
    open(created);
    await createKey();
    await userEvent.click(await screen.findByRole("button", { name: "Hide key" }));
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Key name")).toHaveFocus();
  });

  it("clears the key when the page hides, so that Back cannot show it", async () => {
    open(created);
    await createKey();
    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    fireEvent(window, new Event("pagehide"));
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
    expect(screen.queryByText(/Copy this key now/)).not.toBeInTheDocument();
  });

  it("does not show a key that comes after the page was hidden", async () => {
    const slow = held({ status: 201, body: { id: "k2", key: SECRET } });
    open({ ...created, [`POST ${KEYS}`]: slow.answer });
    await createKey();
    fireEvent(window, new Event("pagehide"));
    await slow.release();
    await screen.findByText(/New app/);
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
  });

  it("shows a new key again after the page is shown from the Back cache", async () => {
    open(created);
    fireEvent(window, new Event("pagehide"));
    fireEvent(window, new Event("pageshow"));
    await createKey();
    expect(await screen.findByText(SECRET)).toBeInTheDocument();
  });

  it("keeps the new key on the page when the key list does not load again", async () => {
    open({
      ...created,
      [KEYS]: [{ body: [key("k1", "Old app")] }, { body: [key("k1", "Old app")] }, errorAnswer(500, "x")],
    });
    await createKey();
    expect(await screen.findByText(SECRET)).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("The request did not finish.");
    expect(await row(/Old app/)).toBeInTheDocument();
  });

  it("revokes a key after one confirmation", async () => {
    const { api } = open({
      "/api/v1/api-keys/k1/revoke": { body: key("k1", "Old app", "2026-12-06T10:00:00Z") },
    });
    const old = await row(/Old app/);
    await userEvent.click(within(old).getByRole("button", { name: "Revoke" }));
    expect(api.count("/api/v1/api-keys/k1/revoke")).toBe(0);
    await userEvent.click(within(old).getByRole("button", { name: "Revoke Old app" }));
    await waitFor(() => expect(old).toHaveTextContent("Revoked"));
    expect(old).toHaveTextContent("Dec 6, 2026");
    expect(within(old).queryByRole("button")).not.toBeInTheDocument();
  });

  it("says that there are no keys", async () => {
    open({ [KEYS]: { body: [] } });
    expect(await screen.findByText("There are no API keys yet.")).toBeInTheDocument();
  });
});

describe("UsersPage roles and activation", () => {
  const ROLES = "/api/v1/users/u2/roles";

  it("changes the roles of a user", async () => {
    const { api } = open({
      [`PUT ${ROLES}`]: {
        body: user("u2", "Ravi Sen", { roles: [{ role: "reviewer", area: "mathematics" }] }),
      },
    });
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Change roles of Ravi Sen" }));
    const form = screen.getByRole("form", { name: "Roles of Ravi Sen" });
    const first = within(form).getByRole("group", { name: "Role 1" });
    // The form starts with the roles that the user has now.
    expect(within(first).getByLabelText("Role")).toHaveValue("expert");
    expect(within(first).getByLabelText("Area")).toHaveValue("gita_yoga");
    await userEvent.selectOptions(within(first).getByLabelText("Role"), "Reviewer");
    await userEvent.selectOptions(within(first).getByLabelText("Area"), "Mathematics");
    await userEvent.click(within(form).getByRole("button", { name: "Save roles" }));
    expect(await screen.findByText("The roles of Ravi Sen are saved.")).toBeInTheDocument();
    expect(sentJson(api, `PUT ${ROLES}`)).toEqual({ roles: [{ role: "reviewer", area: "mathematics" }] });
    expect(await row(/Ravi Sen/)).toHaveTextContent("Reviewer: Mathematics");
    expect(screen.queryByRole("form", { name: "Roles of Ravi Sen" })).not.toBeInTheDocument();
  });

  it("shows the error and keeps the form when the server refuses a role", async () => {
    open({ [`PUT ${ROLES}`]: errorAnswer(422, "invalid_role") });
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Change roles of Ravi Sen" }));
    const form = screen.getByRole("form", { name: "Roles of Ravi Sen" });
    await userEvent.click(within(form).getByRole("button", { name: "Save roles" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("A role is not correct.");
  });

  it("closes the form with Cancel and does not send a request", async () => {
    const { api } = open();
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Change roles of Ravi Sen" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("form", { name: "Roles of Ravi Sen" })).not.toBeInTheDocument();
    expect(api.count(`PUT ${ROLES}`)).toBe(0);
  });

  it("does not offer a role change for the own user", async () => {
    open();
    expect(
      within(await row(/Asha Rao/)).queryByRole("button", { name: /Change roles/ }),
    ).not.toBeInTheDocument();
  });

  it("activates a user again", async () => {
    const { api } = open({
      [USERS]: { body: [user("u1", "Asha Rao", { roles: [{ role: "superadmin", area: null }] }), user("u2", "Ravi Sen", { is_active: false })] },
      "POST /api/v1/users/u2/activate": { body: user("u2", "Ravi Sen") },
    });
    const ravi = await row(/Ravi Sen/);
    expect(ravi).toHaveTextContent("Not active");
    expect(within(ravi).queryByRole("button", { name: /Deactivate/ })).not.toBeInTheDocument();
    await userEvent.click(within(ravi).getByRole("button", { name: "Activate Ravi Sen" }));
    await waitFor(() => expect(ravi).toHaveTextContent("Active"));
    expect(ravi).not.toHaveTextContent("Not active");
    expect(api.count("POST /api/v1/users/u2/activate")).toBe(1);
    expect(within(ravi).getByRole("button", { name: "Deactivate" })).toBeInTheDocument();
  });

  it("shows the error when the activation fails", async () => {
    open({
      [USERS]: { body: [user("u1", "Asha Rao", { roles: [{ role: "superadmin", area: null }] }), user("u2", "Ravi Sen", { is_active: false })] },
      "POST /api/v1/users/u2/activate": errorAnswer(500, "x"),
    });
    const ravi = await row(/Ravi Sen/);
    await userEvent.click(within(ravi).getByRole("button", { name: "Activate Ravi Sen" }));
    expect(await within(ravi).findByRole("alert")).toHaveTextContent("The request did not finish.");
  });
});

describe("UsersPage hidden key", () => {
  it("tells the user when the key came while the page was hidden", async () => {
    const slow = held({ status: 201, body: { id: "k2", key: SECRET } });
    open({ [`POST ${KEYS}`]: slow.answer });
    await userEvent.type(await screen.findByLabelText("Key name"), "New app");
    await userEvent.click(button("Create API key"));
    fireEvent(window, new Event("pagehide"));
    await slow.release();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The page was hidden when the key came. The page cannot show it. Revoke the key. Then create a new key.",
    );
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
  });
});
