import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { dataStep, procedureData, ruleData, textLine } from "./forge-test-data";
import { errorAnswer, heading, held, NOT_LOGGED_IN, refusedAt, renderAt, sentJson, stubApi, withRoles, type Answer } from "./test-utils";

const LIST = "/api/v1/rule-updates?offset=0";
const RULE = "/api/v1/knowledge/RULE-0001";
const DECIDE = "POST /api/v1/rule-updates/up1/decision";

const draft = (version: number, text: string) => ({
  version,
  label: "Work and its fruit",
  data: ruleData({ do: textLine(text) }),
  status: "draft",
  tests: [],
  judgement_needed: false,
  review_item_id: null,
  source_passage_ids: [],
});
const update = (change: object = {}) => ({
  id: "up1",
  code: "RULE-0001",
  area: "mathematics",
  trigger: "expert_note",
  kind: "narrows",
  evidence: { text: "The teacher narrows this rule." },
  decision: null,
  reason: null,
  at: "2026-12-20T10:00:00Z",
  removal: null,
  old: { version: 2, label: "Work and its fruit", data: ruleData(), status: "released", tests: [] },
  new: draft(3, "Do one task."),
  ...change,
});
const node = (version: number, status: string) => ({
  item_id: "n1",
  version,
  type: "rule",
  code: "RULE-0001",
  label: "Work and its fruit",
  data: ruleData(),
  area: "mathematics",
  status,
  library: "shared",
  owner_id: null,
  created_by: "u9",
  created_at: "2026-12-20T10:00:00Z",
  reason: null,
  had_release: status !== "draft" && status !== "rejected",
  judgement_needed: false,
  review_item_id: null,
  source_passage_ids: [],
  safety_flags: [],
});
const detail = (...statuses: string[]) => ({
  body: { code: "RULE-0001", item_id: "n1", versions: statuses.map((status, i) => node(i + 1, status)), links: [] },
});

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

function open(path = "/staff/updates?id=up1", answers: Record<string, Answer | Answer[]> = {}, role = "reviewer") {
  const api = stubApi({
    me: withRoles(role),
    [LIST]: { body: [update()] },
    [RULE]: detail("replaced", "released", "draft"),
    "/api/v1/passages/p1/versions": { body: [{ ref: "BG 2.47", text_dev: "कर्म", iast: "karma", status: "released", version: 1 }] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}
const click = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));
const radio = (name: string) => screen.findByRole("radio", { name });
const reason = () => screen.getByRole("textbox", { name: "Reason for the decision (optional)" });

describe("RuleUpdatePage", () => {
  it("shows old and new side by side", async () => {
    open();
    await heading("Rule updates");
    const old = await screen.findByRole("region", { name: "Active version 2" });
    const next = screen.getByRole("region", { name: "Proposed version 3" });
    expect(old).toHaveTextContent("Do the next task.");
    expect(next).toHaveTextContent("Do one task.");
    expect(old).toHaveTextContent("A language model possibly wrote this text.");
    expect(next).toHaveTextContent("A language model possibly wrote this text.");
    expect(screen.getByText("Changed parts: Do")).toBeInTheDocument();
    expect(screen.getByText("The teacher narrows this rule.")).toBeInTheDocument();
    expect(screen.getByText("Version 2 has no test results.")).toBeInTheDocument();
    expect(screen.getByText("Version 3 has no test results.")).toBeInTheDocument();
  });

  it("removed reference is a struck row", async () => {
    open("/staff/updates?id=up1", {
      [LIST]: { body: [update({ trigger: "reference_removed", kind: "replaces_source_text", evidence: { passage_item_id: "p1", bin_id: "b1" }, new: null, removal: { bin_id: "b1", ref: "BG 2.47", reason: "Wrong edition", at: "2026-12-19T10:00:00Z" } })] },
    });
    const list = await screen.findByRole("list", { name: "Removed references" });
    expect((await within(list).findByText("BG 2.47")).closest("s")).not.toBeNull();
    expect(list).toHaveTextContent("Reference removed");
    expect(list).toHaveTextContent("Reason: Wrong edition");
    expect(list.querySelector("time")).toHaveAttribute("dateTime", "2026-12-19T10:00:00Z");
  });

  it("tells what each of the five choices does, and sends the decision", async () => {
    const { api } = open("/staff/updates?id=up1", { [DECIDE]: { body: update({ decision: "reject" }) } });
    for (const name of ["Accept the draft", "Change the draft", "Reject the update", "Keep both rules", "Ask an expert"]) {
      expect(await radio(name)).toHaveAccessibleDescription(/.+/);
    }
    await userEvent.click(await radio("Reject the update"));
    await userEvent.type(reason(), "Not supported");
    await click("Record the decision");
    await waitFor(() => expect(sentJson(api, DECIDE)).toEqual({ decision: "reject", draft_version: 3, reason: "Not supported" }));
    expect(await screen.findByText("The decision on RULE-0001 is saved.")).toHaveAttribute("role", "status");
  });

  it("sends the changed data with the choice to change the draft", async () => {
    const { api } = open("/staff/updates?id=up1", { [DECIDE]: { body: update({ decision: "edit" }) } });
    await userEvent.click(await radio("Change the draft"));
    const line = await screen.findByRole("group", { name: "Do" });
    await userEvent.type(within(line).getByRole("textbox"), " Today.");
    await click("Record the decision");
    await waitFor(() =>
      expect(sentJson(api, DECIDE)).toEqual({
        decision: "edit",
        draft_version: 3,
        reason: null,
        data: ruleData({ do: textLine("Do one task. Today.") }),
      }),
    );
  });

  it("adds a verse with the button and with Enter, and sends no decision", async () => {
    const place = "/api/v1/reading/GITA?limit=1&chapter=2&verse=48";
    const { api } = open("/staff/updates?id=up1", {
      "/api/v1/editions": { body: [{ code: "GITA", title: "Gita" }] },
      [place]: { body: { items: [{ item_id: "p2", ref: "BG 2.48", chapter: 2, verse: 48, status: "released" }] } },
      [DECIDE]: { body: update({ decision: "edit" }) },
    });
    await userEvent.click(await radio("Change the draft"));
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Edition" }), "GITA");
    await userEvent.type(screen.getByRole("textbox", { name: "Chapter" }), "2");
    await userEvent.type(screen.getByRole("textbox", { name: "Verse" }), "48");
    await click("Add the verse");
    await waitFor(() => expect(api.count(place)).toBe(1));
    expect(api.count(DECIDE)).toBe(0);
    expect(await screen.findByText("BG 2.48 is added.")).toBeInTheDocument();
    for (const [index, name] of ["Chapter", "Verse"].entries()) {
      await userEvent.type(screen.getByRole("textbox", { name }), "{Enter}");
      await waitFor(() => expect(api.count(place)).toBe(index + 2));
    }
    expect(api.count(DECIDE)).toBe(0);
    expect(document.querySelector("form form")).toBeNull();
  });

  describe("a newer draft on the server", () => {
    const newer = update({
      new: draft(4, "Do two tasks."),
    });
    /** Write a text for version 3, and open the page again with version 4. */
    async function openNewer(answers: Record<string, Answer> = {}) {
      open();
      await userEvent.click(await radio("Change the draft"));
      await userEvent.type(within(await screen.findByRole("group", { name: "Do" })).getByRole("textbox"), " My text.");
      await userEvent.type(reason(), "Good");
      cleanup();
      return open("/staff/updates?id=up1", { [LIST]: { body: [newer] }, ...answers });
    }

    it("shows the two texts, and sends nothing before the user selects one", async () => {
      const { api } = await openNewer({ [DECIDE]: { body: update({ decision: "edit" }) } });
      const box = await screen.findByRole("region", { name: "The draft changed" });
      expect(box).toHaveTextContent("Do two tasks.");
      expect(box).toHaveTextContent("Do one task. My text.");
      expect(reason()).toHaveValue("Good");
      expect(await radio("Change the draft")).not.toBeChecked();
      expect(await radio("Accept the draft")).toBeDisabled();
      await click("Record the decision");
      expect(api.count(DECIDE)).toBe(0);
      await click("Use my text");
      expect(screen.queryByRole("region", { name: "The draft changed" })).toBeNull();
      await userEvent.click(await radio("Change the draft"));
      await click("Record the decision");
      await waitFor(() =>
        expect(sentJson(api, DECIDE)).toEqual({
          decision: "edit",
          draft_version: 4,
          reason: "Good",
          data: ruleData({ do: textLine("Do one task. My text.") }),
        }),
      );
    });

    it("can use the newer draft", async () => {
      await openNewer();
      await click("Use version 4, and delete my text");
      await userEvent.click(await radio("Change the draft"));
      const line = await screen.findByRole("group", { name: "Do" });
      expect(within(line).getByRole("textbox")).toHaveValue("Do two tasks.");
      expect(reason()).toHaveValue("Good");
    });

    it("does not keep a choice for a draft that the user did not read", async () => {
      open("/staff/updates?id=up1", {
        [LIST]: [{ body: [update()] }, { body: [update()] }, { body: [newer] }],
        [DECIDE]: errorAnswer(409, "stale_version"),
      });
      await userEvent.click(await radio("Accept the draft"));
      await userEvent.type(reason(), "Good");
      await click("Record the decision");
      expect(await screen.findByRole("region", { name: "Proposed version 4" })).toBeInTheDocument();
      expect(await radio("Accept the draft")).not.toBeChecked();
      expect(screen.getByText(/The draft changed. Read version 4/)).toBeInTheDocument();
      expect(reason()).toHaveValue("Good");
    });
  });

  it("removes the old choices after a decision of a different person, and keeps the text", async () => {
    const { api } = open("/staff/updates?id=up1", {
      [LIST]: [{ body: [update()] }, { body: [update()] }, { body: [] }],
      [DECIDE]: errorAnswer(409, "already_decided"),
    });
    await userEvent.click(await radio("Change the draft"));
    await userEvent.type(within(await screen.findByRole("group", { name: "Do" })).getByRole("textbox"), " My text.");
    await userEvent.type(reason(), "Good");
    await click("Record the decision");
    const mine = await screen.findByRole("region", { name: "Your text" });
    expect(mine).toHaveTextContent("Do one task. My text.");
    expect(mine).toHaveTextContent("Good");
    expect(screen.getByRole("alert")).toHaveTextContent("A different person decided on this update.");
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("button", { name: "Record the decision" })).toBeNull();
    expect(api.count(DECIDE)).toBe(1);
  });

  it("keeps the reason after a conflict and after an ended session", async () => {
    const { router } = open("/staff/updates?id=up1", { [DECIDE]: [errorAnswer(409, "already_decided"), NOT_LOGGED_IN] });
    await userEvent.click(await radio("Accept the draft"));
    await userEvent.type(reason(), "Good");
    await click("Record the decision");
    expect(await screen.findByRole("alert")).toHaveTextContent("A different person decided on this update.");
    expect(reason()).toHaveValue("Good");
    await click("Record the decision");
    expect(await heading("Staff log in")).toBeInTheDocument();
    await router.navigate("/staff/updates?id=up1");
    expect(await screen.findByRole("textbox", { name: "Reason for the decision (optional)" })).toHaveValue("Good");
    expect(await radio("Accept the draft")).toBeChecked();
  });

  it("shows the newest test results of each version", async () => {
    const run = { run_id: "t1", set: "engine", set_version: 2, status: "failed", at: "2026-12-18T10:00:00Z", cases: 5, passed: 4, failed: ["fear-3"] };
    const old = { ...update().old, tests: [run] };
    open("/staff/updates?id=up1", { [LIST]: { body: [update({ old })] } });
    const list = await screen.findByRole("list", { name: "Test results of version 2" });
    expect(list).toHaveTextContent("engine, version 2");
    expect(list).toHaveTextContent("Failed");
    expect(list).toHaveTextContent("4 of 5 cases agree");
    expect(list).toHaveTextContent("Cases that do not agree: fear-3");
  });

  it("sends null for an update with no draft", async () => {
    const { api } = open("/staff/updates?id=up1", { [LIST]: { body: [update({ new: null })] }, [DECIDE]: { body: {} } });
    await userEvent.click(await radio("Reject the update"));
    await click("Record the decision");
    await waitFor(() => expect(sentJson(api, DECIDE)).toEqual({ decision: "reject", draft_version: null, reason: null }));
  });

  describe("a rule that a delete stopped", () => {
    const stopped = update({ old: { ...update().old, status: "suspended" }, new: null });

    it("gives no choices, and tells what a person can do", async () => {
      open("/staff/updates?id=up1", { [LIST]: { body: [stopped] }, [RULE]: detail("replaced", "suspended") });
      expect(await screen.findByText(/A delete of a source stopped this rule/)).toBeInTheDocument();
      expect(screen.queryByRole("radio")).toBeNull();
      expect(screen.getByRole("region", { name: "Updates that wait" })).toHaveTextContent("Stopped");
      expect(screen.getByRole("link", { name: "Open the rule in the knowledge library" })).toHaveAttribute("href", "/staff/knowledge?code=RULE-0001");
    });

    it("keeps the text that the user wrote before", async () => {
      open("/staff/updates?id=up1", {
        [LIST]: [{ body: [update()] }, { body: [update()] }, { body: [stopped] }],
        [DECIDE]: errorAnswer(409, "stale_version"),
      });
      await userEvent.click(await radio("Change the draft"));
      await userEvent.type(within(await screen.findByRole("group", { name: "Do" })).getByRole("textbox"), " My text.");
      await userEvent.type(reason(), "Good");
      await click("Record the decision");
      const mine = await screen.findByRole("region", { name: "Your text" });
      expect(mine).toHaveTextContent("Do one task. My text.");
      expect(mine).toHaveTextContent("Good");
      expect(screen.queryByRole("radio")).toBeNull();
    });
  });

  describe("a draft that waits for a judgement", () => {
    const hidden = { ...draft(3, ""), label: null, data: null, judgement_needed: true, review_item_id: "r4", source_passage_ids: ["p1"] };
    const waits = update({ evidence: { text: null }, new: hidden });
    const JUDGE = "/api/v1/review/r4/judgement";
    const FIELD = { name: "Your judgement of the verses" };

    it("shows the verses, and opens the choices only after the stored judgement", async () => {
      const { api } = open("/staff/updates?id=up1", {
        [LIST]: [{ body: [waits] }, { body: [waits] }, { body: [update()] }],
        [JUDGE]: { body: {} },
        [DECIDE]: { body: {} },
      });
      const field = await screen.findByRole("textbox", FIELD);
      expect(screen.getByText("कर्म")).toBeInTheDocument();
      expect(screen.queryByRole("radio")).toBeNull();
      expect(screen.queryByRole("region", { name: "Proposed version 3" })).toBeNull();
      expect(screen.getByText("The new information shows after your judgement.")).toBeInTheDocument();
      await userEvent.type(field, "Act.");
      await click("Record the judgement and show the text");
      expect(await screen.findByRole("region", { name: "Proposed version 3" })).toHaveTextContent("Do one task.");
      expect(sentJson(api, JUDGE)).toEqual({ judgement: "Act." });
      await userEvent.click(await radio("Accept the draft"));
      await click("Record the decision");
      await waitFor(() => expect(sentJson(api, DECIDE)).toEqual({ decision: "accept", draft_version: 3, reason: null }));
    });

    const VERSES = "/api/v1/passages/p1/versions";
    const verses = { body: [{ ref: "BG 2.47", text_dev: "कर्म", iast: "karma", status: "released", version: 1 }] };

    it("does not show the judgement form while the verses load", async () => {
      const slow = held(verses);
      open("/staff/updates?id=up1", { [LIST]: { body: [waits] }, [VERSES]: slow.answer });
      expect(await screen.findByRole("region", { name: "Source verses" })).toBeInTheDocument();
      expect(screen.queryByRole("textbox", FIELD)).toBeNull();
      await slow.release();
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
    });

    it("shows the judgement form only after a verse load with success", async () => {
      const failed = errorAnswer(500, "server_error");
      // StrictMode reads two times at the start.
      open("/staff/updates?id=up1", { [LIST]: { body: [waits] }, [VERSES]: [failed, failed, verses] });
      const retry = await screen.findByRole("button", { name: "Try again" });
      expect(screen.queryByRole("textbox", FIELD)).toBeNull();
      await userEvent.click(retry);
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
      expect(screen.getByText("कर्म")).toBeInTheDocument();
    });

    it("shows the judgement form for an update with no source verse", async () => {
      const none = update({
        evidence: { text: null },
        old: { ...update().old, data: ruleData({ what: textLine("Act."), why: textLine("Act."), evidence_groups: [] }) },
        new: { ...hidden, source_passage_ids: [] },
      });
      open("/staff/updates?id=up1", { [LIST]: { body: [none] } });
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
      expect(screen.getByText("This item has no source verse.")).toBeInTheDocument();
    });

    it("keeps the text of the user if a newer draft needs a judgement", async () => {
      const newer = update({ new: { ...hidden, version: 4 } });
      open("/staff/updates?id=up1", {
        [LIST]: [{ body: [update()] }, { body: [update()] }, { body: [newer] }, { body: [update({ new: draft(4, "Do two tasks.") })] }],
        [DECIDE]: errorAnswer(409, "stale_version"),
        [JUDGE]: { body: {} },
      });
      await userEvent.click(await radio("Change the draft"));
      await userEvent.type(within(await screen.findByRole("group", { name: "Do" })).getByRole("textbox"), " My text.");
      await click("Record the decision");
      expect(await screen.findByRole("region", { name: "Your text" })).toHaveTextContent("Do one task. My text.");
      expect(screen.queryByRole("radio")).toBeNull();
      await userEvent.type(await screen.findByRole("textbox", FIELD), "Act.");
      await click("Record the judgement and show the text");
      const box = await screen.findByRole("region", { name: "The draft changed" });
      expect(box).toHaveTextContent("Do two tasks.");
      expect(box).toHaveTextContent("Do one task. My text.");
    });

    it("loads the update again if the server needs a judgement", async () => {
      open("/staff/updates?id=up1", {
        [LIST]: [{ body: [update()] }, { body: [update()] }, { body: [waits] }],
        [DECIDE]: errorAnswer(409, "judgement_required"),
      });
      await userEvent.click(await radio("Accept the draft"));
      await click("Record the decision");
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
      expect(screen.queryByRole("region", { name: "Proposed version 3" })).toBeNull();
    });
  });

  it("does not give the choices to a developer", async () => {
    open("/staff/updates?id=up1", {}, "developer");
    expect(await screen.findByText("Your role does not permit a decision in this area.")).toBeInTheDocument();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("button", { name: "Suspend the rule" })).toBeNull();
  });

  it("lets a superadmin suspend a rule with a reason", async () => {
    const { api } = open("/staff/updates?id=up1", { [`POST ${RULE}/suspend`]: { body: node(2, "suspended") } }, "superadmin");
    await click("Suspend the rule");
    const box = await screen.findByRole("dialog", { name: "Suspend RULE-0001" });
    expect(box).toHaveTextContent("leaves the answers");
    const confirm = within(box).getByRole("button", { name: "Suspend the rule" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(box).getByRole("textbox", { name: "Reason for the suspension" }), "Harmful");
    await userEvent.click(confirm);
    await waitFor(() => expect(sentJson(api, `POST ${RULE}/suspend`)).toEqual({ reason: "Harmful" }));
    expect(await screen.findByText("RULE-0001 is stopped.")).toBeInTheDocument();
  });

  it("shows suspend for a rule that a delete stopped", async () => {
    open("/staff/updates?code=RULE-0001", { [RULE]: detail("replaced", "suspended") }, "superadmin");
    expect(await screen.findByRole("button", { name: "Suspend the rule" })).toBeInTheDocument();
  });

  it("offers only the versions that had a release for a rollback", async () => {
    const versions = [node(1, "replaced"), { ...node(2, "replaced"), had_release: false }, node(3, "purged"), node(4, "released"), node(5, "stale")];
    open("/staff/updates?code=RULE-0001", { [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions, links: [] } } }, "superadmin");
    await click("Roll back");
    const box = await screen.findByRole("dialog", { name: "Roll back RULE-0001" });
    const options = within(box).getAllByRole("option").map((option) => (option as HTMLOptionElement).value);
    expect(options.filter(Boolean)).toEqual(["1"]);
  });

  it("rolls back to an old version with a reason", async () => {
    const { api } = open("/staff/updates?code=RULE-0001", { [`POST ${RULE}/rollback`]: { status: 201, body: node(4, "draft") } }, "superadmin");
    await click("Roll back");
    const box = await screen.findByRole("dialog", { name: "Roll back RULE-0001" });
    await userEvent.selectOptions(within(box).getByRole("combobox", { name: "Version to use again" }), "1");
    await userEvent.type(within(box).getByRole("textbox", { name: "Reason for the rollback" }), "Old was right");
    await userEvent.click(within(box).getByRole("button", { name: "Make the draft" }));
    await waitFor(() => expect(sentJson(api, `POST ${RULE}/rollback`)).toEqual({ to_version: 1, reason: "Old was right" }));
    expect(await screen.findByText("RULE-0001: draft version 4 waits for a review.")).toBeInTheDocument();
  });

  describe("a procedure", () => {
    const steps = [dataStep("check", "Ask if you are hungry."), dataStep("eat", "Eat slowly.")];
    const meal = update({
      old: { version: 2, label: "A meal", data: procedureData(), status: "released", tests: [] },
      new: { ...draft(3, "Do the next task."), data: procedureData({ steps }) },
    });

    it("tells that the steps changed", async () => {
      open(undefined, { [LIST]: { body: [meal] } });
      expect(await screen.findByText("Changed parts: Steps")).toBeInTheDocument();
    });

    it("does not tell about a change if only the empty parts of a procedure are new", async () => {
      const empty = { purpose: textLine("Not stated"), materials: [], steps: [] };
      const next = { ...draft(3, "Do one task."), data: ruleData({ do: textLine("Do one task."), ...empty }) };
      open(undefined, { [LIST]: { body: [update({ new: next })] } });
      expect(await screen.findByText("Changed parts: Do")).toBeInTheDocument();
    });

    it("shows a refused step at its place, gives it the focus, and keeps the text", async () => {
      open(undefined, { [LIST]: { body: [meal] }, [DECIDE]: refusedAt("invalid_data", "steps", 1, "action") });
      await userEvent.click(await radio("Change the draft"));
      const step = screen.getByRole("group", { name: /^Step 2\b/ });
      const field = within(within(step).getByRole("group", { name: "Action" })).getByRole("textbox");
      await userEvent.type(field, " Sit down.");
      await click("Record the decision");
      expect(await screen.findByRole("alert")).toHaveTextContent("The server did not accept the data.");
      expect(field).toHaveAccessibleDescription("The server did not accept this text of step 2.");
      await waitFor(() => expect(field).toHaveFocus());
      expect(field).toHaveValue("Eat slowly. Sit down.");
    });
  });
});
