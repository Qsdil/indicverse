import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { ruleData, textLine } from "./forge-test-data";
import { errorAnswer, ME, NOT_LOGGED_IN, heading, renderAt, sentJson, stubApi, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

const QUESTIONS = "/api/v1/knowledge/RULE-0001/questions";
const DECIDE = "/api/v1/review/q1/decision";
const LIST = "/api/v1/review?status=open";
const EXPERT: Answer = { body: { ...ME, roles: [{ role: "expert", area: "gita_yoga" }] } };
const ASKED = [
  { language: "en", text: "My plan failed. Now what?" },
  { language: "hi", text: "मेरी योजना विफल हुई, अब क्या करूँ?" },
];

const base = {
  version: 1,
  area: "gita_yoga",
  risk: "high",
  required_approvals: 1,
  status: "open",
  author_id: "author",
  can_decide: true,
  cannot_decide_reason: null,
  created_at: "2026-12-01T10:00:00Z",
  approvals: [],
  issues: [],
  judgement_needed: false,
  judgement_item_id: null,
  judgements: [],
  sources: [],
  no_source: false,
};
const ITEM = {
  ...base,
  id: "q1",
  item_id: "n1",
  item_type: "questions",
  version: 2,
  text: {
    ref: "RULE-0001",
    text: ASKED.map(({ text }) => text).join("\n"),
    label: "INFERENCE",
    rule_version: 3,
    questions: ASKED,
    passage: null,
  },
};
/** The JSON of the two routes of the questions. */
const saved = (change: object = {}) => ({
  code: "RULE-0001",
  item_id: "n1",
  rule_version: 3,
  rule_label: "Work and its fruit",
  version: 2,
  status: "approved",
  stale: false,
  used_version: 2,
  model: "qwen3",
  created_by: "u9",
  review_item_id: "q1",
  review_status: "approved",
  questions: ASKED.map((question) => ({ ...question, label: "INFERENCE" })),
  ...change,
});

function review(answers: Record<string, Answer | Answer[]> = {}, item: object = ITEM) {
  return stubApi({ me: EXPERT, [LIST]: { body: [item] }, ...answers });
}
const panel = () => screen.findByRole("region", { name: "RULE-0001" });
const button = (name: string | RegExp) => screen.findByRole("button", { name });

describe("the everyday questions in the review", () => {
  it("an expert reads and approves the questions of a rule together", async () => {
    const api = review({ [DECIDE]: { body: { ...ITEM, status: "approved", can_decide: false, cannot_decide_reason: "not_open" } } });
    renderAt("/staff/review");
    const detail = await panel();
    expect(detail).toHaveTextContent("Everyday questions, version 2");
    const list = within(detail).getByRole("list", { name: "Everyday questions" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(within(list).getByText("मेरी योजना विफल हुई, अब क्या करूँ?")).toHaveAttribute("lang", "hi");
    expect(within(detail).getByText("INFERENCE")).toBeInTheDocument();
    expect(detail).toHaveTextContent("Only the approval of an expert completes this review.");
    expect(detail).not.toHaveTextContent("Two persons must approve it");
    expect(within(detail).getByRole("link", { name: "Read the rule RULE-0001 v3" })).toHaveAttribute(
      "href",
      "/staff/knowledge?code=RULE-0001",
    );
    await userEvent.click(within(detail).getByRole("button", { name: /Approve/ }));
    await waitFor(() => expect(sentJson(api, DECIDE)).toEqual({ decision: "approve", note: null }));
  });

  it("filters the review by the questions", async () => {
    review({ [`${LIST}&item_type=questions`]: { body: [ITEM] }, "/api/v1/review/counts": { body: { open: { questions: 1 } } } });
    renderAt("/staff/review");
    const filter = await screen.findByRole("combobox", { name: "Type" });
    expect(await within(filter).findByRole("option", { name: "Everyday questions (1)" })).toBeInTheDocument();
  });

  it("an edit makes a new version that a different person must approve", async () => {
    const next = { ...ITEM, id: "q2", version: 3, can_decide: false, cannot_decide_reason: "author" };
    const api = review({
      [LIST]: [{ body: [ITEM] }, { body: [ITEM] }, { body: [next] }],
      [`PUT ${QUESTIONS}`]: { body: saved({ version: 3, status: "draft", review_item_id: "q2" }) },
    });
    renderAt("/staff/review");
    await userEvent.click(await button("Change the questions"));
    // The editor tells the effect before the save.
    expect(await panel()).toHaveTextContent("After the save, you cannot approve these questions. A different expert must do it.");
    const first = screen.getByRole("textbox", { name: "Question 1" });
    await userEvent.clear(first);
    await userEvent.type(first, "I lost my work. What now?");
    await userEvent.click(screen.getByRole("button", { name: "Remove question 2" }));
    await userEvent.click(screen.getByRole("button", { name: "Add a question" }));
    expect(screen.getByRole("textbox", { name: "Question 2" })).toHaveFocus();
    await userEvent.type(screen.getByRole("textbox", { name: "Question 2" }), "काम छूट गया, अब क्या?");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Language of question 2" }), "hi");
    await userEvent.click(screen.getByRole("button", { name: "Save the questions" }));
    expect(await screen.findByText(/You wrote this item. A different person must decide on it./)).toBeInTheDocument();
    expect(sentJson(api, `PUT ${QUESTIONS}`)).toEqual({
      base_version: 2,
      questions: [
        { language: "en", text: "I lost my work. What now?" },
        { language: "hi", text: "काम छूट गया, अब क्या?" },
      ],
    });
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
  });

  it("marks each question that the server refuses, and keeps the text", async () => {
    review({
      [`PUT ${QUESTIONS}`]: {
        status: 422,
        body: {
          error: { code: "question_refused", message: "x" },
          questions: [{ position: 1, reason: "different_rule" }],
        },
      },
    });
    renderAt("/staff/review");
    await userEvent.click(await button("Change the questions"));
    await userEvent.click(screen.getByRole("button", { name: "Save the questions" }));
    const second = screen.getByRole("textbox", { name: "Question 2" });
    await waitFor(() => expect(second).toHaveFocus());
    expect(second).toHaveAccessibleDescription("This question is nearer to a different rule. Change it or remove it.");
    expect(screen.getByRole("textbox", { name: "Question 1" })).toHaveAttribute("aria-invalid", "false");
    await userEvent.type(second, "!");
    expect(second).toHaveAttribute("aria-invalid", "false");
  });

  it("shows the newer questions after a conflict, and keeps the text of the user", async () => {
    const newer = saved({ version: 3, questions: [{ language: "en", text: "A newer question?", label: "INFERENCE" }] });
    const api = review({
      [`GET ${QUESTIONS}`]: { body: newer },
      [`PUT ${QUESTIONS}`]: errorAnswer(409, "stale_version"),
    });
    renderAt("/staff/review");
    await userEvent.click(await button("Change the questions"));
    await userEvent.type(screen.getByRole("textbox", { name: "Question 1" }), " Tell me.");
    await userEvent.click(screen.getByRole("button", { name: "Save the questions" }));
    expect(await screen.findByText("A newer question?")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Question 1" })).toHaveValue("My plan failed. Now what? Tell me.");
    await userEvent.click(screen.getByRole("button", { name: "Save the questions" }));
    await waitFor(() => expect(sentJson(api, `PUT ${QUESTIONS}`)).toMatchObject({ base_version: 3 }));
  });

  it("keeps the text of the editor when the session ends", async () => {
    review({ [`PUT ${QUESTIONS}`]: NOT_LOGGED_IN });
    const router = renderAt("/staff/review");
    await userEvent.click(await button("Change the questions"));
    await userEvent.type(screen.getByRole("textbox", { name: "Question 1" }), " Tell me.");
    await userEvent.click(screen.getByRole("button", { name: "Save the questions" }));
    await heading("Staff log in");
    await router.navigate("/staff/review");
    expect(await screen.findByRole("textbox", { name: "Question 1" })).toHaveValue("My plan failed. Now what? Tell me.");
  });

  it("a person of a different area cannot change the questions", async () => {
    review({ me: { body: ME } }, { ...ITEM, can_decide: false, cannot_decide_reason: "forbidden" });
    renderAt("/staff/review");
    expect(await panel()).toHaveTextContent("Your role does not permit a decision in this area.");
    expect(screen.queryByRole("button", { name: "Change the questions" })).toBeNull();
  });
});

describe("the everyday questions in the knowledge page", () => {
  const rule = {
    item_id: "n1", version: 3, type: "rule", code: "RULE-0001", label: "Work and its fruit", data: ruleData({ do: textLine("Work.") }),
    area: "gita_yoga", status: "released", library: "shared", owner_id: null, created_by: "u9", created_at: "2026-12-20T10:00:00Z",
    reason: null, had_release: true, judgement_needed: false, review_item_id: null, source_passage_ids: [], safety_flags: [],
  };
  function open(questions: Answer | Answer[], more: Record<string, Answer | Answer[]> = {}, item: object = rule) {
    const api = stubApi({
      me: EXPERT,
      "/api/v1/knowledge?offset=0": { body: [item] },
      "/api/v1/knowledge/RULE-0001": { body: { code: "RULE-0001", item_id: "n1", versions: [item], links: [] } },
      "/api/v1/passages/p1/versions": { body: [] },
      [`GET ${QUESTIONS}`]: questions,
      ...more,
    });
    renderAt("/staff/knowledge?code=RULE-0001");
    return api;
  }
  const part = () => screen.findByRole("region", { name: "Everyday questions" });

  it("shows the approved questions at the rule with the label INFERENCE", async () => {
    open({ body: saved() });
    const region = await part();
    expect(await within(region).findByText("My plan failed. Now what?")).toBeInTheDocument();
    expect(within(region).getByText("INFERENCE")).toBeInTheDocument();
    expect(region).toHaveTextContent("The search uses these questions. They are not the text of a source.");
  });

  it("does not show questions with no approval as approved", async () => {
    open({ body: saved({ version: 3, status: "draft", review_status: "open", review_item_id: "q2" }) });
    const region = await part();
    expect(await within(region).findByRole("link", { name: "Open the review of version 3" })).toHaveAttribute("href", "/staff/review?item=q2");
    expect(region).toHaveTextContent("The search uses version 2.");
    expect(region).not.toHaveTextContent("My plan failed. Now what?");
  });

  it("tells that the questions of an old rule version are not in use", async () => {
    open({ body: saved({ stale: true, used_version: null }) });
    const region = await part();
    expect(await within(region).findByText(/These questions are for an older version of the rule/)).toBeInTheDocument();
    expect(region).not.toHaveTextContent("The search uses these questions.");
  });

  it("an expert writes the questions if the rule has none", async () => {
    const none = saved({ version: null, status: null, used_version: null, model: null, created_by: null, review_item_id: null, review_status: null, questions: [] });
    const api = open([{ body: none }, { body: none }, { body: saved({ version: 1, status: "draft", used_version: null, review_status: "open" }) }], {
      [`PUT ${QUESTIONS}`]: { body: saved({ version: 1, status: "draft", used_version: null }) },
    });
    const region = await part();
    await userEvent.click(await within(region).findByRole("button", { name: "Write the questions" }));
    await userEvent.click(within(region).getByRole("button", { name: "Save the questions" }));
    expect(within(region).getByText("Write one question or more.")).toBeInTheDocument();
    await userEvent.type(within(region).getByRole("textbox", { name: "Question 1" }), "What now?");
    await userEvent.click(within(region).getByRole("button", { name: "Save the questions" }));
    expect(await within(region).findByRole("link", { name: "Open the review of version 1" })).toBeInTheDocument();
    expect(sentJson(api, `PUT ${QUESTIONS}`)).toEqual({ base_version: null, questions: [{ language: "en", text: "What now?" }] });
  });

  it("does not ask for the questions of a rule with no release", async () => {
    const api = open({ body: saved() }, {}, { ...rule, status: "draft", had_release: false });
    await screen.findByRole("heading", { level: 3, name: "Links" });
    expect(api.count(`GET ${QUESTIONS}`)).toBe(0);
  });
});

describe("the authors of a study proposal in the review", () => {
  const NODE = {
    ...base, id: "r1", item_id: "n5", item_type: "node", version: 2, required_approvals: 2, author_id: "editor-1", judgement_needed: false,
    text: { ref: "RULE-0005", type: "rule", label: "Steady work", text: "Steady work", data: ruleData(), reason: "Shorter.", passage: null },
    judgements: [{ approver_id: ME.id, role: "expert", text: "x", at: "2026-12-02T10:00:00Z" }],
  };
  const version = (change: object) => ({
    item_id: "n5", type: "rule", code: "RULE-0005", label: "Steady work", data: ruleData(), area: "gita_yoga", status: "draft", library: "shared",
    owner_id: null, created_at: "2026-12-20T10:00:00Z", had_release: false, judgement_needed: false, review_item_id: "r1", source_passage_ids: [], ...change,
  });
  const detail = (starter: string, editor = "editor-1") => ({
    "/api/v1/knowledge/RULE-0005": {
      body: {
        code: "RULE-0005", item_id: "n5", links: [],
        versions: [
          version({ version: 1, status: "replaced", created_by: starter, reason: "Study run. Model: qwen3. Prompt version: 1" }),
          version({ version: 2, created_by: editor, reason: "Shorter." }),
        ],
      },
    },
  });

  it("shows who wrote each version, and the rule of the second person", async () => {
    review(detail("starter-1"), NODE);
    renderAt("/staff/review");
    const list = await screen.findByRole("list", { name: "Versions and their writers" });
    const [first, second] = within(list).getAllByRole("listitem");
    expect(first).toHaveTextContent(/Version 1.*starter-1.*Study run\. Model: qwen3/);
    expect(second).toHaveTextContent(/Version 2.*editor-1.*Shorter\./);
    expect(screen.getByText(/the person who started the study run, each person who changed a version/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Approve/ })).toBeInTheDocument();
  });

  it("shows the refusal of the server to a person who had a part in the text", async () => {
    review({ ...detail(ME.id), "/api/v1/review/r1/decision": errorAnswer(403, "author_cannot_approve") }, NODE);
    renderAt("/staff/review");
    await userEvent.click(await screen.findByRole("button", { name: /Approve/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You had a part in this text, so you cannot decide on it. A different person must do it.");
  });

  it("tells the rule of the second person at a link of a study", async () => {
    const text = { ref: null, type: "supports", text: "RULE-0001 supports CLAIM-0008", weight: 1, evidence_passage_id: "p1", origin_source: "Study run", origin_version: "qwen3" };
    review({}, { ...base, id: "r9", item_id: "k1", item_type: "link", risk: "normal", text });
    renderAt("/staff/review");
    expect(await screen.findByText(/the person who gave the type of a link/)).toBeInTheDocument();
  });
});
