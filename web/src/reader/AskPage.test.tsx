import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineAnswer } from "../api/engine";
import i18n from "../i18n";
import {
  errorAnswer,
  heading,
  held,
  ME,
  NOT_LOGGED_IN,
  renderAt,
  sentJson,
  stubApi,
  type Answer,
} from "../staff/test-utils";
import "./ReaderRoutes";
import { answer, asked, CAUTION, DANGER, FEARS, line, NO_FACTS, procedure, rule, step } from "./test-data";

const ASK = "POST /api/v1/ask";
const FACTS = "POST /api/v1/ask/s1/facts";
const QUESTION = "I worry about my exam.";
const READER = { body: { ...ME, roles: [{ role: "reader", area: null }], totp_passed: false } };

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => vi.unstubAllGlobals());

function stub(answers: Record<string, Answer | Answer[]> = {}) {
  return stubApi({ me: READER, [ASK]: { body: asked() }, ...answers });
}

const questionField = () => screen.getByRole("textbox", { name: "Your question" });
const send = () => userEvent.click(screen.getByRole("button", { name: "Continue" }));
const confirm = () => userEvent.click(screen.getByRole("button", { name: "Confirm and get the answer" }));
const answerRegion = () => screen.findByRole("region", { name: "Your answer" });

async function ask(question = QUESTION) {
  renderAt("/ask");
  await heading("Ask");
  await userEvent.type(questionField(), question);
  await send();
}

/** Ask, confirm the facts, and give the region of the answer. */
async function answered(body: EngineAnswer) {
  const api = stub({ [FACTS]: { body } });
  await ask();
  await screen.findByRole("heading", { name: "Check the facts" });
  await confirm();
  return { api, region: await answerRegion() };
}

describe("the question", () => {
  it("shows the support line and three sample questions before a question", async () => {
    stub();
    renderAt("/ask");
    await heading("Ask");
    expect(screen.getByText(/speak to a person you trust or call a local emergency service/)).toBeVisible();
    const samples = within(screen.getByRole("list", { name: "Sample questions" })).getAllByRole("button");
    expect(samples).toHaveLength(3);
    await userEvent.click(samples[0]);
    expect(questionField()).toHaveValue(samples[0].textContent);
    expect(questionField()).toHaveFocus();
  });

  it("opens the login page and gives the way back", async () => {
    stub({ me: NOT_LOGGED_IN });
    const router = renderAt("/ask");
    expect(await heading("Log in")).toBeInTheDocument();
    expect(router.state.location.state).toMatchObject({ from: "/ask" });
  });

  it("goes to the login page of the reader after the log out", async () => {
    stub({ logout: {} });
    const router = renderAt("/ask");
    await heading("Ask");
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await heading("Log in")).toBeInTheDocument();
    expect(router.state.location.state).toMatchObject({ from: "/ask" });
  });

  it("uses Hindi for a user of the Hindi page", async () => {
    await i18n.changeLanguage("hi");
    const api = stub();
    renderAt("/ask");
    await heading("पूछें");
    await userEvent.type(screen.getByRole("textbox", { name: "आपका प्रश्न" }), "naukri");
    await userEvent.click(screen.getByRole("button", { name: "आगे बढ़ें" }));
    await waitFor(() => expect(sentJson(api, ASK)).toEqual({ query: "naukri", language: "hi" }));
  });

  it("shows the safe message", async () => {
    const blocked = answer([], {
      verdict: "blocked",
      message: "You are important. Please speak now to a person you trust.",
      care: true,
      care_message: "You are not alone.",
    });
    stub({ [ASK]: { body: asked({ situation_id: null, facts: NO_FACTS, known: [], questions: [], answer: blocked }) } });
    await ask();
    const region = await answerRegion();
    const alert = within(region).getByRole("note", { name: "Important" });
    expect(alert).toHaveTextContent("You are important. Please speak now to a person you trust.");
    expect(alert).toHaveTextContent("You are not alone.");
    expect(alert).toHaveTextContent("If you need help, speak to a person you trust.");
    expect(screen.queryByRole("heading", { name: "Check the facts" })).not.toBeInTheDocument();
    expect(screen.queryByText("What to do")).not.toBeInTheDocument();
  });

  it("shows the care message before the facts", async () => {
    stub({ [ASK]: { body: asked({ care: true, care_message: "You are not alone." }) } });
    await ask();
    const note = await screen.findByRole("note", { name: "Important" });
    expect(note).toHaveTextContent("You are not alone.");
  });

  it("keeps the question after an error", async () => {
    stub({ [ASK]: [errorAnswer(500, "server"), { body: asked() }] });
    await ask();
    expect(await screen.findByRole("alert")).toHaveTextContent("The answer did not come. Try again.");
    expect(questionField()).toHaveValue(QUESTION);
    await send();
    expect(await screen.findByRole("heading", { name: "Check the facts" })).toHaveFocus();
  });

  it.each([
    [errorAnswer(429, "rate_limited"), "Please wait one minute, then try again."],
    [errorAnswer(503, "path_off"), "The answers are off now. Try again later."],
    [NOT_LOGGED_IN, "Your session ended. Log in again, then come back to this page."],
  ])("tells the cause of the error %#", async (error, text) => {
    stub({ [ASK]: error });
    await ask();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(questionField()).toHaveValue(QUESTION);
  });

  it("reads the session again after a wrong CSRF token, and keeps the question", async () => {
    const api = stub({
      [ASK]: [errorAnswer(403, "csrf"), { body: asked() }],
      me: [READER, READER, { body: { ...READER.body, csrf_token: "csrf-2" } }],
    });
    await ask();
    expect(await screen.findByRole("alert")).toHaveTextContent("Your session changed.");
    expect(questionField()).toHaveValue(QUESTION);
    await send();
    await screen.findByRole("heading", { name: "Check the facts" });
    expect(new Headers(api.last(ASK).headers).get("X-CSRF-Token")).toBe("csrf-2");
  });

  it("sends one request for a double click", async () => {
    const wait = held({ body: asked() });
    const api = stub({ [ASK]: wait.answer });
    await ask();
    await userEvent.click(screen.getByRole("button", { name: "Working…" }));
    await wait.release();
    expect(api.count(ASK)).toBe(1);
  });
});

describe("the facts", () => {
  it("asks the user to confirm facts before the answer", async () => {
    const api = stub({ [FACTS]: { body: answer([rule()]) } });
    await ask();
    expect(await screen.findByRole("heading", { name: "Check the facts" })).toHaveFocus();
    expect(screen.queryByText("Do the next part of your work today.")).not.toBeInTheDocument();
    expect(api.count(FACTS)).toBe(0);

    // The missing fact is first, and it has no value. The known fact has its value.
    const groups = screen.getAllByRole("radiogroup");
    expect(groups.map((group) => group.getAttribute("aria-labelledby"))).toHaveLength(2);
    expect(groups[0]).toHaveAccessibleName(DANGER.question);
    expect(within(groups[0]).getByRole("radio", { name: "Not stated" })).toBeChecked();
    expect(groups[1]).toHaveAccessibleName(FEARS.question);
    expect(within(groups[1]).getByRole("radio", { name: "Yes" })).toBeChecked();

    // Each fact can change.
    await userEvent.click(within(groups[0]).getByRole("radio", { name: "No" }));
    await userEvent.click(within(groups[1]).getByRole("radio", { name: "Not stated" }));
    const who = screen.getByRole("textbox", { name: "Who has the problem?" });
    expect(who).toHaveValue("a student");
    await userEvent.clear(who);
    await userEvent.type(who, "a teacher");
    await confirm();
    expect(await answerRegion()).toHaveTextContent("Do the next part of your work today.");
    expect(sentJson(api, FACTS)).toEqual({
      who: "a teacher",
      goal: "Not stated",
      limits: "Not stated",
      time: "Not stated",
      place: "Not stated",
      values: { person_in_danger: false },
    });
  });

  it("sends numbers and choices, and refuses a text that is not a number", async () => {
    const api = stub({
      [ASK]: {
        body: asked({
          known: [],
          facts: NO_FACTS,
          questions: [
            { name: "amount", question: "How much?", kind: "number", choices: [] },
            { name: "proportion", question: "Which one?", kind: "text", choices: ["direct", "inverse"] },
          ],
        }),
      },
      [FACTS]: { body: answer([rule()]) },
    });
    await ask();
    const amount = await screen.findByRole("textbox", { name: "How much?" });
    await userEvent.type(amount, "ten");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Which one?" }), "inverse");
    await confirm();
    expect(amount).toBeInvalid();
    expect(amount).toHaveFocus();
    expect(amount).toHaveAccessibleDescription("Write a number of 15 digits or fewer, for example 7 or 2.5.");
    expect(api.count(FACTS)).toBe(0);
    await userEvent.clear(amount);
    expect(amount).toBeValid();
    await userEvent.type(amount, "१२.5");
    await confirm();
    await answerRegion();
    expect(sentJson(api, FACTS)).toMatchObject({ values: { amount: 12.5, proportion: "inverse" } });
  });

  it("does not send a value that does not agree with the new form of a fact", async () => {
    const amount = { name: "amount", question: "How much?", choices: [] };
    const api = stub({
      [ASK]: {
        body: asked({ facts: NO_FACTS, known: [], questions: [{ ...amount, kind: "text" }] }),
      },
      [FACTS]: {
        body: answer([rule({ outcome: "needs_facts" })], {
          verdict: "needs_facts",
          questions: [{ ...amount, kind: "bool" }],
        }),
      },
    });
    await ask();
    await userEvent.type(await screen.findByRole("textbox", { name: "How much?" }), "ten");
    await confirm();
    await answerRegion();
    const group = screen.getByRole("radiogroup", { name: "How much?" });
    expect(within(group).getByRole("radio", { name: "Not stated" })).toBeChecked();
    await confirm();
    await waitFor(() => expect(api.count(FACTS)).toBe(2));
    expect(sentJson(api, FACTS)).toMatchObject({ values: {} });
  });

  it("does not send a known fact that the page cannot show", async () => {
    const api = stub({
      [ASK]: { body: asked({ known: [], questions: [] }) },
      [FACTS]: { body: answer([rule()]) },
    });
    await ask();
    await screen.findByRole("heading", { name: "Check the facts" });
    await confirm();
    await answerRegion();
    expect(sentJson(api, FACTS)).toMatchObject({ values: {} });
  });

  it("tells the user when the LLM did not read the question", async () => {
    stub({ [ASK]: { body: asked({ llm_available: false }) } });
    await ask();
    expect(await screen.findByText(/could not read the facts from your question/)).toBeVisible();
  });

  it("adds the facts that the answer needs, and keeps the given facts", async () => {
    const needs = answer([rule({ outcome: "needs_facts" })], {
      verdict: "needs_facts",
      message: "Give the missing facts.",
      questions: [{ name: "has_health_problem", question: "Are you ill?", kind: "bool", choices: [] }],
    });
    const { region } = await answered(needs);
    expect(region).toHaveTextContent("Give the missing facts.");
    const groups = screen.getAllByRole("radiogroup");
    expect(groups[0]).toHaveAccessibleName("Are you ill?");
    expect(groups).toHaveLength(3);
    await userEvent.click(within(region).getByRole("button", { name: "Go to the facts" }));
    expect(within(groups[0]).getByRole("radio", { name: "Not stated" })).toHaveFocus();
  });

  it("keeps the facts after an error, and marks an old answer after a change", async () => {
    stub({ [FACTS]: [errorAnswer(500, "server"), { body: answer([rule()]) }] });
    await ask();
    const danger = await screen.findByRole("radiogroup", { name: DANGER.question });
    await userEvent.click(within(danger).getByRole("radio", { name: "No" }));
    await confirm();
    expect(await screen.findByRole("alert")).toHaveTextContent("The answer did not come.");
    expect(within(danger).getByRole("radio", { name: "No" })).toBeChecked();
    await confirm();
    const region = await answerRegion();
    expect(region).not.toHaveTextContent("You changed a fact");
    await userEvent.click(screen.getByRole("radio", { name: "Yes", checked: false }));
    expect(region).toHaveTextContent("You changed a fact after this answer.");
  });
});

describe("a slow request", () => {
  it("keeps the mark of a fact that changed during the request", async () => {
    const wait = held({ body: answer([rule()]) });
    stub({ [FACTS]: wait.answer });
    await ask();
    const danger = await screen.findByRole("radiogroup", { name: DANGER.question });
    await confirm();
    await userEvent.click(within(danger).getByRole("radio", { name: "Yes" }));
    await wait.release();
    expect(await answerRegion()).toHaveTextContent("You changed a fact after this answer.");
  });

  it("does not show an old answer that arrives after a new question", async () => {
    const wait = held({ body: answer([rule()]) });
    stub({
      [ASK]: [{ body: asked() }, { body: asked({ situation_id: "s2", questions: [], known: [] }) }],
      [FACTS]: wait.answer,
    });
    await ask();
    await screen.findByRole("heading", { name: "Check the facts" });
    await confirm();
    await userEvent.type(questionField(), " And my job.");
    await send();
    expect(await screen.findByText("The rules need no more facts from you.")).toBeVisible();
    await wait.release();
    expect(screen.queryByRole("region", { name: "Your answer" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm and get the answer" })).toBeInTheDocument();
  });

  it("does not let the user confirm old facts while a new question runs, and keeps them after an error", async () => {
    const wait = held(errorAnswer(500, "server"));
    stub({ [ASK]: [{ body: asked() }, wait.answer] });
    await ask();
    const danger = await screen.findByRole("radiogroup", { name: DANGER.question });
    await userEvent.click(within(danger).getByRole("radio", { name: "No" }));
    await send();
    expect(screen.queryByRole("button", { name: "Confirm and get the answer" })).not.toBeInTheDocument();
    await wait.release();
    const again = await screen.findByRole("radiogroup", { name: DANGER.question });
    expect(within(again).getByRole("radio", { name: "No" })).toBeChecked();
  });

  it.each([
    ["care", { care: true, care_message: "You are not alone." }, "You are not alone."],
    ["blocked", { verdict: "blocked" as const, message: "You are important.", care: true }, "You are important."],
  ])("keeps the %s message of the answer visible during a new question", async (_, change, text) => {
    const wait = held(errorAnswer(500, "server"));
    stub({ [ASK]: [{ body: asked() }, wait.answer], [FACTS]: { body: answer([], change) } });
    await ask();
    await screen.findByRole("heading", { name: "Check the facts" });
    await confirm();
    await answerRegion();
    await userEvent.type(questionField(), " And my job.");
    await send();
    expect(screen.queryByRole("region", { name: "Your answer" })).not.toBeInTheDocument();
    expect(screen.getByRole("note", { name: "Important" })).toHaveTextContent(text);
    await wait.release();
    expect(await answerRegion()).toHaveTextContent(text);
    expect(screen.getAllByRole("note", { name: "Important" })).toHaveLength(1);
  });

  it("marks the facts and the answer after a change of the question", async () => {
    const { region } = await answered(answer([rule()]));
    const text = "You changed the question. Select Continue to use the new question.";
    expect(region).not.toHaveTextContent(text);
    await userEvent.type(questionField(), " And my job.");
    expect(region).toHaveTextContent(text);
    expect(screen.getByRole("region", { name: "Check the facts" })).toHaveTextContent(text);
  });

  it("shows only the safe message for a blocked answer after the facts", async () => {
    const { region } = await answered(
      answer([], { verdict: "blocked", message: "You are important.", care: true, care_message: "You are not alone." }),
    );
    const note = within(region).getByRole("note", { name: "Important" });
    expect(note).toHaveTextContent("You are important.");
    expect(note).toHaveTextContent("You are not alone.");
    expect(note).toHaveTextContent("If you need help, speak to a person you trust.");
    expect(within(region).getByRole("heading", { name: "Your answer" })).toHaveFocus();
    expect(within(region).queryAllByRole("heading", { level: 3 })).toHaveLength(0);
  });
});

describe("the answer", () => {
  it("starts with what to do, then the reason, then the sources", async () => {
    const { region } = await answered(answer([rule()]));
    expect(within(region).getByRole("heading", { name: "Your answer" })).toHaveFocus();
    const titles = within(region)
      .getAllByRole("heading", { level: 3 })
      .map((title) => title.textContent);
    expect(titles.slice(0, 3)).toEqual(["What to do", "The reason", "Rules and sources"]);
    const text = region.textContent;
    expect(text.indexOf("Do the next part")).toBeLessThan(text.indexOf("Do not stop the work."));
    expect(text.indexOf("Do not stop the work.")).toBeLessThan(text.indexOf("You cannot fully control"));
    expect(text.indexOf("You cannot fully control")).toBeLessThan(text.indexOf("भगवद्गीता २.४७"));
  });

  it("shows the verse, the rule version, the check list, and Not stated", async () => {
    const { region } = await answered(answer([rule()]));
    const article = within(region).getByRole("article", { name: "Fear of a result" });
    expect(article).toHaveTextContent("RULE-0001 v3");
    expect(article).toHaveTextContent("भगवद्गीता २.४७");
    expect(article).toHaveTextContent("मा फलेषु कदाचन");
    expect(article).toHaveTextContent("Thy business is with the action only.");
    const where = within(article).getByText("Where", { selector: "dt" });
    expect(where.nextElementSibling).toHaveTextContent("Not stated");
    const what = within(article).getByText("What the source says", { selector: "dt" });
    expect(what.nextElementSibling).toHaveTextContent("TEXT BG 2.47");
    const row = within(article).getAllByRole("row", { hidden: true })[1];
    expect(row).toHaveTextContent(FEARS.question);
    expect(row).toHaveTextContent("Is equal to: Yes");
    expect(row).toHaveTextContent("Agrees");
    expect(row.querySelector("svg")).not.toBeNull();
  });

  it("gives each statement a label", async () => {
    const { region } = await answered(
      answer([rule({ lines: { ...rule().lines, do: line("Do the work.", { label: "COMMENTATOR" }) } })]),
    );
    const item = within(region).getByText("Do the work.", { selector: ".advice *" }).closest("div")!;
    expect(item).toHaveTextContent("APPROVED");
    expect(item.querySelector("svg")).not.toBeNull();
  });

  it("shows the answer when the LLM is off", async () => {
    stub({
      [ASK]: { body: asked({ llm_available: false, known: [], questions: [FEARS] }) },
      [FACTS]: { body: answer([rule()], { llm_used: false }) },
    });
    await ask();
    await screen.findByRole("heading", { name: "Check the facts" });
    await confirm();
    const region = await answerRegion();
    expect(region).toHaveTextContent("Do the next part of your work today.");
    expect(within(region).queryByText("In other words")).not.toBeInTheDocument();
  });

  it("shows the words of the LLM as an inference", async () => {
    const body = answer([rule()], { llm_used: true });
    body.statements.push({
      text: "Start with one task.",
      label: "INFERENCE",
      sources: ["RULE-0001"],
      origin: "llm",
    });
    const { region } = await answered(body);
    const item = within(region).getByText("Start with one task.").closest("div");
    expect(item).toHaveTextContent("INFERENCE");
    expect(within(region).getByRole("heading", { name: "In other words" })).toBeInTheDocument();
  });

  it("shows no rule text exactly", async () => {
    const text = "No applicable rule in the library.";
    const body = answer([], {
      verdict: "no_rule",
      message: text,
      statements: [{ text, label: "UNKNOWN", sources: [], origin: "engine" }],
    });
    const { region } = await answered(body);
    expect(within(region).getByText(text)).toBeVisible();
    expect(within(region).getAllByText(text)).toHaveLength(1);
    expect(within(region).getByText(text).parentElement).toHaveTextContent("UNKNOWN");
    expect(within(region).queryByRole("heading", { name: "What to do" })).not.toBeInTheDocument();
  });

  it("shows two schools side by side", async () => {
    const first = rule({ school: "Advaita" });
    const second = rule({ item_id: "r2", code: "RULE-0002", label: "Other", school: "Dvaita" });
    const body = answer([first, second]);
    const conflict = { rule: "RULE-0001", other_rule: "RULE-0002", other_school: "Dvaita", kind: "action" as const };
    body.groups[0].conflicts_with = [conflict];
    body.groups[1].conflicts_with = [
      { ...conflict, rule: "RULE-0002", other_rule: "RULE-0001", other_school: "Advaita" },
    ];
    const { region } = await answered(body);
    expect(within(region).getByText("These schools do not agree.")).toBeVisible();
    // The pair shows one time.
    expect(within(region).getAllByText("RULE-0001 (Advaita) and RULE-0002 (Dvaita)")).toHaveLength(1);
    const one = within(region).getByRole("group", { name: "School: Advaita" });
    const two = within(region).getByRole("group", { name: "School: Dvaita" });
    expect(one.parentElement).toBe(two.parentElement);
    expect(one).toHaveTextContent("Do the next part of your work today.");
    expect(two).toHaveTextContent("Do the next part of your work today.");
  });

  it("does not say that schools disagree when one school has the two rules", async () => {
    const body = answer([rule(), rule({ item_id: "r2", code: "RULE-0002" })]);
    body.groups[0].conflicts_with = [
      { rule: "RULE-0001", other_rule: "RULE-0002", other_school: "Not stated", kind: "contradicts" },
    ];
    const { region } = await answered(body);
    expect(region).toHaveTextContent("These rules do not agree.");
    expect(region).not.toHaveTextContent("These schools do not agree.");
  });

  it("shows the reason a rule does not apply", async () => {
    const other = rule({
      outcome: "does_not_apply",
      label: "Anger",
      trace: [
        step({ given: false, value: "false" }),
        step({ path: "all[1].not", op: "in", fact: "place", expected: ["home", "work"], given: null, value: "unknown", reason: "fact_missing" }),
      ],
    });
    const { region } = await answered(answer([other], { verdict: "no_rule" }));
    const article = within(region).getByRole("article", { name: "Anger" });
    expect(article).toHaveTextContent("This rule does not apply, because its condition is not true.");
    const rows = within(article).getAllByRole("row", { hidden: true });
    expect(rows[1]).toHaveTextContent("Does not agree");
    expect(rows[1]).toHaveTextContent("No");
    expect(rows[2]).toHaveTextContent("Is one of: home, work");
    expect(rows[2]).toHaveTextContent("The rule needs the opposite.");
    expect(rows[2]).toHaveTextContent("Not known");
  });

  it("shows the exception of an excluded rule first", async () => {
    const excluded = rule({ item_id: "r2", code: "RULE-0002", label: "A hard time", outcome: "does_not_apply", excluded: true });
    const { region } = await answered(answer([rule({ lines: { do: line("Do the work.") } }), excluded]));
    const first = within(region).getByRole("note", { name: "Read this first" });
    expect(first).toHaveTextContent("If you are in danger, get help now.");
    const text = region.textContent;
    expect(text.indexOf("If you are in danger")).toBeLessThan(text.indexOf("Do the work."));
    expect(within(region).getByRole("article", { name: "A hard time" })).toHaveTextContent(
      "This rule does not apply, because its exception is true.",
    );
  });

  it("shows the result and the steps of a calculation", async () => {
    const computed = rule({
      rule_type: "COMPUTABLE",
      lines: { what: line("multiply") },
      computed: { id: "x", version: 1, value: "7/2", steps: ["Multiply 7 by 1.", "Divide by 2."], unit_note: "One unit.", step_codes: [], unit_note_code: null },
    });
    const body = answer([computed]);
    body.statements.unshift({ text: "Result: 7/2.", label: "APPROVED", sources: ["RULE-0001"], origin: "rule" });
    const { region } = await answered(body);
    expect(within(region).getByText("Result: 7/2.")).toBeVisible();
    expect(region).toHaveTextContent("Divide by 2.");
    expect(region).toHaveTextContent("One unit.");
  });

  it("shows the texts of a calculation in the language of the page", async () => {
    const computed = rule({
      rule_type: "COMPUTABLE",
      computed: {
        id: "x",
        version: 1,
        value: "7/2",
        steps: ["English step."],
        unit_note: "English unit.",
        step_codes: [{ code: "divide_by_known", values: { product: "7", known: "2", value: "7/2" } }],
        unit_note_code: "unit_of_known_result",
      },
    });
    const { region } = await answered(answer([computed]));
    expect(region).toHaveTextContent("Divide by the known quantity: 7 / 2 = 7/2.");
    await act(() => i18n.changeLanguage("hi"));
    expect(region).toHaveTextContent("ज्ञात मात्रा से भाग दें: 7 / 2 = 7/2।");
    expect(region).toHaveTextContent("उत्तर की इकाई ज्ञात परिणाम की इकाई है।");
    expect(region).not.toHaveTextContent("English");
  });

  it("shows the note of a rule in the language of the page", async () => {
    const unread = rule({
      outcome: "shown_only",
      note: "English note.",
      note_code: { code: "text_not_examined", values: { parts: ["condition", "exception"] } },
    });
    const refused = rule({
      item_id: "r2",
      code: "RULE-0002",
      outcome: "needs_facts",
      note: "English note.",
      note_code: { code: "computable_bad_input", values: { fields: ["fears_result"] } },
    });
    const { region } = await answered(answer([unread, refused]));
    expect(region).toHaveTextContent("The application cannot examine these parts of the rule: Condition, Exception. Read the text.");
    expect(region).toHaveTextContent("The value is not correct for: Do you worry about the result of your work?");
    await act(() => i18n.changeLanguage("hi"));
    expect(region).toHaveTextContent("ऐप नियम के इन भागों की जाँच नहीं कर सकता: शर्त, अपवाद। पाठ पढ़ें।");
    expect(region).not.toHaveTextContent("English");
  });

  it("shows the English note of an answer that has no code, or an unknown code", async () => {
    const { region } = await answered(
      answer([
        rule({ note: "An old note." }),
        rule({ item_id: "r2", code: "RULE-0002", note: "A new note.", note_code: { code: "not_known_here", values: {} } }),
      ]),
    );
    expect(within(region).getByText("An old note.")).toHaveAttribute("lang", "en");
    expect(within(region).getByText("A new note.")).toHaveAttribute("lang", "en");
  });

  it("tells near the rules that more exceptions exist", async () => {
    const { region } = await answered(
      answer([rule()], {
        exceptions_complete: false,
        exceptions_note: "English note.",
        exceptions_note_code: { code: "exceptions_not_complete", values: {} },
      }),
    );
    const note = within(region).getByText("More approved exceptions to these rules exist. This answer does not show them.");
    const advice = within(region).getByRole("region", { name: "What to do" });
    expect(note.compareDocumentPosition(advice) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await act(() => i18n.changeLanguage("hi"));
    expect(region).toHaveTextContent("इन नियमों के और भी स्वीकृत अपवाद हैं। यह उत्तर उन्हें नहीं दिखाता है।");
  });

  it("does not tell about more exceptions if the answer has all of them", async () => {
    const { region } = await answered(answer([rule()]));
    expect(region).not.toHaveTextContent("More approved exceptions");
  });

  it("marks a sample rule, a personal rule, and a rule with a removed reference", async () => {
    const { region } = await answered(
      answer([
        rule({
          is_sample: true,
          library: "personal",
          marks: ["reference removed", "update pending"],
          lines: { do: line("reference removed", { label: "TEXT", passage_item_id: "p9" }) },
          passages: [],
        }),
      ]),
    );
    expect(within(region).getAllByText("Sample rule").length).toBeGreaterThan(1);
    expect(region).toHaveTextContent("This is a sample rule. Do not use it as the advice of an expert.");
    expect(region).toHaveTextContent("Your personal rule");
    expect(region).toHaveTextContent("Reference removed");
    expect(region).toHaveTextContent("Update pending");
    expect(region).not.toHaveTextContent("reference removed");
  });

  it("shows a rule that is only for reading, and a removed rule", async () => {
    const { region } = await answered(
      answer(
        [
          rule({ outcome: "shown_only", note: "Read the text." }),
          rule({ item_id: "r2", code: "RULE-0002", label: "", lines: {}, passages: [], marks: ["rule removed"] }),
        ],
        { message: "These rules are only for reading.", search_complete: false },
      ),
    );
    expect(region).toHaveTextContent("These rules are only for reading.");
    expect(region).toHaveTextContent("Only for reading");
    expect(region).toHaveTextContent("Read the text.");
    expect(region).toHaveTextContent("This rule is not in the library now.");
    expect(region).toHaveTextContent("The search was not complete.");
  });

  it("keeps a rule that nobody checked out of What to do", async () => {
    const read = rule({
      item_id: "r2",
      code: "RULE-0002",
      label: "A rule to read",
      outcome: "shown_only",
      lines: { ...rule().lines, do: line("Give all that you have.") },
    });
    const { region } = await answered(answer([rule(), read]));
    const todo = within(region).getByRole("region", { name: "What to do" });
    expect(todo).toHaveTextContent("Do the next part of your work today.");
    expect(todo).not.toHaveTextContent("Give all that you have.");
    const reading = within(region).getByRole("region", { name: "Rules to read" });
    expect(reading).toHaveTextContent("The application did not check these rules for your situation.");
    expect(reading).toHaveTextContent("Give all that you have.");
    expect(reading).toHaveTextContent("You worry about the result.");
    expect(todo.compareDocumentPosition(reading)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("shows an answer that has only rules to read", async () => {
    const { region } = await answered(answer([rule({ rule_type: "INTERPRETIVE", outcome: "shown_only", trace: [] })]));
    expect(within(region).queryByRole("heading", { name: "What to do" })).not.toBeInTheDocument();
    expect(within(region).queryByRole("heading", { name: "The reason" })).not.toBeInTheDocument();
    const reading = within(region).getByRole("region", { name: "Rules to read" });
    expect(reading).toHaveTextContent("Do the next part of your work today.");
    expect(reading).toHaveTextContent("You cannot fully control the result.");
  });

  it("names a rule to read that does not agree with a rule that applies", async () => {
    const body = answer([rule({ school: "Advaita" }), rule({ item_id: "r2", code: "RULE-0002", school: "Dvaita", outcome: "shown_only" })]);
    body.groups[0].conflicts_with = [
      { rule: "RULE-0001", other_rule: "RULE-0002", other_school: "Dvaita", kind: "action" },
    ];
    const { region } = await answered(body);
    const reading = within(region).getByRole("region", { name: "Rules to read" });
    expect(reading).toHaveTextContent("These schools do not agree.");
    expect(reading).toHaveTextContent("RULE-0001 (Advaita) and RULE-0002 (Dvaita)");
  });

  it("shows the conflict of a rule to read also in What to do, side by side and with no advice", async () => {
    const read = rule({
      item_id: "r2",
      code: "RULE-0002",
      label: "A rule to read",
      school: "Dvaita",
      outcome: "shown_only",
      lines: { ...rule().lines, do: line("Give all that you have."), do_not: line("Do not wait.") },
    });
    const other = rule({ item_id: "r3", code: "RULE-0003", label: "No conflict", school: "Dvaita", outcome: "shown_only" });
    const body = answer([rule({ school: "Advaita" }), read, other]);
    body.groups[0].conflicts_with = [
      { rule: "RULE-0001", other_rule: "RULE-0002", other_school: "Dvaita", kind: "action" },
    ];
    const { region } = await answered(body);
    const todo = within(region).getByRole("region", { name: "What to do" });
    expect(todo).toHaveTextContent("These schools do not agree.");
    expect(todo).toHaveTextContent("RULE-0001 (Advaita) and RULE-0002 (Dvaita)");
    const one = within(todo).getByRole("group", { name: "School: Advaita" });
    const two = within(todo).getByRole("group", { name: "School: Dvaita" });
    expect(one.parentElement).toBe(two.parentElement);
    expect(one).toHaveTextContent("Do the next part of your work today.");
    expect(two).toHaveTextContent("A rule to read");
    expect(two).toHaveTextContent("The application did not check this rule for your situation.");
    expect(two).not.toHaveTextContent("Give all that you have.");
    expect(two).not.toHaveTextContent("Do not wait.");
    expect(todo).not.toHaveTextContent("No conflict");
    const target = within(two).getByRole("link", { name: "Read RULE-0002 v3 in “Rules to read”" }).getAttribute("href")!;
    const reading = within(region).getByRole("region", { name: "Rules to read" });
    expect(reading.querySelector(target)).toHaveTextContent("Give all that you have.");
  });

  it("shows the conflict of a rule to read in What to do for one school", async () => {
    const body = answer([rule(), rule({ item_id: "r2", code: "RULE-0002", label: "A rule to read", outcome: "shown_only" })]);
    body.groups[0].conflicts_with = [
      { rule: "RULE-0001", other_rule: "RULE-0002", other_school: "Not stated", kind: "contradicts" },
    ];
    const { region } = await answered(body);
    const todo = within(region).getByRole("region", { name: "What to do" });
    expect(todo).toHaveTextContent("These rules do not agree.");
    expect(todo).toHaveTextContent("A rule to read");
    expect(within(todo).getAllByText("Do", { selector: "dt" })).toHaveLength(1);
  });

  it("starts a personal rule from the verses of the answer", async () => {
    const { region } = await answered(answer([rule()]));
    await userEvent.click(within(region).getByRole("link", { name: "Make your own rule from these verses" }));
    const start = await screen.findByRole("region", { name: "Start a rule" });
    expect(start).toHaveTextContent("BG 2.47");
  });

  it("marks each sample rule in the first warning, also for equal texts", async () => {
    const excluded = { outcome: "does_not_apply", excluded: true } as const;
    const { region } = await answered(
      answer([
        rule({ ...excluded, label: "Fear", is_sample: true }),
        rule({ ...excluded, item_id: "r2", code: "RULE-0002", label: "Anger", is_sample: true }),
        rule({ ...excluded, item_id: "r3", code: "RULE-0003", label: "Praise" }),
      ]),
    );
    const first = within(region).getByRole("note", { name: "Read this first" });
    expect(within(first).getAllByText("If you are in danger, get help now.")).toHaveLength(1);
    const items = within(first).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("RULE-0001 v3");
    expect(items[0]).toHaveTextContent("Sample rule");
    expect(items[1]).toHaveTextContent("RULE-0002 v3");
    expect(items[1]).toHaveTextContent("Sample rule");
    expect(items[2]).toHaveTextContent("RULE-0003 v3");
    expect(items[2]).not.toHaveTextContent("Sample rule");
  });

  it("shows Not stated for each missing line of the advice and of the reason", async () => {
    const { region } = await answered(answer([rule({ lines: { do: line("Do the work.") } })]));
    const todo = within(region).getByRole("region", { name: "What to do" });
    for (const name of ["Do not", "How to do it", "Exception"]) {
      expect(within(todo).getByText(name, { selector: "dt" }).nextElementSibling).toHaveTextContent("Not stated");
    }
    const reason = within(region).getByRole("region", { name: "The reason" });
    expect(within(reason).getAllByText("Not stated")).toHaveLength(2);
  });

  it("gives a Hindi question and a Hindi claim their language", async () => {
    const question = { ...FEARS, question: "क्या आपको चिंता है?" };
    const body = answer([rule()], {
      premises: [
        { said: "x", contradicted_by: [{ code: "CLAIM-0001", version: 1, text: "गीता कर्म करने को कहती है।", passages: [], marks: [] }] },
      ],
    });
    stub({ [ASK]: { body: asked({ known: [question] }) }, [FACTS]: { body } });
    await ask();
    await screen.findByRole("heading", { name: "Check the facts" });
    expect(screen.getByText(question.question)).toHaveAttribute("lang", "hi");
    expect(screen.getByText(DANGER.question)).toHaveAttribute("lang", "en");
    await confirm();
    const region = await answerRegion();
    expect(within(region).getByText("गीता कर्म करने को कहती है।")).toHaveAttribute("lang", "hi");
    expect(within(region).getByRole("rowheader", { name: /क्या आपको चिंता है/, hidden: true })).toBeInTheDocument();
  });

  it("shows a claim of the library that does not agree with the question", async () => {
    const { region } = await answered(
      answer([], {
        verdict: "no_rule",
        message: "No applicable rule in the library.",
        premises: [
          {
            said: "The Gita forbids all work.",
            contradicted_by: [{ code: "CLAIM-0001", version: 1, text: "The Gita tells you to work.", passages: [], marks: [] }],
          },
        ],
      }),
    );
    expect(region).toHaveTextContent("The Gita forbids all work.");
    expect(region).toHaveTextContent("The Gita tells you to work.");
    expect(region).toHaveTextContent("CLAIM-0001 v1");
  });
});

describe("a procedure in the answer", () => {
  const part = (region: HTMLElement, name: string) => within(region).getByRole("region", { name });
  const before = (region: HTMLElement, first: string, second: string) => {
    expect(region.textContent).toContain(first);
    expect(region.textContent.indexOf(first)).toBeLessThan(region.textContent.indexOf(second));
  };

  it("shows the caution before the first step, and the stated lines of the advice", async () => {
    const { region } = await answered(answer([procedure()]));
    const advice = part(region, "What to do");
    before(advice, CAUTION, "Ask if you are hungry.");
    before(advice, "Do not eat late.", "Ask if you are hungry.");
    expect(within(advice).getByRole("list", { name: "Steps" }).children).toHaveLength(3);
    // The steps tell what to do, so an empty line "Do" must not deny it.
    expect(within(advice).queryByText("Do", { selector: "dt" })).toBeNull();
  });

  it("opens the verse of a line", async () => {
    const { region } = await answered(answer([procedure()]));
    const href = within(region).getByRole("link", { name: "Open BG 2.47" }).getAttribute("href")!;
    const verse = document.getElementById(href.slice(1));
    expect(verse).toHaveTextContent("Bhagavad Gita 2.47");
    expect(verse).toHaveAttribute("tabindex", "-1");
  });

  it("asks for the missing facts below the steps", async () => {
    const { region } = await answered(answer([procedure()], { questions: [DANGER] }));
    before(region, "Eat slowly.", "More facts can change this answer.");
    await userEvent.click(within(region).getByRole("button", { name: "Go to the facts" }));
    expect(region).not.toContainElement(document.activeElement as HTMLElement);
  });

  it.each(["needs_facts", "does_not_apply"] as const)("shows the caution and no steps with %s", async (outcome) => {
    const { region } = await answered(answer([procedure({ outcome, purpose: null, materials: [], steps: [] })]));
    expect(within(region).getByRole("article", { name: "A light evening meal" })).toHaveTextContent(CAUTION);
    expect(within(region).queryByRole("list", { name: "Steps" })).toBeNull();
  });

  it("shows a procedure that is only for reading, with its caution and with no mark", async () => {
    const steps = procedure().steps.map((one) => ({ ...one, next_step: null }));
    const { region } = await answered(answer([procedure({ outcome: "shown_only", steps })]));
    const reading = part(region, "Rules to read");
    before(reading, CAUTION, "Ask if you are hungry.");
    expect(within(reading).queryByText("Your facts select this step")).toBeNull();
  });
});
