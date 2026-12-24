import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "../../i18n";
import { errorAnswer, renderAt, sentJson, stubApi, withRoles } from "../test-utils";

const PATH = "/api/v1/notifications";
const notice = {
  id: "m1",
  kind: "reference_deleted",
  data: { bin_id: "b1", item_type: "passage", item_id: "p1", ref: "BG 2.47", rules: 2 },
  created_at: "2026-12-20T10:00:00Z",
  read_at: null as string | null,
};

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

it("shows the notices in the staff bar, and closes with Escape", async () => {
  stubApi({ me: withRoles("superadmin"), [PATH]: { body: [notice] } });
  renderAt("/staff/register");
  const button = await screen.findByRole("button", { name: "Notices: 1" });
  expect(button).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(button);
  const list = screen.getByRole("list", { name: "Notices" });
  expect(list).toHaveTextContent("A person deleted BG 2.47. Rules that this changes: 2.");
  expect(within(list).getByRole("link", { name: "Open the bin" })).toHaveAttribute("href", "/staff/bin");
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("list", { name: "Notices" })).toBeNull();
  expect(button).toHaveFocus();
});

it("sends an expert to the rule updates", async () => {
  stubApi({ me: withRoles("expert"), [PATH]: { body: [notice] } });
  renderAt("/staff/register");
  await userEvent.click(await screen.findByRole("button", { name: "Notices: 1" }));
  expect(screen.getByRole("link", { name: "Open the rule updates" })).toHaveAttribute("href", "/staff/updates");
});

it("counts only the new notices, and marks them as read", async () => {
  const read = { ...notice, id: "m0", read_at: "2026-12-21T10:00:00Z" };
  const api = stubApi({
    me: withRoles("superadmin"),
    [PATH]: { body: [notice, read] },
    [`POST ${PATH}/read`]: { body: [{ ...notice, read_at: "2026-12-22T10:00:00Z" }, read] },
  });
  renderAt("/staff/register");
  await userEvent.click(await screen.findByRole("button", { name: "Notices: 1" }));
  const items = within(screen.getByRole("list", { name: "Notices" })).getAllByRole("listitem");
  expect(items[0]).toHaveTextContent("New");
  expect(items[1]).not.toHaveTextContent("New");
  await userEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
  expect(await screen.findByRole("button", { name: "Notices: 0" })).toBeInTheDocument();
  expect(sentJson(api, `POST ${PATH}/read`)).toEqual({ ids: ["m1"] });
  expect(within(screen.getByRole("list", { name: "Notices" })).getAllByRole("listitem")).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "Mark all as read" })).toBeNull();
});

it("tells that the server did not mark the notices", async () => {
  stubApi({ me: withRoles("superadmin"), [PATH]: { body: [notice] }, [`POST ${PATH}/read`]: errorAnswer(500, "server") });
  renderAt("/staff/register");
  await userEvent.click(await screen.findByRole("button", { name: "Notices: 1" }));
  await userEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Notices: 1" })).toBeInTheDocument();
});
