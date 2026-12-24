import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { DRAFT, DRAFT_ID, forgeDraft, hiddenDraft, procedureData, ruleData, textLine } from "./forge-test-data";
import { readEdit } from "./forge";
import {
  errorAnswer,
  heading,
  held,
  ME,
  NOT_LOGGED_IN,
  refusedAt,
  renderAt,
  sentJson,
  stubApi,
  withRoles,
  type Answer,
} from "./test-utils";

const READER = { body: { ...ME, roles: [{ role: "reader", area: null }], totp_passed: false } };
const EXPERT = { body: { ...ME, roles: [{ role: "expert", area: "gita_yoga" }] } };
const LIST = "/api/v1/forge/drafts";
const REVIEWS = "/api/v1/forge/reviews";
const PUT = `PUT ${DRAFT}`;

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function open(draft = forgeDraft(), answers: Record<string, Answer | Answer[]> = {}, path = `/forge/${DRAFT_ID}`) {
  const api = stubApi({
    me: READER,
    [LIST]: { body: [draft] },
    [DRAFT]: { body: draft },
    [`${DRAFT}/conflicts`]: { body: [] },
    ...answers,
  });
  return { api, router: renderAt(path) };
}
const region = (name: string) => screen.findByRole("region", { name });
const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const RUNS = { step: "rule", since: "2026-12-23T10:00:00Z" } as const;
const WRITE_CLAIMS = "Let the language model tell what the verses say";
/** The page reads the draft again after this time while a step of the language model runs. */
const nextRead = () => act(() => vi.advanceTimersByTimeAsync(3000));
const APPROVED = forgeDraft({ state: "expert_approved", rule: ruleData(), expert_note: "This agrees with the verse." });

describe("the list of drafts", () => {
  it("reader sees only own drafts", async () => {
    const { api } = open(forgeDraft(), {}, "/forge");
    await heading("Rule Forge");
    const mine = await region("My drafts");
    expect(await within(mine).findByRole("link", { name: "Work and its fruit" })).toHaveAttribute("href", `/forge/${DRAFT_ID}`);
    expect(mine).toHaveTextContent("Draft");
    expect(screen.queryByRole("region", { name: "Drafts that wait for an expert" })).toBeNull();
    expect(api.count(REVIEWS)).toBe(0);
    // A reader cannot read the editions of the staff pages.
    expect(api.count("/api/v1/editions")).toBe(0);
    expect(screen.getByRole("link", { name: "Ask a question" })).toHaveAttribute("href", "/ask");
  });

  it("starts a draft from the verses of an answer", async () => {
    const api = stubApi({
      me: READER,
      [LIST]: { body: [] },
      [`POST ${LIST}`]: { body: forgeDraft() },
      [DRAFT]: { body: forgeDraft() },
    });
    const router = renderAt({ pathname: "/forge", state: { passages: [{ item_id: "p1", ref: "BG 2.47" }] } });
    const form = await region("Start a rule");
    expect(form).toHaveTextContent("BG 2.47");
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Area" }), "gita_yoga");
    await click("Start the draft");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/forge/${DRAFT_ID}`));
    expect(sentJson(api, `POST ${LIST}`)).toEqual({ passage_item_ids: ["p1"], area: "gita_yoga" });
  });

  it("keeps the verses and the name of the start form when the session ends", async () => {
    stubApi({ me: READER, [LIST]: { body: [] }, [`POST ${LIST}`]: NOT_LOGGED_IN });
    const router = renderAt({ pathname: "/forge", state: { passages: [{ item_id: "p1", ref: "BG 2.47" }] } });
    const form = await region("Start a rule");
    await userEvent.type(within(form).getByRole("textbox", { name: "Name of the rule (optional)" }), "My rule");
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Area" }), "gita_yoga");
    await click("Start the draft");
    await heading("Log in");
    await act(() => router.navigate("/forge"));
    const again = await region("Start a rule");
    expect(again).toHaveTextContent("BG 2.47");
    expect(within(again).getByRole("textbox", { name: "Name of the rule (optional)" })).toHaveValue("My rule");
    expect(within(again).getByRole("combobox", { name: "Area" })).toHaveValue("gita_yoga");
  });

  it("shows the verses of a new answer together with the kept verses", async () => {
    stubApi({ me: READER, [LIST]: { body: [] } });
    const kept = { passages: [{ item_id: "p1", ref: "BG 2.47" }], area: "gita_yoga", label: "My rule" };
    sessionStorage.setItem(`jg.forge.start.${ME.id}`, JSON.stringify(kept));
    const passages = Array.from({ length: 20 }, (_, n) => ({ item_id: `n${n}`, ref: `BG 3.${n + 1}` }));
    renderAt({ pathname: "/forge", state: { passages } });
    const form = await region("Start a rule");
    expect(form).toHaveTextContent("BG 3.20");
    expect(form).toHaveTextContent("Verses that the new draft does not have: 1");
    await userEvent.click(within(form).getByRole("button", { name: "Remove BG 3.20" }));
    expect(within(form).getByText("BG 2.47")).toBeInTheDocument();
    expect(form).not.toHaveTextContent("Verses that the new draft does not have");
    expect(within(form).getByRole("textbox", { name: "Name of the rule (optional)" })).toHaveValue("My rule");
  });

  it("asks before the verses of the start form go away", async () => {
    stubApi({ me: READER, [LIST]: { body: [] } });
    renderAt({ pathname: "/forge", state: { passages: [{ item_id: "p1", ref: "BG 2.47" }] } });
    await region("Start a rule");
    await userEvent.click(screen.getByRole("link", { name: "My rules" }));
    expect(await screen.findByRole("alertdialog", { name: "The text is not saved" })).toBeInTheDocument();
  });

  it("locks the start form during its request, so that no text is lost", async () => {
    const slow = held(errorAnswer(500, "server"));
    stubApi({ me: withRoles("developer"), [LIST]: { body: [] }, [`POST ${LIST}`]: slow.answer });
    renderAt({ pathname: "/staff/forge", state: { passages: [{ item_id: "p1", ref: "BG 2.47" }] } });
    const form = await region("Start a rule");
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Area" }), "gita_yoga");
    await click("Start the draft");
    const name = within(form).getByRole("textbox", { name: "Name of the rule (optional)" });
    expect(name).toBeDisabled();
    expect(within(form).getByRole("button", { name: "Add the verse" })).toBeDisabled();
    await slow.release();
    await waitFor(() => expect(name).toBeEnabled());
  });

  it("finds a verse of an edition for a staff user, and shows the drafts for the expert", async () => {
    const { api } = open(forgeDraft(), {
      me: EXPERT,
      [LIST]: { body: [] },
      [REVIEWS]: { body: [hiddenDraft()] },
      "/api/v1/editions": { body: [{ code: "BG-1", title: "Gita" }] },
      "/api/v1/reading/BG-1?limit=1&chapter=2&verse=47": {
        body: { items: [{ item_id: "p1", ref: "BG 2.47", chapter: 2, verse: 47, text_dev: "कर्म", status: "released" }], next: null },
      },
      [`POST ${LIST}`]: { body: forgeDraft() },
    }, "/staff/forge");
    const waits = await region("Drafts that wait for an expert");
    // The language model can write the name, and the expert must read the verses first (R5).
    expect(await within(waits).findByRole("link", { name: "Draft 1" })).toHaveAttribute("href", `/staff/forge/${DRAFT_ID}`);
    expect(waits).not.toHaveTextContent("Work and its fruit");
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Edition" }), "BG-1");
    await userEvent.type(screen.getByRole("textbox", { name: "Chapter" }), "2");
    await userEvent.type(screen.getByRole("textbox", { name: "Verse" }), "47");
    await click("Add the verse");
    expect(await screen.findByRole("button", { name: "Remove BG 2.47" })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Area" }), "gita_yoga");
    await click("Start the draft");
    await waitFor(() => expect(api.count(`POST ${LIST}`)).toBe(1));
  });

  it("tells the limit when the user adds a verse above 20", async () => {
    const place = "/api/v1/reading/BG-1?limit=1&chapter=2&verse=47";
    stubApi({
      me: withRoles("developer"),
      [LIST]: { body: [] },
      "/api/v1/editions": { body: [{ code: "BG-1", title: "Gita" }] },
      [place]: { body: { items: [{ item_id: "p1", ref: "BG 2.47", chapter: 2, verse: 47, status: "released" }] } },
    });
    const passages = Array.from({ length: 20 }, (_, n) => ({ item_id: `n${n}`, ref: `BG 3.${n + 1}` }));
    renderAt({ pathname: "/staff/forge", state: { passages } });
    await screen.findByRole("option", { name: "BG-1: Gita" });
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Edition" }), "BG-1");
    await userEvent.type(screen.getByRole("textbox", { name: "Chapter" }), "2");
    await userEvent.type(screen.getByRole("textbox", { name: "Verse" }), "47");
    await click("Add the verse");
    expect(await screen.findByRole("alert")).toHaveTextContent("A draft can have a maximum of 20 verses. Remove a verse first.");
    expect(screen.queryByText("BG 2.47 is added.")).toBeNull();
    await click("Remove BG 3.20");
    await click("Add the verse");
    expect(await screen.findByRole("button", { name: "Remove BG 2.47" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  describe("a verse for a reader", () => {
    const FIND = "/api/v1/forge/passages?ref=BG+2.47";
    const found = { item_id: "p1", ref: "BG 2.47", text: "कर्मण्येवाधिकारस्ते", translation: "Thy business is with the action only.", edition_code: "BG-1", edition_title: "Gita, Besant" };
    async function find(answer: Answer, state?: object) {
      const api = stubApi({ me: READER, [LIST]: { body: [] }, [FIND]: answer });
      renderAt({ pathname: "/forge", state });
      await userEvent.type(await screen.findByRole("textbox", { name: "Reference, for example BG 2.47" }), "BG 2.47");
      await click("Find the verse");
      return api;
    }

    it("finds a verse by its reference, and adds it", async () => {
      await find({ body: [found] });
      const list = await screen.findByRole("list", { name: "Verses that the application found" });
      expect(list).toHaveTextContent("कर्मण्येवाधिकारस्ते");
      expect(list).toHaveTextContent("Thy business is with the action only.");
      expect(list).toHaveTextContent("Gita, Besant");
      await click("Add BG 2.47 from Gita, Besant");
      expect(await screen.findByRole("button", { name: "Remove BG 2.47" })).toBeInTheDocument();
      expect(screen.getByText("BG 2.47 is added.")).toHaveAttribute("role", "status");
    });

    it("tells that no released verse has this reference", async () => {
      await find({ body: [] });
      expect(await screen.findByRole("alert")).toHaveTextContent("No released verse has the reference BG 2.47.");
    });

    it("tells the form of a reference", async () => {
      await find(errorAnswer(422, "invalid_reference"));
      expect(await screen.findByRole("alert")).toHaveTextContent("Write a reference, for example BG 2.47.");
      expect(screen.getByRole("textbox", { name: "Reference, for example BG 2.47" })).toHaveValue("BG 2.47");
    });

    it("tells the limit of 20 verses", async () => {
      await find({ body: [found] }, { passages: Array.from({ length: 20 }, (_, n) => ({ item_id: `n${n}`, ref: `BG 3.${n + 1}` })) });
      await click("Add BG 2.47 from Gita, Besant");
      expect(await screen.findByRole("alert")).toHaveTextContent("A draft can have a maximum of 20 verses. Remove a verse first.");
      expect(screen.queryByRole("button", { name: "Remove BG 2.47" })).toBeNull();
    });
  });

  it("opens the login page with the way back to the draft", async () => {
    stubApi({ me: NOT_LOGGED_IN });
    const router = renderAt(`/forge/${DRAFT_ID}`);
    await heading("Log in");
    expect(router.state.location.state).toMatchObject({ from: `/forge/${DRAFT_ID}` });
  });
});

describe("a draft", () => {
  it("forge shows each label", async () => {
    open(APPROVED);
    const rule = await region("The rule");
    for (const text of ["TEXT BG 2.47", "COMMENTATOR", "INFERENCE"]) {
      expect(within(rule).getAllByText(text)[0].querySelector("svg")).not.toBeNull();
    }
    expect(within(rule).getByText("Do not", { selector: "dt" }).nextElementSibling).toHaveTextContent("Not stated");
    expect(rule).toHaveTextContent("A language model possibly wrote this text.");
  });

  it("shows the steps and tells which step is next", async () => {
    open(forgeDraft({ claims: [textLine("Act.")] }));
    const steps = within(await screen.findByRole("list", { name: "Steps" })).getAllByRole("listitem");
    expect(steps.map((step) => step.textContent)).toEqual([
      "Read the versesDone",
      "Tell what the verses sayDone",
      "Write the ruleNow",
      "Look for conflictsLater",
      "Ask an expertLater",
      "DecideLater",
    ]);
    expect(steps[2]).toHaveAttribute("aria-current", "step");
  });

  it("sends Not stated for an empty line, and keeps the parts that the page does not show", async () => {
    const draft = forgeDraft({ rule: ruleData(), claims: [textLine("Act.")] });
    const saved = { ...draft, revision: 5 };
    const { api } = open(draft, { [PUT]: { body: saved } });
    const why = await screen.findByRole("group", { name: "Why" });
    await userEvent.clear(within(why).getByRole("textbox"));
    await click("Save the draft");
    expect(await screen.findByText("The draft is saved.")).toBeInTheDocument();
    const body = sentJson(api, PUT) as { rule: Record<string, unknown> };
    expect(body).not.toHaveProperty("connection");
    expect(body).toMatchObject({ revision: 4 });
    expect(body.rule.why).toEqual(textLine("Not stated"));
    expect(body.rule.needed_facts).toEqual(["role"]);
    expect(body.rule.what).toEqual(ruleData().what);
  });

  it("does not send a TEXT line without its verse", async () => {
    const { api } = open(forgeDraft({ rule: ruleData() }));
    const line = await screen.findByRole("group", { name: "Do" });
    await userEvent.selectOptions(within(line).getByRole("combobox", { name: "Label" }), "TEXT");
    await click("Save the draft");
    expect(await screen.findByText("The draft is not saved. Correct the marked fields.")).toBeInTheDocument();
    expect(within(line).getByRole("combobox", { name: "Verse" })).toHaveFocus();
    expect(api.count(PUT)).toBe(0);
  });

  it("shows the progress of the language model, and shows Not stated for an unsafe line", async () => {
    const written = forgeDraft({
      revision: 5,
      claims: [textLine("Act.")],
      rule: ruleData({ do: textLine("Not stated") }),
      doubts: ["Is this for all persons?"],
      counter_cases: ["A person in danger."],
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const draft = forgeDraft({ claims: [textLine("Act.")] });
    const running = { body: { ...draft, llm_step: RUNS } };
    const slow = held({ body: written });
    const { router } = open(draft, {
      [DRAFT]: [{ body: draft }, { body: draft }, running, running, running, { body: written }],
      [`${DRAFT}/rule`]: slow.answer,
    });
    await click("Let the language model write the rule");
    expect(await screen.findByRole("progressbar", { name: "The language model writes" })).toBeInTheDocument();
    expect(screen.getByText(/You can leave this page/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toBeDisabled();
    // The user leaves the page and comes back. The draft tells that the step runs.
    await userEvent.click(screen.getByRole("link", { name: "My rules" }));
    await userEvent.click(screen.getByRole("link", { name: "Rule Forge" }));
    await userEvent.click(await screen.findByRole("link", { name: "Work and its fruit" }));
    expect(await screen.findByRole("progressbar", { name: "The language model writes" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toBeDisabled();
    await nextRead();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    await nextRead();
    expect(await screen.findByText(/The step of the language model ended/)).toBeInTheDocument();
    const line = await screen.findByRole("group", { name: "Do" });
    await waitFor(() => expect(screen.queryByRole("progressbar")).toBeNull());
    expect(within(line).getByRole("textbox")).toHaveValue("");
    expect(within(line).getByRole("textbox")).toHaveAttribute("placeholder", "Not stated");
    expect(screen.getByRole("textbox", { name: "Doubt 1" })).toHaveValue("Is this for all persons?");
    expect(screen.getByRole("textbox", { name: "Counter-case 1" })).toHaveValue("A person in danger.");
    expect(router.state.location.pathname).toBe(`/forge/${DRAFT_ID}`);
  });

  it("saves the text of the user before the language model, and keeps it after an error", async () => {
    const saved = forgeDraft({ revision: 5, label: "My own name" });
    const { api } = open(forgeDraft(), {
      [PUT]: { body: saved },
      [`${DRAFT}/claims`]: errorAnswer(503, "llm_unavailable"),
    });
    const name = await screen.findByRole("textbox", { name: "Name of the rule" });
    await userEvent.clear(name);
    await userEvent.type(name, "My own name");
    await click("Let the language model tell what the verses say");
    expect(await screen.findByText(/The language model gave no text/)).toBeInTheDocument();
    expect(sentJson(api, PUT)).toMatchObject({ label: "My own name" });
    expect(name).toHaveValue("My own name");
    expect(name).toBeEnabled();
  });

  it("does not put an old answer of the language model over a newer draft", async () => {
    const slow = held({ body: forgeDraft({ revision: 5, label: "Old answer" }) });
    const newer = forgeDraft({ revision: 9, label: "Newer name" });
    open(forgeDraft(), {
      [DRAFT]: [{ body: forgeDraft() }, { body: forgeDraft() }, { body: newer }],
      [`${DRAFT}/claims`]: slow.answer,
    });
    await click("Let the language model tell what the verses say");
    await screen.findByRole("progressbar");
    await userEvent.click(screen.getByRole("link", { name: "All drafts" }));
    await screen.findByRole("region", { name: "My drafts" });
    await slow.release();
    await userEvent.click(await screen.findByRole("link", { name: "Work and its fruit" }));
    expect(await screen.findByRole("textbox", { name: "Name of the rule" })).toHaveValue("Newer name");
    await waitFor(() => expect(screen.queryByRole("progressbar")).toBeNull());
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toHaveValue("Newer name");
  });

  it("asks before the language model replaces the present claims", async () => {
    const { api } = open(forgeDraft({ claims: [textLine("Act.")] }), { [`${DRAFT}/claims`]: { body: forgeDraft({ revision: 5 }) } });
    await click("Let the language model tell what the verses say");
    expect(screen.getByText("The new text replaces the present text of this step.")).toBeInTheDocument();
    expect(api.count(`${DRAFT}/claims`)).toBe(0);
    await click("Replace the text");
    expect(await screen.findByText("The language model wrote the text. Read it before you use it.")).toBeInTheDocument();
    expect(api.count(`${DRAFT}/claims`)).toBe(1);
  });

  it("waits for the step of the language model after a time limit of the web server", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const draft = forgeDraft();
    const written = forgeDraft({ revision: 5, claims: [textLine("Act.")] });
    const { api } = open(draft, {
      [DRAFT]: [{ body: draft }, { body: draft }, { body: { ...draft, llm_step: { ...RUNS, step: "claims" } } }, { body: written }],
      [`${DRAFT}/claims`]: { status: 504, body: "<html>" },
    });
    await click(WRITE_CLAIMS);
    await waitFor(() => expect(api.count(DRAFT)).toBe(3));
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    await nextRead();
    expect(within(await screen.findByRole("group", { name: "Claim 1" })).getByRole("textbox")).toHaveValue("Act.");
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("shows the error of a step that ended while the page waited", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const running = { body: forgeDraft({ llm_step: RUNS }) };
    open(forgeDraft(), { [DRAFT]: [running, running, { body: forgeDraft({ llm_error: "llm_unavailable" }) }] });
    await screen.findByRole("progressbar");
    await nextRead();
    expect(await screen.findByRole("alert")).toHaveTextContent("The language model gave no text.");
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toBeEnabled();
  });

  it("shows the error of the last step when the page opens", async () => {
    open(forgeDraft({ llm_error: "passage_not_released" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("A verse of the draft is not released now.");
  });

  it("keeps the unsaved text when a step ends", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const edit = { ...readEdit(forgeDraft()), label: "My unsaved name" };
    sessionStorage.setItem(`jg.forge.${ME.id}.${DRAFT_ID}`, JSON.stringify({ edit, revision: 4 }));
    const running = { body: forgeDraft({ llm_step: RUNS }) };
    open(forgeDraft(), { [DRAFT]: [running, running, { body: forgeDraft({ revision: 5, label: "Name of the model" }) }] });
    await screen.findByRole("progressbar");
    await nextRead();
    const newer = await screen.findByRole("region", { name: "The newer draft" });
    expect(newer).toHaveTextContent("Name of the model");
    expect(newer).toHaveTextContent("A language model possibly wrote this text.");
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toHaveValue("My unsaved name");
  });

  it("waits if a different tab started a step", async () => {
    const draft = forgeDraft();
    open(draft, {
      [DRAFT]: [{ body: draft }, { body: draft }, { body: { ...draft, llm_step: RUNS } }],
      [`${DRAFT}/claims`]: errorAnswer(409, "llm_step_runs"),
    });
    await click(WRITE_CLAIMS);
    expect(await screen.findByText("The language model writes the rule.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not replace a newer draft with a save, and shows the two texts", async () => {
    const newer = { body: forgeDraft({ revision: 9, label: "Newer name" }) };
    const { api } = open(forgeDraft(), {
      [DRAFT]: [{ body: forgeDraft() }, { body: forgeDraft() }, newer],
      [PUT]: [errorAnswer(409, "stale_version"), { body: forgeDraft({ revision: 10, label: "Work and its fruitx" }) }],
    });
    await userEvent.type(await screen.findByRole("textbox", { name: "Name of the rule" }), "x");
    await click("Save the draft");
    expect(await screen.findByRole("alert")).toHaveTextContent("The draft changed at the same time.");
    expect(sentJson(api, PUT)).toMatchObject({ revision: 4 });
    await click("Read the draft again");
    expect(await screen.findByRole("region", { name: "The newer draft" })).toHaveTextContent("Newer name");
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toHaveValue("Work and its fruitx");
    await click("Save the draft");
    expect(await screen.findByText("The draft is saved.")).toBeInTheDocument();
    expect(sentJson(api, PUT)).toMatchObject({ revision: 9, label: "Work and its fruitx" });
    expect(screen.queryByRole("region", { name: "The newer draft" })).toBeNull();
  });

  it("shows the lines of the saved text that stop the use of the rule", async () => {
    open(forgeDraft({ rule: ruleData(), safety_flags: [{ line: "do", topics: ["dose", "cure"] }, { line: "needed_facts.role", topics: ["abuse"] }, { line: "rule", topics: ["investment"] }] }));
    const lines = within(await screen.findByRole("list", { name: "Lines that stop the use" })).getAllByRole("listitem");
    expect(lines.map((line) => line.textContent)).toEqual([
      "Do: dose of a medicine, cure of an illness",
      "Question about the fact role: abuse of a person",
      "All the lines together: investment of money",
    ]);
  });

  it("tells that the saved text has no blocked topic, and that a change needs a save", async () => {
    open(forgeDraft({ rule: ruleData() }));
    expect(await screen.findByText(/The application found no blocked topic in the saved text/)).toBeInTheDocument();
  });

  it("shows the judgement of the expert to the owner", async () => {
    open({ ...APPROVED, judgement: "The verse is about work." });
    expect(await region("Judgement of the expert")).toHaveTextContent("The verse is about work.");
  });

  it("tells the owner that no released verse supports the draft", async () => {
    open(forgeDraft({ no_source: true, passages: [] }));
    expect(await screen.findByText("No released verse supports this draft.")).toBeInTheDocument();
  });

  it("keeps the unsaved text when the session ends", async () => {
    const { router } = open(forgeDraft(), { [PUT]: NOT_LOGGED_IN });
    const name = await screen.findByRole("textbox", { name: "Name of the rule" });
    await userEvent.type(name, " today");
    await click("Save the draft");
    // The editor stays on the page until the code of the login page is there.
    await heading("Log in");
    await act(() => router.navigate(`/forge/${DRAFT_ID}`));
    expect(await screen.findByRole("textbox", { name: "Name of the rule" })).toHaveValue("Work and its fruit today");
    expect(screen.getByText("The text that you did not save is on the page again.")).toBeInTheDocument();
  });

  it("opens the draft again after the session ended in a step of the language model", async () => {
    const { router } = open(forgeDraft(), { [`${DRAFT}/claims`]: NOT_LOGGED_IN });
    await click("Let the language model tell what the verses say");
    await heading("Log in");
    expect(router.state.location.state).toMatchObject({ from: `/forge/${DRAFT_ID}` });
    await act(() => router.navigate(`/forge/${DRAFT_ID}`));
    expect(await screen.findByRole("textbox", { name: "Name of the rule" })).toBeEnabled();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("does not open the login page for an old answer after the user came back", async () => {
    const slow = held(NOT_LOGGED_IN);
    const { router } = open(forgeDraft(), { [`${DRAFT}/claims`]: slow.answer });
    await click("Let the language model tell what the verses say");
    await screen.findByRole("progressbar");
    await userEvent.click(screen.getByRole("link", { name: "All drafts" }));
    await screen.findByRole("region", { name: "My drafts" });
    await slow.release();
    await userEvent.click(await screen.findByRole("link", { name: "Work and its fruit" }));
    expect(await screen.findByRole("textbox", { name: "Name of the rule" })).toBeEnabled();
    expect(router.state.location.pathname).toBe(`/forge/${DRAFT_ID}`);
  });

  it("locks the fields during a save, so that no text is lost", async () => {
    const slow = held({ body: forgeDraft({ revision: 5, label: "Work and its fruit today" }) });
    open(forgeDraft(), { [PUT]: slow.answer });
    const name = await screen.findByRole("textbox", { name: "Name of the rule" });
    await userEvent.type(name, " today");
    await click("Save the draft");
    expect(name).toBeDisabled();
    expect(screen.getByText("The application saves the text. Wait before you write more.")).toBeInTheDocument();
    await userEvent.type(name, " and tomorrow");
    await slow.release();
    await screen.findByText("The draft is saved.");
    expect(name).toBeEnabled();
    expect(name).toHaveValue("Work and its fruit today");
    expect(screen.getByRole("button", { name: "Save the draft" })).toHaveFocus();
  });

  it("marks each text that a language model possibly wrote", async () => {
    open(forgeDraft({ rule: ruleData(), doubts: ["A doubt."] }));
    for (const name of ["Name", "What the verses say", "The rule", "Doubts"]) {
      expect(await region(name)).toHaveTextContent("A language model possibly wrote this text.");
    }
  });

  it("marks the name, the doubts, and the counter-cases of a draft that is only for reading", async () => {
    open(APPROVED);
    expect(await region("Doubts")).toHaveTextContent("A language model possibly wrote this text.");
    // The name, the claims, the rule, and the doubts.
    expect(screen.getAllByText("A language model possibly wrote this text.")).toHaveLength(4);
  });

  it("tells that a save replaces a newer draft", async () => {
    open(forgeDraft(), {
      [DRAFT]: [{ body: forgeDraft() }, { body: forgeDraft() }, { body: forgeDraft({ revision: 9, label: "Newer name" }) }],
      [PUT]: errorAnswer(500, "server"),
    });
    await userEvent.type(await screen.findByRole("textbox", { name: "Name of the rule" }), "x");
    await click("Save the draft");
    await click("Read the draft again");
    expect(await screen.findByText(/A save replaces the newer draft/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toHaveValue("Work and its fruitx");
  });

  it("tells about the newer draft again after a second read", async () => {
    const newer = { body: forgeDraft({ revision: 9, label: "Newer name" }) };
    open(forgeDraft(), {
      [DRAFT]: [{ body: forgeDraft() }, { body: forgeDraft() }, newer],
      [PUT]: errorAnswer(500, "server"),
    });
    await userEvent.type(await screen.findByRole("textbox", { name: "Name of the rule" }), "x");
    const saveAndRead = async () => {
      await click("Save the draft");
      await click("Read the draft again");
      expect(await screen.findByText(/A save replaces the newer draft/)).toBeInTheDocument();
    };
    await saveAndRead();
    await saveAndRead();
  });

  it("asks before the user leaves with unsaved text", async () => {
    open();
    await userEvent.type(await screen.findByRole("textbox", { name: "Name of the rule" }), "x");
    await userEvent.click(screen.getByRole("link", { name: "My rules" }));
    expect(await screen.findByRole("alertdialog", { name: "The text is not saved" })).toBeInTheDocument();
  });

  it("shows the conflicts and the lines that lost their label", async () => {
    open(
      forgeDraft({
        rule: ruleData(),
        line_changes: [
          { line: "do", old_label: "TEXT", passage_item_id: null },
          { line: "claims.2", old_label: "COMMENTATOR", passage_item_id: "p9" },
          { line: "passages", old_label: null, passage_item_id: "p1" },
        ],
      }),
      {
        [`${DRAFT}/conflicts`]: {
          body: [
            { item_id: "r1", version: 2, code: "RULE-0007", label: "Wait first", reasons: ["words"], do: "Wait.", do_not: "Not stated", contradicts: ["RULE-0008"] },
          ],
        },
      },
    );
    const conflicts = await region("Possible conflicts");
    expect(await within(conflicts).findByText("Wait first")).toBeInTheDocument();
    expect(conflicts).toHaveTextContent("A language model possibly wrote this text.");
    expect(conflicts).toHaveTextContent("RULE-0007 v2");
    expect(conflicts).toHaveTextContent("Wait.");
    expect(conflicts).toHaveTextContent("Not stated");
    expect(conflicts).toHaveTextContent("RULE-0008");
    const changes = within(screen.getByRole("list", { name: "Changes that the application made" })).getAllByRole("listitem");
    expect(changes[0]).toHaveTextContent("Do: the label TEXT has no verse of this draft. The label is INFERENCE now.");
    expect(changes[1]).toHaveTextContent("Claim 2: the label COMMENTATOR has no verse of this draft.");
    expect(changes[2]).toHaveTextContent("BG 2.47: the verse has a new version, or it is not released now.");
  });

  it("tells the author about a line that stops the use of the rule", async () => {
    open(forgeDraft({ rule: ruleData() }));
    expect(await screen.findByText(/The application does not use a rule that has a text about a blocked topic/)).toBeInTheDocument();
  });

  it("sends the questions to the expert", async () => {
    const draft = forgeDraft({ rule: ruleData() });
    const { api } = open(draft, { [`${DRAFT}/ask-expert`]: { body: { ...draft, state: "expert_review", questions: ["Is it for all?"] } } });
    await userEvent.type(await screen.findByRole("textbox", { name: "Question 1" }), "Is it for all?");
    await click("Send the draft to an expert");
    expect(await screen.findByText("An expert has the draft now. You can leave this page.")).toBeInTheDocument();
    expect(sentJson(api, `${DRAFT}/ask-expert`)).toEqual({ questions: ["Is it for all?"] });
    expect(screen.queryByRole("textbox", { name: "Name of the rule" })).toBeNull();
  });
});

describe("the four choices", () => {
  it("shows the four choices, and tells why a store is not possible before the approval", async () => {
    open(forgeDraft({ rule: ruleData() }));
    const box = await region("Your decision");
    const names = within(box).getAllByRole("button").map((button) => button.textContent);
    expect(names).toEqual(["Store the rule", "Edit the draft", "Reject the draft", "Keep the draft"]);
    const store = within(box).getByRole("button", { name: "Store the rule" });
    expect(store).toHaveAttribute("aria-disabled", "true");
    expect(store).toHaveAccessibleDescription("An expert must approve the draft before you can store it.");
  });

  it("stores a personal rule for a reader", async () => {
    const { api } = open(APPROVED, {
      [`${DRAFT}/decision`]: { body: { ...APPROVED, state: "stored", node_code: "RULE-0100" } },
    });
    expect(await screen.findByText("This agrees with the verse.")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Library" })).toBeNull();
    await click("Store the rule");
    expect(await screen.findByText(/The rule RULE-0100 is stored/)).toBeInTheDocument();
    expect(sentJson(api, `${DRAFT}/decision`)).toEqual({ choice: "store", library: "personal" });
    expect(screen.queryByRole("button", { name: "Store the rule" })).toBeNull();
  });

  it("lets a developer store in the shared library", async () => {
    const { api } = open(APPROVED, {
      me: withRoles("developer"),
      [`${DRAFT}/decision`]: { body: { ...APPROVED, state: "stored", node_code: "RULE-0100" } },
    }, `/staff/forge/${DRAFT_ID}`);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Library" }), "shared");
    await click("Store the rule");
    await screen.findByText(/The rule RULE-0100 is stored/);
    expect(sentJson(api, `${DRAFT}/decision`)).toEqual({ choice: "store", library: "shared" });
  });

  it("stores nothing when the content changed after the approval", async () => {
    open(APPROVED, {
      [`${DRAFT}/decision`]: {
        body: { ...APPROVED, state: "temp", expert_note: null, line_changes: [{ line: "passages", old_label: null, passage_item_id: "p1" }] },
      },
    });
    await click("Store the rule");
    expect(await screen.findByText(/The content changed after the approval. Nothing is stored./)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Name of the rule" })).toBeInTheDocument();
  });

  it("removes an old message when the state of the draft changes", async () => {
    const temp = { ...APPROVED, state: "temp" as const, expert_note: null };
    open(APPROVED, {
      [`${DRAFT}/decision`]: { body: temp },
      [`${DRAFT}/ask-expert`]: { body: { ...temp, state: "expert_review", questions: ["Why?"] } },
    });
    await click("Store the rule");
    await screen.findByText(/Nothing is stored./);
    await userEvent.type(screen.getByRole("textbox", { name: "Question 1" }), "Why?");
    await click("Send the draft to an expert");
    expect(await screen.findByText(/An expert has the draft now./)).toBeInTheDocument();
    expect(screen.queryByText(/Nothing is stored./)).toBeNull();
  });

  it("deletes the draft only after a confirmation", async () => {
    const { api, router } = open(forgeDraft(), { [`${DRAFT}/decision`]: { body: null }, [LIST]: { body: [] } });
    await click("Reject the draft");
    expect(api.count(`${DRAFT}/decision`)).toBe(0);
    await click("Delete the draft");
    await waitFor(() => expect(router.state.location.pathname).toBe("/forge"));
    expect(sentJson(api, `${DRAFT}/decision`)).toEqual({ choice: "reject" });
    expect(await screen.findByText("The draft is deleted.")).toBeInTheDocument();
  });
});

describe("the expert", () => {
  const WAITS = forgeDraft({
    state: "expert_review",
    rule: ruleData(),
    questions: ["Is it for all?"],
    doubts: ["A doubt."],
    judgement: "Act without a claim.",
  });
  const HIDDEN = hiddenDraft();
  const DECISION = `${DRAFT}/expert-decision`;
  const JUDGE = `${DRAFT}/judgement`;
  const FIELD = { name: "Your judgement of the verses" };
  const review = (answers: Record<string, Answer | Answer[]> = {}, first = HIDDEN) =>
    open(
      first,
      { me: EXPERT, [LIST]: { body: [] }, [REVIEWS]: { body: [first] }, [JUDGE]: { body: WAITS }, ...answers },
      `/staff/forge/${DRAFT_ID}`,
    );
  async function judge() {
    await userEvent.type(await screen.findByRole("textbox", FIELD), "Act without a claim.");
    await click("Record the judgement and show the draft");
    await screen.findByRole("button", { name: "Approve this content" });
  }

  it("stores a judgement of the verses before the text shows", async () => {
    const { api } = review({ [DECISION]: { body: null } });
    const field = await screen.findByRole("textbox", FIELD);
    expect(screen.getByText("कर्मण्येवाधिकारस्ते")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve this content" })).toBeNull();
    await click("Record the judgement and show the draft");
    expect(field).toHaveFocus();
    expect(api.count(JUDGE)).toBe(0);
    await judge();
    expect(sentJson(api, JUDGE)).toEqual({ judgement: "Act without a claim." });
    expect(screen.getByText("Do the next task.")).toBeInTheDocument();
    expect(screen.getByText("Is it for all?")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Work and its fruit" })).toBeInTheDocument();
    expect(await region("Your judgement of the verses")).toHaveTextContent("Act without a claim.");
    await click("Approve this content");
    expect(await screen.findByText("Your decision is saved.")).toBeInTheDocument();
    // The judgement has its own place. It is not a part of the note.
    expect(sentJson(api, DECISION)).toEqual({ approve: true, note: null, revision: 4 });
  });

  it("does not show the text if the server did not store the judgement", async () => {
    review({ [JUDGE]: errorAnswer(500, "server") });
    const field = await screen.findByRole("textbox", FIELD);
    await userEvent.type(field, "Act without a claim.");
    await click("Record the judgement and show the draft");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(field).toHaveValue("Act without a claim.");
    expect(screen.queryByRole("button", { name: "Approve this content" })).toBeNull();
  });

  it("shows the draft immediately after a stored judgement", async () => {
    review({}, WAITS);
    expect(await screen.findByText("Do the next task.")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", FIELD)).toBeNull();
  });

  it("keeps a second judgement in the note, because the first one cannot change", async () => {
    review({
      [DRAFT]: [{ body: HIDDEN }, { body: HIDDEN }, { body: WAITS }],
      [JUDGE]: errorAnswer(409, "already_judged"),
    });
    await userEvent.type(await screen.findByRole("textbox", FIELD), "A second text.");
    await click("Record the judgement and show the draft");
    expect(await screen.findByRole("textbox", { name: "Your note for the owner" })).toHaveValue("A second text.");
    expect(await region("Your judgement of the verses")).toHaveTextContent("Act without a claim.");
    expect(screen.getByRole("alert")).toHaveTextContent("You recorded a judgement before. It cannot change. Your new text is in the note.");
  });

  it("hides the draft again if the server needs a judgement", async () => {
    review({ [DRAFT]: [{ body: WAITS }, { body: WAITS }, { body: HIDDEN }], [DECISION]: errorAnswer(409, "judgement_required") }, WAITS);
    await userEvent.type(await screen.findByRole("textbox", { name: "Your note for the owner" }), "My note.");
    await click("Approve this content");
    expect(await screen.findByRole("textbox", FIELD)).toBeInTheDocument();
    expect(screen.queryByText("Do the next task.")).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("Your decision is not saved.");
    await judge();
    expect(screen.getByRole("textbox", { name: "Your note for the owner" })).toHaveValue("My note.");
  });

  it("needs a judgement also with no source verse, and puts it into the note", async () => {
    const none = { ...WAITS, passages: [], no_source: true, judgement: null };
    const { api } = review({ [DECISION]: { body: null } }, none);
    expect(await screen.findByText(/The page has no source verse to show/)).toBeInTheDocument();
    expect(screen.queryByText(/Read the verses first/)).toBeNull();
    expect(screen.queryByText("Do the next task.")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Work and its fruit" })).toBeNull();
    await judge();
    // The server has no place for this judgement (409 judgement_not_needed).
    expect(api.count(JUDGE)).toBe(0);
    expect(screen.getByText("No released verse supports this draft.")).toBeInTheDocument();
    await click("Give it back to the owner");
    await waitFor(() => expect(sentJson(api, DECISION)).toEqual({ approve: false, note: "Act without a claim.", revision: 4 }));
  });

  it("does not show the name of a draft with no source verse in the list", async () => {
    review({ [REVIEWS]: { body: [{ ...WAITS, no_source: true, judgement: null }, { ...WAITS, id: "d2", label: "Judged" }] } });
    await screen.findByRole("textbox", FIELD);
    await userEvent.click(screen.getByRole("link", { name: "All drafts" }));
    const waits = await region("Drafts that wait for an expert");
    expect(await within(waits).findByRole("link", { name: "Draft 1" })).toBeInTheDocument();
    expect(within(waits).getByRole("link", { name: "Judged" })).toBeInTheDocument();
    expect(waits).toHaveTextContent("A language model possibly wrote this text.");
  });

  it("tells the expert about the lines that stop the use of the rule", async () => {
    review({}, { ...WAITS, safety_flags: [{ line: "do", topics: ["dose"] }] });
    expect(await screen.findByRole("list", { name: "Lines that stop the use" })).toHaveTextContent("Do: dose of a medicine");
  });

  it("shows the new content after a change of the owner, and does not approve it", async () => {
    const changed = { ...WAITS, revision: 6, rule: ruleData({ do: textLine("Do a different task.") }) };
    const { api } = review({
      [DRAFT]: [{ body: HIDDEN }, { body: HIDDEN }, { body: changed }],
      [DECISION]: [errorAnswer(409, "stale_version"), { body: null }],
    });
    await judge();
    await click("Approve this content");
    expect(await screen.findByText("Do a different task.")).toBeInTheDocument();
    expect(screen.getByText("The content changed. Your decision is not saved. Read the new content, then decide.")).toBeInTheDocument();
    expect(api.count(DECISION)).toBe(1);
    await click("Approve this content");
    await waitFor(() => expect(sentJson(api, DECISION)).toMatchObject({ revision: 6 }));
  });

  it("does not let the expert change the judgement or the note during a request", async () => {
    const [first, second] = [held({ body: WAITS }), held(errorAnswer(500, "server"))];
    review({ [JUDGE]: first.answer, [DECISION]: second.answer });
    const field = await screen.findByRole("textbox", FIELD);
    await userEvent.type(field, "Act.");
    await click("Record the judgement and show the draft");
    expect(field).toHaveAttribute("readonly");
    await first.release();
    await click("Approve this content");
    const note = screen.getByRole("textbox", { name: "Your note for the owner" });
    expect(note).toHaveAttribute("readonly");
    await second.release();
    await waitFor(() => expect(note).not.toHaveAttribute("readonly"));
  });

  it("does not take an answer with a draft as an approval", async () => {
    review({ [DECISION]: { body: { ...WAITS, revision: 5 } } });
    await judge();
    await click("Give it back to the owner");
    expect(await screen.findByText(/The content changed. Your decision is not saved./)).toBeInTheDocument();
  });

  it("keeps the judgement and the note when the session ends", async () => {
    const { router } = review({ [JUDGE]: NOT_LOGGED_IN });
    await userEvent.type(await screen.findByRole("textbox", FIELD), "Act.");
    await click("Record the judgement and show the draft");
    await heading("Staff log in");
    await act(() => router.navigate(`/staff/forge/${DRAFT_ID}`));
    expect(await screen.findByRole("textbox", FIELD)).toHaveValue("Act.");
  });
});

describe("a procedure draft", () => {
  const PROCEDURE = `${DRAFT}/rule?rule_type=PROCEDURE`;
  const WRITE = "Let the language model write a procedure";
  const MEAL = forgeDraft({ revision: 6, rule: procedureData() });
  const action = async (number: number) => {
    const step = await screen.findByRole("group", { name: new RegExp(`^Step ${number}\\b`) });
    return within(within(step).getByRole("group", { name: "Action" })).getByRole("textbox");
  };

  it("asks the language model for a procedure, and shows its steps", async () => {
    const { api } = open(forgeDraft(), { [PROCEDURE]: { body: MEAL } });
    await click(WRITE);
    expect(await action(3)).toHaveValue("Eat slowly.");
    expect(api.count(`${DRAFT}/rule`)).toBe(0);
    expect(await region("The rule")).toHaveTextContent("A language model possibly wrote this text.");
  });

  it("asks before a new text, and tells that the present steps stay", async () => {
    const { api } = open(MEAL, { [PROCEDURE]: { body: { ...MEAL, revision: 7 } } });
    await click(WRITE);
    expect(screen.getByText(/The purpose, the materials, and the steps stay/)).toBeInTheDocument();
    expect(api.count(PROCEDURE)).toBe(0);
    await click("Replace the text");
    await waitFor(() => expect(api.count(PROCEDURE)).toBe(1));
  });

  it("keeps the type Procedure and the steps if the user selected a different type", async () => {
    const { api } = open(MEAL, { [PUT]: { body: MEAL }, [PROCEDURE]: { body: { ...MEAL, revision: 7 } } });
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Type of the rule" }), "INTERPRETIVE");
    await click(WRITE);
    expect(screen.getByText(/The purpose, the materials, and the steps stay/)).toBeInTheDocument();
    await click("Replace the text");
    await waitFor(() => expect(api.count(PROCEDURE)).toBe(1));
    expect(sentJson(api, PUT)).toMatchObject({
      rule: { rule_type: "PROCEDURE", steps: procedureData().steps },
    });
  });

  it("shows a step with no action again if the user selected a different type", async () => {
    const { api } = open(MEAL);
    await userEvent.clear(await action(2));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Type of the rule" }), "INTERPRETIVE");
    await click(WRITE);
    await click("Replace the text");
    await waitFor(async () => expect(await action(2)).toHaveFocus());
    expect(api.count(PUT)).toBe(0);
  });

  it("lets the user select the type Procedure before the language model writes the steps", async () => {
    const saved = forgeDraft({ revision: 5, rule: ruleData() });
    const { api } = open(forgeDraft(), { [PUT]: { body: saved }, [PROCEDURE]: { body: MEAL } });
    await click("Write the rule yourself");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Type of the rule" }), "Procedure");
    await userEvent.type(within(screen.getByRole("group", { name: "Do" })).getByRole("textbox"), "Eat less.");
    await click(WRITE);
    await click("Replace the text");
    expect(await action(1)).toHaveValue("Ask if you are hungry.");
    // The server refuses a procedure with no steps.
    expect(sentJson(api, PUT)).toMatchObject({ rule: { rule_type: "INTERPRETIVE", do: textLine("Eat less.") } });
  });

  it("does not save a procedure with no steps", async () => {
    const { api } = open(forgeDraft({ rule: ruleData() }));
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Type of the rule" }), "Procedure");
    await click("Save the draft");
    expect(await screen.findByText("A procedure needs one or more steps.")).toBeInTheDocument();
    expect(api.count(PUT)).toBe(0);
  });

  it("shows a refused step at its place, gives it the focus, and keeps the text", async () => {
    open(MEAL, { [PUT]: refusedAt("invalid_data", "steps", 1, "action") });
    await userEvent.type(await action(2), " Read a book.");
    await click("Save the draft");
    expect(await screen.findByRole("alert")).toHaveTextContent("The server did not accept the data.");
    await waitFor(async () => expect(await action(2)).toHaveFocus());
    expect(await action(2)).toHaveValue("Wait for some time. Read a book.");
    expect(await action(2)).toHaveAccessibleDescription("The server did not accept this text of step 2.");
  });

  it("names the lines of a procedure that stop the use or that lost their label", async () => {
    open(
      forgeDraft({
        rule: procedureData(),
        safety_flags: [
          { line: "purpose", topics: ["abuse"] },
          { line: "steps.check.why", topics: ["coercion"] },
        ],
        line_changes: [
          { line: "steps.check.why", old_label: "TEXT", passage_item_id: "p1" },
          { line: "materials.1", old_label: null, passage_item_id: null },
        ],
      }),
    );
    const flags = await screen.findByRole("list", { name: "Lines that stop the use" });
    expect(flags).toHaveTextContent("Purpose: abuse of a person");
    expect(flags).toHaveTextContent("Step check, Why: force against a person");
    const changes = screen.getByRole("list", { name: i18n.t("forge.changes") });
    expect(changes).toHaveTextContent("Step check, Why");
    expect(changes).toHaveTextContent("Material 1");
  });
});
