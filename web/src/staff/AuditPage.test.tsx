import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { errorAnswer, heading, held, ME, renderAt, stubApi, withRoles, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

const ALL = "/api/v1/audit?limit=100";
const entry = (id: number, changes: object = {}) => ({
  id,
  at: "2026-12-05T10:00:00Z",
  actor_id: "u1",
  actor_role: "superadmin",
  action: "user.create",
  target_type: "user",
  target_id: `target-${id}`,
  reason: null,
  before_hash: null,
  after_hash: null,
  prev_hash: "0",
  row_hash: "1",
  ...changes,
});

function open(answers: Record<string, Answer | Answer[]> = {}, path = "/staff/audit") {
  const api = stubApi({
    me: withRoles("developer"),
    [ALL]: { body: [entry(9, { reason: "new reviewer" }), entry(8, { actor_id: null, actor_role: null })] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}

describe("AuditPage", () => {
  it("shows the entries in the sequence of the server, newest first", async () => {
    open();
    const table = await screen.findByRole("table", { name: "Audit entries" });
    const [, first, second] = within(table).getAllByRole("row");
    expect(first).toHaveTextContent("target-9");
    expect(first).toHaveTextContent("new reviewer");
    expect(first).toHaveTextContent("Dec 5, 2026");
    expect(second).toHaveTextContent("target-8");
    expect(second).toHaveTextContent("System");
    expect(second).toHaveTextContent("Not stated");
  });

  it("filters by target type and target id", async () => {
    const { api, router } = open({
      "/api/v1/audit?limit=100&target_type=file&target_id=f+1": { body: [entry(3)] },
    });
    await screen.findByRole("table");
    await userEvent.selectOptions(screen.getByLabelText("Target type"), "file");
    await userEvent.type(screen.getByLabelText("Target ID"), " f 1 ");
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));
    expect(await screen.findByText("target-3")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?target_type=file&target_id=f+1");
    expect(api.count("/api/v1/audit?limit=100&target_type=file&target_id=f+1")).toBe(1);
  });

  it("ignores the answer for an earlier filter", async () => {
    const slow = held({ body: [entry(9)] });
    open({
      [ALL]: slow.answer,
      "/api/v1/audit?limit=100&target_type=file": { body: [entry(3)] },
    });
    await userEvent.selectOptions(await screen.findByLabelText("Target type"), "file");
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));
    expect(await screen.findByText("target-3")).toBeInTheDocument();
    await slow.release();
    expect(screen.getByText("target-3")).toBeInTheDocument();
    expect(screen.queryByText("target-9")).not.toBeInTheDocument();
  });

  it("reads the filters from the URL", async () => {
    open(
      { "/api/v1/audit?limit=100&target_type=file&target_id=f1": { body: [] } },
      "/staff/audit?target_type=file&target_id=f1",
    );
    expect(await screen.findByText("No entry agrees with these filters.")).toBeInTheDocument();
    expect(screen.getByLabelText("Target type")).toHaveValue("file");
    expect(screen.getByLabelText("Target ID")).toHaveValue("f1");
  });

  it("shows an error with a retry", async () => {
    open({ [ALL]: [errorAnswer(500, "x"), errorAnswer(500, "x"), { body: [entry(1)] }] });
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("target-1")).toBeInTheDocument();
  });

  it("is not open to a reviewer", async () => {
    const { api } = open({ me: { body: ME } });
    expect(await heading("You do not have access to this page.")).toBeInTheDocument();
    expect(api.count(ALL)).toBe(0);
  });
});

describe("AuditPage names", () => {
  it("shows the name of the user with the role and the id", async () => {
    open({ [ALL]: { body: [entry(9, { actor_name: "Asha Rao" }), entry(8, { actor_name: null })] } });
    const table = await screen.findByRole("table", { name: "Audit entries" });
    const [, first, second] = within(table).getAllByRole("row");
    expect(first).toHaveTextContent("Asha Rao");
    expect(first).toHaveTextContent("SuperAdmin");
    expect(first).toHaveTextContent("u1");
    expect(second).not.toHaveTextContent("Asha Rao");
    expect(second).toHaveTextContent("SuperAdmin");
  });
});

describe("AuditPage target types", () => {
  it("has a label and a filter for each target type of the backend", async () => {
    const types = {
      page: "Page",
      translation: "Translation",
      commentary: "Commentary",
      dictionary: "Dictionary",
      node: "Knowledge item",
      link: "Link",
      forge_draft: "Forge draft",
      area: "Area",
      answer_path: "Answer path",
      test_set: "Test set",
    };
    open({ [ALL]: { body: Object.keys(types).map((target_type, id) => entry(id, { target_type })) } });
    const rows = within(await screen.findByRole("table", { name: "Audit entries" })).getAllByRole("row").slice(1);
    const filter = screen.getByLabelText("Target type");
    Object.entries(types).forEach(([type, label], index) => {
      expect(within(rows[index]).getAllByRole("cell")[2]).toHaveTextContent(`${label}target-${index}`);
      expect(within(filter).getByRole("option", { name: label })).toHaveValue(type);
    });
  });
});
