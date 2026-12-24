import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { KnowledgeItem } from "../api/knowledge";
import i18n from "../i18n";
import { dataStep, procedureData, ruleData, textLine } from "./forge-test-data";
import { errorAnswer, heading, held, NOT_LOGGED_IN, refusedAt, renderAt, sentJson, stubApi, withRoles, type Answer } from "./test-utils";

const LIST = "/api/v1/knowledge?offset=0";
const RULE = "/api/v1/knowledge/RULE-0001";

function item(change: Partial<KnowledgeItem> = {}): KnowledgeItem {
  return {
    item_id: "n1",
    version: 2,
    type: "rule",
    code: "RULE-0001",
    label: "Work and its fruit",
    data: ruleData(),
    area: "gita_yoga",
    status: "draft",
    library: "shared",
    owner_id: null,
    created_by: "u9",
    created_at: "2026-12-20T10:00:00Z",
    reason: null,
    had_release: false,
    judgement_needed: false,
    review_item_id: null,
    source_passage_ids: [],
    safety_flags: [],
    ...change,
  };
}
const SENSE = item({ item_id: "n2", type: "sense", code: "SENSE-0002", label: "Karma as an act", area: "mathematics", status: "released", data: { note: textLine("An act.") } });
const verse = (text: string) => ({ ref: "BG 2.47", text_dev: text, iast: "karma", status: "released", version: 1 });

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

function open(path = "/staff/knowledge", answers: Record<string, Answer | Answer[]> = {}) {
  const api = stubApi({
    me: withRoles("developer"),
    [LIST]: { body: [item(), SENSE] },
    [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions: [item({ version: 1, status: "replaced" }), item()], links: [] } },
    "/api/v1/passages/p1/versions": { body: [verse("कर्मण्येवाधिकारस्ते")] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}
const click = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));

describe("KnowledgePage", () => {
  it("filters by type, area, and status", async () => {
    const { api } = open("/staff/knowledge", { "/api/v1/knowledge?type=sense&offset=0": { body: [SENSE] } });
    await heading("Knowledge");
    const items = await screen.findByRole("region", { name: "Items" });
    expect(await within(items).findAllByRole("listitem")).toHaveLength(2);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Status" }), "released");
    expect(within(items).getAllByRole("listitem")).toHaveLength(1);
    expect(items).toHaveTextContent("SENSE-0002");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area" }), "gita_yoga");
    expect(items).toHaveTextContent("No item agrees with these filters.");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area" }), "");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Type" }), "sense");
    await waitFor(() => expect(api.count("/api/v1/knowledge?type=sense&offset=0")).toBeGreaterThan(0));
    expect(await within(items).findAllByRole("listitem")).toHaveLength(1);
  });

  it("saves a new version with the version that the user read", async () => {
    const { api } = open("/staff/knowledge?code=RULE-0001", { [`PUT ${RULE}`]: { body: item({ version: 3 }) } });
    const line = await screen.findByRole("group", { name: "Do" });
    await userEvent.clear(within(line).getByRole("textbox"));
    await userEvent.type(within(line).getByRole("textbox"), "Start now.");
    await userEvent.type(screen.getByRole("textbox", { name: "Reason for the change (optional)" }), "Shorter");
    await click("Save a new version");
    expect(await screen.findByText("Version 3 is saved. It waits for a review.")).toBeInTheDocument();
    expect(sentJson(api, `PUT ${RULE}`)).toEqual({
      base_version: 2,
      data: ruleData({ do: textLine("Start now.") }),
      reason: "Shorter",
    });
  });

  it("asks before a different item replaces the unsaved text", async () => {
    const { router } = open("/staff/knowledge?code=RULE-0001");
    const line = await screen.findByRole("group", { name: "Do" });
    await userEvent.type(within(line).getByRole("textbox"), " Today.");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Status" }), "released");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /SENSE-0002/ }));
    expect(await screen.findByRole("alertdialog", { name: "The text is not saved" })).toBeInTheDocument();
    await click("Stay on this page");
    expect(router.state.location.search).toContain("code=RULE-0001");
    expect(within(line).getByRole("textbox")).toHaveValue("Do the next task. Today.");
  });

  it("keeps the text of the user and shows the newer version after a conflict", async () => {
    const newer = item({ version: 3, data: ruleData({ do: textLine("A newer text.") }) });
    const { api } = open("/staff/knowledge?code=RULE-0001", {
      [RULE]: [
        { body: { code: "RULE-0001", item_id: "n1", versions: [item()], links: [] } },
        { body: { code: "RULE-0001", item_id: "n1", versions: [item()], links: [] } },
        { body: { code: "RULE-0001", item_id: "n1", versions: [item(), newer], links: [] } },
      ],
      [`PUT ${RULE}`]: [errorAnswer(409, "stale_version"), { body: item({ version: 4 }) }],
    });
    const line = await screen.findByRole("group", { name: "Do" });
    await userEvent.type(within(line).getByRole("textbox"), " Today.");
    await click("Save a new version");
    const box = await screen.findByRole("region", { name: "Version 3 from a different person" });
    expect(box).toHaveTextContent("A newer text.");
    expect(within(line).getByRole("textbox")).toHaveValue("Do the next task. Today.");
    await click("Save a new version");
    await waitFor(() => expect(sentJson(api, `PUT ${RULE}`)).toMatchObject({ base_version: 3 }));
  });

  it("does not let the owner change a personal rule of the forge", async () => {
    const personal = item({ library: "personal", status: "approved", owner_id: "u1" });
    open("/staff/knowledge?code=RULE-0001", {
      [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions: [personal], links: [] } },
    });
    expect(await screen.findByText(/You cannot change a stored personal rule/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save a new version" })).toBeNull();
    expect(screen.getByRole("link", { name: "My rules" })).toHaveAttribute("href", "/my-rules");
  });

  it("only shows an item to a reviewer, with its labels and versions", async () => {
    open("/staff/knowledge?code=RULE-0001", { me: withRoles("reviewer") });
    const detail = await screen.findByRole("region", { name: "RULE-0001" });
    expect(await within(detail).findByText("TEXT BG 2.47")).toBeInTheDocument();
    expect(within(detail).queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add an item" })).toBeNull();
    const old = within(detail).getByRole("list", { name: "Versions" });
    expect(old).toHaveTextContent("Version 1");
    expect(old).toHaveTextContent("Replaced");
  });

  it("adds an item, and does not send a rule without a type", async () => {
    const { api, router } = open("/staff/knowledge", { "POST /api/v1/knowledge": { body: item() } });
    await click("Add an item");
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Type of the item" }), "rule");
    await userEvent.type(screen.getByRole("textbox", { name: "Name" }), "Work and its fruit");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area of the item" }), "gita_yoga");
    await click("Save the item");
    expect(await screen.findByText("The item is not saved. Correct the marked fields.")).toBeInTheDocument();
    expect(api.count("POST /api/v1/knowledge")).toBe(0);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Type of the rule" }), "INTERPRETIVE");
    await click("Save the item");
    await waitFor(() => expect(router.state.location.search).toContain("code=RULE-0001"));
    expect(sentJson(api, "POST /api/v1/knowledge")).toMatchObject({
      type: "rule",
      label: "Work and its fruit",
      area: "gita_yoga",
      data: { rule_type: "INTERPRETIVE", school: "Not stated", do: textLine("Not stated"), condition_expr: null },
    });
  });

  it("locks the fields during a save, so that no text is lost", async () => {
    const slow = held({ body: item({ version: 3 }) });
    open("/staff/knowledge?code=RULE-0001", { [`PUT ${RULE}`]: slow.answer });
    const line = await screen.findByRole("group", { name: "Do" });
    await click("Save a new version");
    expect(within(line).getByRole("textbox")).toBeDisabled();
    expect(screen.getByText("The application saves the text. Wait before you write more.")).toBeInTheDocument();
    await slow.release();
    await waitFor(() => expect(within(line).getByRole("textbox")).toBeEnabled());
  });

  it("gives the text back after a change of the type and a change back", async () => {
    open();
    await click("Add an item");
    const type = await screen.findByRole("combobox", { name: "Type of the item" });
    await userEvent.selectOptions(type, "rule");
    await userEvent.type(within(screen.getByRole("group", { name: "Do" })).getByRole("textbox"), "Go.");
    await userEvent.type(screen.getByRole("textbox", { name: "School (optional)" }), "One");
    await userEvent.click(screen.getByRole("button", { name: "Add a check: Condition check" }));
    await userEvent.type(screen.getAllByRole("combobox", { name: "Name of the fact" })[0], "role");
    await userEvent.selectOptions(type, "word");
    expect(screen.queryByRole("group", { name: "Do" })).toBeNull();
    expect(screen.getByText(/A part of your text is not for this type/)).toBeInTheDocument();
    await userEvent.selectOptions(type, "rule");
    expect(within(screen.getByRole("group", { name: "Do" })).getByRole("textbox")).toHaveValue("Go.");
    expect(screen.getByRole("textbox", { name: "School (optional)" })).toHaveValue("One");
    expect(screen.getByRole("combobox", { name: "Name of the fact" })).toHaveValue("role");
    expect(screen.queryByText(/A part of your text is not for this type/)).toBeNull();
  });

  it("asks before hidden text goes away, also with no type", async () => {
    open();
    await click("Add an item");
    const type = await screen.findByRole("combobox", { name: "Type of the item" });
    await userEvent.selectOptions(type, "rule");
    await userEvent.type(within(screen.getByRole("group", { name: "Do" })).getByRole("textbox"), "Go.");
    await userEvent.selectOptions(type, "");
    await userEvent.click(screen.getByRole("button", { name: /SENSE-0002/ }));
    expect(await screen.findByRole("alertdialog", { name: "The text is not saved" })).toBeInTheDocument();
  });

  it("marks a text that a language model possibly wrote", async () => {
    open("/staff/knowledge?code=RULE-0001", { me: withRoles("reviewer") });
    const detail = await screen.findByRole("region", { name: "RULE-0001" });
    // The name, and the data.
    expect(await within(detail).findAllByText("A language model possibly wrote this text.")).toHaveLength(2);
  });

  it("tells the author about a check that the engine does not use", async () => {
    open("/staff/knowledge?code=RULE-0001");
    await userEvent.click(await screen.findByRole("button", { name: "Add a check: Exception check" }));
    expect(screen.getByText(/The application does not examine the checks of an interpretation/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Type of the rule" }), "CONDITIONAL");
    expect(screen.queryByText(/does not examine the checks/)).toBeNull();
    expect(screen.getByText(/This rule has no condition check/)).toBeInTheDocument();
    await click("Add a check: Condition check");
    expect(screen.queryByText(/This rule has no condition check/)).toBeNull();
  });

  it("strikes a version only if a newer one is in use, and tells which one", async () => {
    const versions = [
      item({ version: 1, status: "replaced" }),
      item({ version: 2, status: "rejected" }),
      item({ version: 3, status: "released" }),
      item({ version: 4, status: "draft" }),
    ];
    open("/staff/knowledge?code=RULE-0001", {
      [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions, links: [] } },
    });
    const list = await screen.findByRole("list", { name: "Versions" });
    const struck = (name: string) => within(list).getByText(name).closest("s") !== null;
    expect(["Version 1", "Version 2", "Version 3", "Version 4"].map(struck)).toEqual([true, true, false, false]);
    expect(within(list).getAllByRole("listitem")[3]).toHaveTextContent("Replaced by v3");
    expect(within(list).getAllByText(/Replaced by/)).toHaveLength(1);
  });

  it("asks before a reason with no other change goes away", async () => {
    open("/staff/knowledge?code=RULE-0001");
    await userEvent.type(await screen.findByRole("textbox", { name: "Reason for the change (optional)" }), "Shorter");
    await userEvent.click(screen.getByRole("button", { name: /SENSE-0002/ }));
    expect(await screen.findByRole("alertdialog", { name: "The text is not saved" })).toBeInTheDocument();
  });

  describe("an item that waits for a judgement", () => {
    const HIDDEN = item({ label: null, data: null, judgement_needed: true, review_item_id: "r4", source_passage_ids: ["p1"] });
    const JUDGE = "/api/v1/review/r4/judgement";
    const FIELD = { name: "Your judgement of the verses" };
    const body = (...versions: KnowledgeItem[]) => ({ body: { code: "RULE-0001", item_id: "n1", versions, links: [] } });

    it("shows the verses, stores the judgement, and then shows the text", async () => {
      const { api } = open("/staff/knowledge?code=RULE-0001", {
        me: withRoles("superadmin"),
        [LIST]: { body: [HIDDEN] },
        [RULE]: [body(HIDDEN), body(HIDDEN), body(item())],
        [JUDGE]: { body: {} },
      });
      const detail = await screen.findByRole("region", { name: "RULE-0001" });
      expect(await within(detail).findByText("कर्मण्येवाधिकारस्ते")).toBeInTheDocument();
      expect(within(detail).queryByRole("button", { name: "Save a new version" })).toBeNull();
      expect(screen.getByRole("region", { name: "Items" })).toHaveTextContent("The name shows after your judgement.");
      await click("Record the judgement and show the text");
      expect(await screen.findByText("Write your judgement first.")).toBeInTheDocument();
      await userEvent.type(within(detail).getByRole("textbox", FIELD), "Act.");
      await click("Record the judgement and show the text");
      expect(await within(detail).findByText("Work and its fruit")).toBeInTheDocument();
      expect(sentJson(api, JUDGE)).toEqual({ judgement: "Act." });
      expect(within(detail).getByRole("button", { name: "Save a new version" })).toBeInTheDocument();
    });

    const VERSES = "/api/v1/passages/p1/versions";
    const openHidden = (answers: Record<string, Answer | Answer[]>, hidden = HIDDEN) =>
      open("/staff/knowledge?code=RULE-0001", { me: withRoles("reviewer"), [RULE]: body(hidden), ...answers });

    it("does not show the judgement form while the verses load", async () => {
      const slow = held({ body: [verse("कर्म")] });
      openHidden({ [VERSES]: slow.answer });
      const detail = await screen.findByRole("region", { name: "RULE-0001" });
      expect(await within(detail).findByRole("region", { name: "Source verses" })).toBeInTheDocument();
      expect(screen.queryByRole("textbox", FIELD)).toBeNull();
      await slow.release();
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
    });

    it("shows the judgement form only after a verse load with success", async () => {
      const failed = errorAnswer(500, "server_error");
      // StrictMode reads two times at the start.
      openHidden({ [VERSES]: [failed, failed, { body: [verse("कर्म")] }] });
      const retry = await screen.findByRole("button", { name: "Try again" });
      expect(screen.queryByRole("textbox", FIELD)).toBeNull();
      await userEvent.click(retry);
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
      expect(screen.getByText("कर्म")).toBeInTheDocument();
    });

    it("shows the judgement form for an item with no source verse", async () => {
      openHidden({}, { ...HIDDEN, source_passage_ids: [] });
      expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
      expect(screen.getByText("This item has no source verse.")).toBeInTheDocument();
    });

    it("keeps the judgement after an error, and offers the item again", async () => {
      open("/staff/knowledge?code=RULE-0001", {
        me: withRoles("reviewer"),
        [RULE]: [body(HIDDEN), body(HIDDEN), body(item())],
        [JUDGE]: errorAnswer(409, "already_judged"),
      });
      const field = await screen.findByRole("textbox", FIELD);
      await userEvent.type(field, "A second text.");
      await click("Record the judgement and show the text");
      expect(await screen.findByRole("alert")).toHaveTextContent("You recorded a judgement before. It cannot change.");
      expect(field).toHaveValue("A second text.");
      await click("Load the item again");
      expect(await screen.findByText("Do the next task.")).toBeInTheDocument();
    });

    it("keeps the text of the user after a conflict with a version that the user must judge", async () => {
      const newer = { ...HIDDEN, version: 3 };
      const { api } = open("/staff/knowledge?code=RULE-0001", {
        me: withRoles("superadmin"),
        [RULE]: [body(item()), body(item()), body(item(), newer)],
        [`PUT ${RULE}`]: errorAnswer(409, "stale_version"),
      });
      const line = await screen.findByRole("group", { name: "Do" });
      await userEvent.type(within(line).getByRole("textbox"), " Today.");
      await click("Save a new version");
      expect(await screen.findByRole("alert")).toHaveTextContent("Version 3 is from a different person.");
      expect(screen.getByRole("link", { name: "Judge the new version in a new tab" })).toHaveAttribute("href", "/staff/review?item=r4");
      expect(within(line).getByRole("textbox")).toHaveValue("Do the next task. Today.");
      // A save must not replace a version that the user did not read.
      await click("Save a new version");
      await waitFor(() => expect(api.count(`PUT ${RULE}`)).toBe(2));
      expect(sentJson(api, `PUT ${RULE}`)).toMatchObject({ base_version: 2 });
    });

    it("hides the reason of an old draft and the ends of a link", async () => {
      const link = {
        item_id: "l1", version: 1, from_item_id: null, to_item_id: null, type: null, weight: null,
        status: "draft", judgement_needed: true, review_item_id: "r9",
      };
      open("/staff/knowledge?code=RULE-0001", {
        [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions: [{ ...HIDDEN, version: 1 }, item()], links: [link] } },
      });
      const versions = await screen.findByRole("list", { name: "Versions" });
      expect(versions).toHaveTextContent("The reason shows after your judgement.");
      expect(screen.getByRole("link", { name: "Judge the verses of this link" })).toHaveAttribute("href", "/staff/review?item=r9");
    });
  });

  it("shows the lines of the saved text that stop the use", async () => {
    const flagged = item({ safety_flags: [{ line: "do", topics: ["dose"] }] });
    open("/staff/knowledge?code=RULE-0001", { [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions: [flagged], links: [] } } });
    expect(await screen.findByRole("list", { name: "Lines that stop the use" })).toHaveTextContent("Do: dose of a medicine");
  });

  it("tells the author about a line that stops the use of the rule", async () => {
    open("/staff/knowledge?code=RULE-0001");
    expect(await screen.findByText(/The application does not use a rule that has a text about a blocked topic/)).toBeInTheDocument();
  });

  it("tells the reason that the server refuses a rule", async () => {
    open("/staff/knowledge?code=RULE-0001", { [`PUT ${RULE}`]: errorAnswer(422, "fact_kind_conflict") });
    await screen.findByRole("group", { name: "Do" });
    await click("Save a new version");
    expect(await screen.findByText(/A fact has a different kind in this rule and in a different rule/)).toBeInTheDocument();
  });

  it("filters by Procedure and by the area Ayurveda", async () => {
    const PROCEDURES = "/api/v1/knowledge?rule_type=PROCEDURE&offset=0";
    const meal = item({ item_id: "n3", code: "RULE-0003", label: "A light meal", area: "ayurveda", data: procedureData() });
    const { api, router } = open("/staff/knowledge", { [PROCEDURES]: { body: [meal, item({ data: procedureData() })] } });
    const type = await screen.findByRole("combobox", { name: "Type" });
    await userEvent.selectOptions(type, "Procedure");
    await waitFor(() => expect(api.count(PROCEDURES)).toBeGreaterThan(0));
    expect(router.state.location.search).toBe("?type=PROCEDURE");
    const items = screen.getByRole("region", { name: "Items" });
    expect(await within(items).findByText("A light meal")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area" }), "Ayurveda");
    expect(within(items).getAllByRole("listitem")).toHaveLength(1);
    expect(type).toHaveValue("PROCEDURE");
  });

  describe("a procedure", () => {
    const VERSE_2 = { "/api/v1/passages/p2/versions": { body: [{ ...verse("योगस्थः"), ref: "BG 2.48" }] } };
    const data = procedureData({
      steps: [
        dataStep("check", "Ask if you are hungry.", {
          why: textLine("A habit is not hunger.", { label: "TEXT", passage_item_id: "p2" }),
          computable_id: "a.b@1",
          next: [{ condition_expr: { eq: ["is_hungry", true] }, go_to: "eat" }],
        }),
        dataStep("wait", "Wait for some time."),
        dataStep("eat", "Eat slowly."),
      ],
    });
    const openMeal = (answers: Record<string, Answer | Answer[]> = {}) =>
      open("/staff/knowledge?code=RULE-0001", {
        [RULE]: { body: { code: "RULE-0001", item_id: "n1", versions: [item({ data })], links: [] } },
        ...VERSE_2,
        ...answers,
      });
    const action = async (number: number) => {
      const step = await screen.findByRole("group", { name: new RegExp(`^Step ${number}\\b`) });
      return within(within(step).getByRole("group", { name: "Action" })).getByRole("textbox");
    };

    it("shows a refused step at its place, gives it the focus, and keeps the text", async () => {
      const { api } = openMeal({ [`PUT ${RULE}`]: refusedAt("invalid_data", "steps", 1, "action") });
      await userEvent.type(await action(2), " Read a book.");
      await click("Save a new version");
      expect(await screen.findByRole("alert")).toHaveTextContent("The server did not accept the data.");
      const field = await action(2);
      expect(field).toHaveAccessibleDescription("The server did not accept this text of step 2.");
      await waitFor(() => expect(field).toHaveFocus());
      expect(field).toHaveValue("Wait for some time. Read a book.");
      expect(sentJson(api, `PUT ${RULE}`)).toMatchObject({ data: { rule_type: "PROCEDURE", purpose: data.purpose, steps: [data.steps![0], {}, data.steps![2]] } });
    });

    it("does not send a step with no action, and gives it the focus", async () => {
      const { api } = openMeal();
      await userEvent.clear(await action(3));
      await click("Save a new version");
      expect(await action(3)).toHaveFocus();
      expect(await action(3)).toHaveAccessibleDescription("Step 3 needs an action.");
      expect(api.count(`PUT ${RULE}`)).toBe(0);
    });

    it("keeps the steps when the session ends", async () => {
      const { router } = openMeal({ [`PUT ${RULE}`]: NOT_LOGGED_IN });
      await userEvent.type(await action(2), " Read a book.");
      await click("Move step 2 up");
      await click("Save a new version");
      await heading("Staff log in");
      await act(() => router.navigate("/staff/knowledge?code=RULE-0001"));
      expect(await action(1)).toHaveValue("Wait for some time. Read a book.");
    });

    it("tells that a different type removes the steps, and does not send them", async () => {
      const { api } = openMeal({ [`PUT ${RULE}`]: { body: item({ version: 3 }) } });
      const type = await screen.findByRole("combobox", { name: "Type of the rule" });
      await userEvent.selectOptions(type, "INTERPRETIVE");
      expect(screen.queryByRole("button", { name: "Add a step" })).toBeNull();
      expect(screen.getByText(/A save with this type removes them/)).toBeInTheDocument();
      await userEvent.selectOptions(type, "Procedure");
      expect(await action(1)).toHaveValue("Ask if you are hungry.");
      expect(screen.queryByText(/A save with this type removes them/)).toBeNull();
      await userEvent.selectOptions(type, "INTERPRETIVE");
      await click("Save a new version");
      await screen.findByText(/Version 3 is saved/);
      const sent = sentJson(api, `PUT ${RULE}`) as { data: object };
      for (const name of ["steps", "materials", "purpose"]) expect(sent.data).not.toHaveProperty(name);
    });

    it("shows each part of the steps to a reviewer, with its label, and with no controls", async () => {
      openMeal({ me: withRoles("reviewer") });
      const steps = await screen.findByRole("list", { name: "Steps" });
      const [first, second, third] = [...steps.children] as HTMLElement[];
      expect(steps.children).toHaveLength(3);
      expect(first).toHaveTextContent(/^Ask if you are hungry\.INFERENCE/);
      expect(await within(first).findByText("TEXT BG 2.48")).toBeInTheDocument();
      expect(first).toHaveTextContent("Function of the calculation: a.b@1");
      expect(first).toHaveTextContent("is_hungry: Is equal to: Yes Then go to step 3.");
      expect(within(second).getByText("What to use").nextElementSibling).toHaveTextContent("Not stated");
      expect(third).toHaveTextContent("Eat slowly.");
      const detail = screen.getByRole("region", { name: "RULE-0001" });
      expect(within(detail).getByText("Purpose").nextElementSibling).toHaveTextContent("Eat in moderation.INFERENCE");
      expect(within(detail).getByRole("list", { name: "Materials" })).toHaveTextContent("Warm food.INFERENCE");
      expect(within(detail).queryByRole("textbox")).toBeNull();
    });
  });
});
