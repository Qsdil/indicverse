import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { StudyLink, StudyProposal, StudyRun, StudySection } from "../api/study";
import i18n from "../i18n";
import { ruleData, textLine } from "./forge-test-data";
import { errorAnswer, heading, ME, NOT_LOGGED_IN, refusal, renderAt, sentJson, stubApi, withRoles, type Answer } from "./test-utils";

beforeEach(async () => {
  await i18n.changeLanguage("en");
  sessionStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

const START = "/staff/reading?edition=GITA&chapter=2&verse=47";
const RUNS = "/api/v1/study-runs?edition_id=e1";
const RUN = "/api/v1/study-runs/run1";
const SECTION = "/api/v1/study-sections/s1";
const REVIEW = "/api/v1/review/r1";
const PROPOSAL = "/api/v1/study-proposals/sp1";
const EXPERT: Answer = { body: { ...ME, roles: [{ role: "expert", area: "gita_yoga" }] } };

const PASSAGE = {
  item_id: "p1", ref: "BG 2.47", chapter: 2, verse: 47, text_dev: "कर्म ते ॥", iast: "karma te ||", status: "released",
  version: 1, translations: [], commentaries: [], pages: [],
};
const FROM = { item_id: "p1", version: 1, ref: "BG 2.47", text: "कर्म ते ॥", translation: "Your right is to work." };
const TO = { item_id: "p9", version: 1, ref: "YS 1.14", text: "स तु दीर्घकाल", translation: "Practice for a long time." };

/** The present user can decide, or cannot decide for one reason. */
const CAN = { can_decide: true, cannot_decide_reason: null };
const cannot = (reason: string) => ({ can_decide: false, cannot_decide_reason: reason });

const run = (change: Partial<StudyRun> = {}): StudyRun => ({
  id: "run1", edition_id: "e1", edition_code: "GITA", chapter: null, status: "done", model: "qwen3", prompt_version: "1",
  started_by: "starter-1", created_at: "2026-12-20T10:00:00Z", counts: { queued: 0, waiting: 0, done: 1, failed: 0 }, ...change,
});
const row = (change: object = {}) => ({
  id: "s1", position: 1, pass_number: 1, passage_item_ids: ["p1"], refs: ["BG 2.47"], status: "done", error: null, ...change,
});
const proposal = (change: Partial<StudyProposal> = {}): StudyProposal => ({
  id: "sp1", kind: "rule", item_id: "n1", code: "RULE-0001", version: 1, status: "draft", label: "Steady work", data: ruleData(),
  doubts: ["Is this for each person?"], judgement_needed: false, review_item_id: "r1", review_status: "open", ...CAN, ...change,
});
const link = (change: Partial<StudyLink> = {}): StudyLink => ({
  id: "l1", kind: "link", status: "proposed", model: "qwen3", models_agree: 1, link_item_id: "k1", link_status: "draft",
  review_item_id: "r7", review_status: "open", from_passage: FROM, to_passage: TO, judgement_needed: false, type: "supports",
  reason: "The two verses teach steady work.", from_item: { item_id: "n1", code: "RULE-0001", label: "Steady work" },
  to_item: { item_id: "n8", code: "CLAIM-0008", label: "Long practice" }, words_from: "work is your right", words_to: "for a long time",
  school_from: "Advaita", school_to: "Not stated", ...CAN, ...change,
});
const section = (change: Partial<StudySection> = {}): StudySection => ({
  id: "s1", run_id: "run1", position: 1, pass_number: 1, passes: [{ id: "s1", pass_number: 1 }], status: "done", error: null,
  area: "gita_yoga", model: "qwen3", judgement_needed: false, reference_removed: false, passages: [FROM], comment: null,
  understanding: [{ text: "The verse speaks about work.", label: "INFERENCE", passage_item_id: "p1" }],
  questions: [
    { id: "q1", kind: "why", question: "Why act?", answer: "Because work is your right.", label: "PAGE", source_item_ids: ["p1"], status: "open", correction: null, decided_by: null, ...CAN },
    { id: "q2", kind: "when", question: "When?", answer: "Each day.", label: "RECALLED", source_item_ids: [], status: "open", correction: null, decided_by: null, ...CAN },
  ],
  proposals: [], links: [], ...change,
});
const hidden = (change: Partial<StudySection> = {}): StudySection =>
  section({
    judgement_needed: true, understanding: [], questions: [],
    proposals: [proposal({ label: null, data: null, doubts: [], judgement_needed: true })], ...change,
  });
const review = (change: object = {}) => ({
  id: "r1", item_id: "n1", item_type: "node", version: 1, area: "gita_yoga", risk: "high", required_approvals: 2, status: "open",
  author_id: "starter-1", created_at: "2026-12-20T10:00:00Z", issues: [], approvals: [], judgement_needed: false, judgement_item_id: null,
  judgements: [], no_source: false, sources: [{ item_id: "p1", ref: "BG 2.47", text_dev: "कर्म ते ॥", iast: "karma te ||", status: "released" }],
  text: { ref: "RULE-0001", type: "rule", label: "Steady work", text: "Steady work", data: ruleData(), passage: null }, ...CAN, ...change,
});
const version = (change: object = {}) => ({
  item_id: "n1", version: 1, type: "rule", code: "RULE-0001", label: "Steady work", data: ruleData(), area: "gita_yoga", status: "draft",
  library: "shared", owner_id: null, created_by: "starter-1", created_at: "2026-12-20T10:00:00Z", reason: "Study run. Model: qwen3. Prompt version: 1",
  had_release: false, judgement_needed: false, review_item_id: "r1", source_passage_ids: ["p1"], ...change,
});
const item = (...versions: object[]): Answer => ({ body: { code: "RULE-0001", item_id: "n1", versions, links: [] } });

function open(shown: StudySection | Answer | Answer[], answers: Record<string, Answer | Answer[]> = {}) {
  const isAnswer = Array.isArray(shown) || "body" in shown;
  const api = stubApi({
    me: EXPERT,
    "/api/v1/editions": { body: [{ id: "e1", code: "GITA", title: "Gita Press" }] },
    "/api/v1/reading/GITA?limit=50&chapter=2&verse=47": { body: { items: [PASSAGE], next: null } },
    [RUNS]: { body: [run()] },
    [RUN]: { body: { ...run(), sections: [row()] } },
    [SECTION]: isAnswer ? shown : { body: shown },
    [REVIEW]: { body: review() },
    "/api/v1/knowledge/RULE-0001": item(version()),
    ...answers,
  });
  return { api, router: renderAt(START) };
}
const region = (name: string) => screen.findByRole("region", { name });
const press = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));

describe("the study run of a book", () => {
  const POST = "POST /api/v1/study-runs";
  const EMPTY = { [RUNS]: { body: [] } };

  it("a developer starts the study of one chapter", async () => {
    const { api } = open(section(), {
      me: withRoles("developer"),
      [RUNS]: [{ body: [] }, { body: [run({ status: "running", chapter: 2, counts: { queued: 4, waiting: 0, done: 0, failed: 0 } })] }],
      [RUN]: { body: { ...run({ status: "running" }), sections: [row({ status: "queued" })] } },
      [POST]: { status: 201, body: run({ status: "running" }) },
    });
    const panel = await region("Study of this book");
    expect(await within(panel).findByText("There is no study of this book yet.")).toBeInTheDocument();
    await userEvent.type(within(panel).getByRole("spinbutton", { name: "Chapter (optional)" }), "2");
    await userEvent.click(within(panel).getByRole("button", { name: "Study this book" }));
    expect(await within(panel).findByText("0 of 4 sections are complete.")).toBeInTheDocument();
    expect(sentJson(api, POST)).toEqual({ edition_id: "e1", chapter: 2 });
    expect(within(panel).queryByRole("button", { name: "Study this book" })).toBeNull();
  });

  it("shows the error if the book has no approved text", async () => {
    open(section(), { ...EMPTY, me: withRoles("developer"), [POST]: errorAnswer(409, "no_approved_text") });
    await press("Study this book");
    expect(await screen.findByText("This book has no approved text here. Approve the text first.")).toBeInTheDocument();
  });

  it("an expert sees the progress, but cannot start, pause, or continue", async () => {
    open(section(), { [RUNS]: { body: [run({ status: "running", counts: { queued: 6, waiting: 1, done: 2, failed: 1 } })] } });
    const panel = await region("Study of this book");
    const bar = await within(panel).findByRole("progressbar", { name: "Progress of the study" });
    expect(bar).toHaveAttribute("max", "10");
    expect(bar).toHaveAttribute("value", "3");
    expect(panel).toHaveTextContent("3 of 10 sections are complete.");
    expect(panel).toHaveTextContent("Failed: 1");
    expect(panel).toHaveTextContent("Waiting for the language model: 1");
    expect(within(panel).queryByRole("button")).toBeNull();
  });

  it("a developer pauses the run and continues it", async () => {
    const [running, paused] = [run({ status: "running" }), run({ status: "paused" })];
    const { api } = open(section(), {
      me: withRoles("developer"),
      [RUNS]: [{ body: [running] }, { body: [paused] }, { body: [running] }],
      [`POST ${RUN}/pause`]: { body: paused },
      [`POST ${RUN}/continue`]: { body: running },
    });
    await press("Pause");
    const next = await screen.findByRole("button", { name: "Continue" });
    expect(next).toHaveFocus();
    await userEvent.click(next);
    expect(await screen.findByRole("button", { name: "Pause" })).toBeInTheDocument();
    expect(api.count(`POST ${RUN}/continue`)).toBe(1);
  });

  it("a hidden study column reads no study", async () => {
    const { api } = open(section());
    await region("Study");
    const before = api.count(RUNS);
    await userEvent.click(screen.getByRole("checkbox", { name: "Study" }));
    expect(screen.queryByRole("region", { name: "Study of this book" })).toBeNull();
    expect(api.count(RUNS)).toBe(before);
  });
});

describe("the study column", () => {
  it("shows the understanding and the answers with their labels", async () => {
    open(section());
    const study = await region("Study");
    expect(await within(study).findByText("The verse speaks about work.")).toBeInTheDocument();
    expect(study).toHaveTextContent("Model: qwen3");
    const answer = within(study).getByRole("listitem", { name: "Why act?" });
    expect(answer).toHaveTextContent("Because work is your right.");
    expect(answer).toHaveTextContent("PAGE BG 2.47");
    const recalled = within(study).getByRole("listitem", { name: "When?" });
    expect(recalled).toHaveTextContent("RECALLED");
    expect(recalled).toHaveTextContent("This answer comes from the memory of the model. It cannot support a rule.");
    // One notice for each part with a text of the model.
    expect(within(study).getAllByText("A language model possibly wrote this text.").length).toBeGreaterThan(1);
  });

  it.each([
    ["en", "Waits for a decision"],
    ["hi", "निर्णय की प्रतीक्षा में"],
  ])("tells that an APPROVED answer with no decision waits (%s)", async (language, text) => {
    await i18n.changeLanguage(language);
    const [first] = section().questions;
    open(section({ questions: [{ ...first, label: "APPROVED", source_item_ids: [] }] }), {
      "/api/v1/knowledge?offset=0": { body: [] },
    });
    expect(await screen.findByRole("listitem", { name: "Why act?" })).toHaveTextContent(text);
  });

  it("names the approved item of an APPROVED answer", async () => {
    const [first] = section().questions;
    open(section({ questions: [{ ...first, label: "APPROVED", source_item_ids: ["n8"] }] }), {
      "/api/v1/knowledge?offset=0": { body: [version({ item_id: "n8", code: "CLAIM-0008" })] },
    });
    const answer = await screen.findByRole("listitem", { name: "Why act?" });
    expect(await within(answer).findByRole("link", { name: "CLAIM-0008" })).toHaveAttribute("href", "/staff/knowledge?code=CLAIM-0008");
  });

  it.each([
    [{ status: "queued" as const }, "The language model did not study this section yet."],
    [{ status: "waiting" as const, error: "llm_unavailable" }, "The language model is not available. The section waits. You can read the verse and work without the model."],
    [{ status: "waiting" as const, error: "llm_timeout" }, "The language model was too slow. The application tries again."],
    [{ status: "failed" as const, error: "llm_timeout" }, "The language model was too slow, and the study of this section stopped."],
    [{ status: "failed" as const, error: "llm_bad_output" }, "The answer of the language model was not usable."],
  ])("tells the state of a section with no result: %o", async (state, text) => {
    open(section({ ...state, understanding: [], questions: [] }), { [RUN]: { body: { ...run(), sections: [row(state)] } } });
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("does not move the focus when the first data of a verse arrives", async () => {
    const next = { ...PASSAGE, item_id: "p2", ref: "BG 2.48", verse: 48 };
    open(section(), {
      "/api/v1/reading/GITA?limit=50&chapter=2&verse=47": { body: { items: [PASSAGE, next], next: null } },
      "/api/v1/reading/GITA?limit=50&chapter=2&verse=48": { body: { items: [next], next: null } },
      [RUN]: { body: { ...run(), sections: [row(), row({ id: "s2", position: 2, passage_item_ids: ["p2"] })] } },
      "/api/v1/study-sections/s2": { body: hidden({ id: "s2" }) },
    });
    await screen.findByText("The verse speaks about work.");
    // A click on a text that is not a control removes the focus from the title of the page.
    await userEvent.click(within(await region("Commentary")).getByRole("heading"));
    expect(document.body).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(await screen.findByRole("heading", { level: 4, name: "Judge the verses first" })).toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });

  it("tells that a verse has no study", async () => {
    open(section(), { [RUN]: { body: { ...run(), sections: [row({ passage_item_ids: ["p2"] })] } } });
    expect(await screen.findByText("This study does not have this verse.")).toBeInTheDocument();
  });

  it("shows no text of the model after the delete of a verse", async () => {
    open(section({ reference_removed: true, understanding: [], questions: [], proposals: [proposal({ label: null, data: null, doubts: [] })] }));
    const study = await region("Study");
    expect(await within(study).findByText("A verse of this section is in the bin. The study does not show its text.")).toBeInTheDocument();
    expect(within(study).queryByRole("button")).toBeNull();
  });
});

describe("the judgement before the study (R5)", () => {
  const JUDGE = `POST ${REVIEW}/judgement`;
  const FIELD = { name: "Your judgement of the verses" };

  it("shows only the verses, and the text of the model after the judgement", async () => {
    const waits: Answer = {
      body: review({ judgement_needed: true, text: { ref: "RULE-0001", type: "rule", label: null, text: null, data: null, passage: null } }),
    };
    const { api } = open([{ body: hidden() }, { body: hidden() }, { body: section({ proposals: [proposal()] }) }], {
      // The page reads the item two times in StrictMode, and then one time after the judgement.
      [REVIEW]: [waits, waits, { body: review() }],
      [JUDGE]: { body: review() },
    });
    const study = await region("Study");
    const field = await within(study).findByRole("textbox", FIELD);
    expect(study).toHaveTextContent("कर्म ते ॥");
    expect(study).toHaveTextContent("Proposals that wait for your judgement: 1");
    expect(study).not.toHaveTextContent("Steady work");
    expect(within(study).queryByRole("button", { name: "Approve" })).toBeNull();
    await userEvent.type(field, "Work without a claim.");
    await userEvent.click(within(study).getByRole("button", { name: "Record the judgement and show the text" }));
    expect(await within(study).findByText("Steady work")).toBeInTheDocument();
    expect(sentJson(api, JUDGE)).toEqual({ judgement: "Work without a claim." });
    await waitFor(() => expect(within(study).getByRole("heading", { level: 4, name: "What the verses say" })).toHaveFocus());
  });

  it("hides a proposal with no source verse until the judgement in the review queue", async () => {
    open(section({ proposals: [proposal()] }), { [REVIEW]: { body: review({ sources: [], no_source: true }) } });
    const rule = await screen.findByRole("listitem", { name: "RULE-0001" });
    expect(await within(rule).findByRole("link", { name: "Judge the verses of this version" })).toHaveAttribute("href", "/staff/review?item=r1");
    expect(rule).toHaveTextContent("The text shows after your judgement of the verses.");
    expect(rule).not.toHaveTextContent("Do the next task.");
    expect(within(rule).queryByRole("button")).toBeNull();
  });

  it("hides the text of a proposal if its review does not load", async () => {
    const failed = errorAnswer(500, "server");
    open(section({ proposals: [proposal()] }), {
      // The page reads the review two times in StrictMode.
      [REVIEW]: [failed, failed, { body: review({ sources: [], no_source: true }) }],
    });
    const rule = await screen.findByRole("listitem", { name: "RULE-0001" });
    expect(await within(rule).findByRole("alert")).toHaveTextContent("The request did not finish.");
    expect(rule).not.toHaveTextContent("Do the next task.");
    expect(rule).not.toHaveTextContent("Is this for each person?");
    expect(within(rule).queryByRole("button", { name: "Change the proposal" })).toBeNull();
    await userEvent.click(within(rule).getByRole("button", { name: "Try again" }));
    expect(await within(rule).findByRole("link", { name: "Judge the verses of this version" })).toBeInTheDocument();
    expect(rule).not.toHaveTextContent("Do the next task.");
  });

  it("loads the study again if the read after the judgement fails", async () => {
    const waits: Answer = { body: review({ judgement_needed: true }) };
    open([{ body: hidden() }, { body: hidden() }, errorAnswer(500, "server"), { body: section() }], {
      [REVIEW]: waits,
      [JUDGE]: { body: review() },
    });
    await userEvent.type(await screen.findByRole("textbox", FIELD), "Work.");
    await press("Record the judgement and show the text");
    await press("Try again");
    expect(await screen.findByText("The verse speaks about work.")).toBeInTheDocument();
  });

  it("tells that the proposal of a different pass waits for the judgement", async () => {
    open(section({ judgement_needed: true, understanding: [], questions: [], pass_number: 2, passes: [{ id: "s0", pass_number: 1 }, { id: "s1", pass_number: 2 }] }));
    expect(await screen.findByText("A proposal of a different pass waits for your judgement. Select that pass first.")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Pass" })).toHaveValue("s1");
  });

  it.each([
    ["earlier_version", "You wrote an earlier version of this item. A different person must decide on it.", 0],
    ["already_decided", "Read the verses first, and record your judgement.", 1],
  ])("asks for a judgement only if the server accepts it: %s", async (reason, text, fields) => {
    const waits = review({ judgement_needed: true, judgement_item_id: "r1", ...cannot(reason) });
    open(hidden(), { [REVIEW]: { body: waits } });
    const study = await region("Study");
    // The verses show in each case.
    expect(await within(study).findByText("कर्म ते ॥")).toBeInTheDocument();
    expect(study).toHaveTextContent(text);
    expect(within(study).queryAllByRole("textbox", FIELD)).toHaveLength(fields);
  });

  it.each([
    ["study_comment", "The study used your comment or your corrected answer.", 0],
    ["already_decided", "Read the verses first, and record your judgement.", 1],
  ])("asks for a judgement of a link only if the server accepts it: %s", async (reason, text, fields) => {
    open(section({ links: [link({ judgement_needed: true, type: null, reason: null, from_item: null, to_item: null, ...cannot(reason) })] }));
    const one = await screen.findByRole("listitem", { name: "Link 1" });
    expect(one).toHaveTextContent(text);
    expect(within(one).queryAllByRole("textbox", FIELD)).toHaveLength(fields);
  });

  it("shows the two verses of a link before its text", async () => {
    const waits = link({ judgement_needed: true, type: null, reason: null, from_item: null, to_item: null, words_from: null, words_to: null, school_from: null, school_to: null });
    open(section({ links: [waits] }), { "/api/v1/review/r7": { body: review({ id: "r7", item_type: "link", judgement_needed: true }) } });
    const card = await screen.findByRole("listitem", { name: "Link 1" });
    expect(card).toHaveTextContent("कर्म ते ॥");
    expect(card).toHaveTextContent("स तु दीर्घकाल");
    expect(await within(card).findByRole("textbox", FIELD)).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Approve" })).toBeNull();
  });
});

describe("the proposals of the study", () => {
  const DECIDE = `POST ${REVIEW}/decision`;
  const card = () => screen.findByRole("listitem", { name: "RULE-0001" });
  const RULE_TEXT = "These persons cannot approve or release a proposal or its links: the person who started the study run, each person who changed a version, the person who gave the type of a link, and the writer of a comment or a corrected answer that a new pass used. A different person must do it.";

  it("an expert approves a proposal with the route of the review", async () => {
    const approved = { approver_id: ME.id, role: "expert", decision: "approve", note: "Good.", at: "2026-12-21T10:00:00Z" };
    const { api } = open(section({ proposals: [proposal()] }), { [DECIDE]: { body: review({ approvals: [approved], ...cannot("already_decided") }) } });
    const rule = await card();
    expect(await within(rule).findByText("Do the next task.")).toBeInTheDocument();
    expect(rule).toHaveTextContent("Is this for each person?");
    expect(await region("Study")).toHaveTextContent(RULE_TEXT);
    expect(await within(rule).findByText("0 of 2 approvals")).toBeInTheDocument();
    await userEvent.type(within(rule).getByRole("textbox", { name: "Note (optional)" }), "Good.");
    await userEvent.click(within(rule).getByRole("button", { name: "Approve" }));
    expect(await within(rule).findByText("1 of 2 approvals")).toBeInTheDocument();
    expect(sentJson(api, DECIDE)).toEqual({ decision: "approve", note: "Good." });
    expect(within(rule).queryByRole("button", { name: "Approve" })).toBeNull();
    expect(rule).toHaveTextContent("A different person must also decide.");
  });

  it("shows who started the run and who changed a version", async () => {
    open(section({ proposals: [proposal({ version: 2 })] }), {
      [REVIEW]: { body: review({ version: 2, ...cannot("author") }) },
      "/api/v1/knowledge/RULE-0001": item(version({ status: "replaced" }), version({ version: 2, created_by: ME.id, reason: "Shorter." })),
    });
    const rule = await card();
    const writers = await within(rule).findByRole("list", { name: "Versions and their writers" });
    const [first, second] = within(writers).getAllByRole("listitem");
    expect(first).toHaveTextContent(/Version 1.*starter-1.*Study run\. Model: qwen3/);
    expect(second).toHaveTextContent(/Version 2.*You.*Shorter\./);
    expect(within(rule).getByText("You wrote this item. A different person must decide on it.")).toBeInTheDocument();
    expect(within(rule).queryByRole("button", { name: "Approve" })).toBeNull();
    expect(within(rule).queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("shows the refusal of the server at the control", async () => {
    open(section({ proposals: [proposal()] }), { [DECIDE]: errorAnswer(403, "author_cannot_approve") });
    const rule = await card();
    await userEvent.click(await within(rule).findByRole("button", { name: "Approve" }));
    expect(await within(rule).findByRole("alert")).toHaveTextContent("You had a part in this text, so you cannot decide on it. A different person must do it.");
  });

  it("shows the reason of the refusal at the control", async () => {
    open(section({ proposals: [proposal()] }), { [DECIDE]: refusal("study_comment") });
    const rule = await card();
    await userEvent.click(await within(rule).findByRole("button", { name: "Approve" }));
    expect(await within(rule).findByRole("alert")).toHaveTextContent("The study used your comment or your corrected answer. A different person must decide on it.");
  });

  it("an expert changes a proposal, and the page tells the effect first", async () => {
    const changed = section({ proposals: [proposal({ version: 2, review_item_id: "r2", data: ruleData({ do: textLine("Start now.") }) })] });
    const { api } = open(section({ proposals: [proposal()] }), {
      [`PUT ${PROPOSAL}`]: { body: changed },
      "/api/v1/review/r2": { body: review({ id: "r2", version: 2, ...cannot("author") }) },
    });
    const rule = await card();
    await userEvent.click(await within(rule).findByRole("button", { name: "Change the proposal" }));
    expect(rule).toHaveTextContent("After the save, you cannot approve or release this proposal. A different person must do it. The save removes the approvals of the present version.");
    const line = within(rule).getByRole("group", { name: "Do" });
    await userEvent.clear(within(line).getByRole("textbox"));
    await userEvent.type(within(line).getByRole("textbox"), "Start now.");
    await userEvent.type(within(rule).getByRole("textbox", { name: "Reason for the change (optional)" }), "Shorter.");
    await userEvent.click(within(rule).getByRole("button", { name: "Save a new version" }));
    expect(await within(rule).findByText("You wrote this item. A different person must decide on it.")).toBeInTheDocument();
    expect(sentJson(api, `PUT ${PROPOSAL}`)).toEqual({ base_version: 1, data: ruleData({ do: textLine("Start now.") }), reason: "Shorter." });
    expect(rule).toHaveTextContent("Start now.");
    expect(within(rule).queryByRole("button", { name: "Save a new version" })).toBeNull();
  });

  it("keeps the text of the user and shows the newer version after a conflict", async () => {
    const newer = section({ proposals: [proposal({ version: 2, data: ruleData({ what: textLine("A newer text.") }) })] });
    const { api } = open([{ body: section({ proposals: [proposal()] }) }, { body: section({ proposals: [proposal()] }) }, { body: newer }], {
      [`PUT ${PROPOSAL}`]: errorAnswer(409, "stale_version"),
    });
    const rule = await card();
    await userEvent.click(await within(rule).findByRole("button", { name: "Change the proposal" }));
    const line = within(rule).getByRole("group", { name: "Do" });
    await userEvent.type(within(line).getByRole("textbox"), " Today.");
    await userEvent.click(within(rule).getByRole("button", { name: "Save a new version" }));
    expect(await within(rule).findByText("A newer text.")).toBeInTheDocument();
    expect(within(rule).getByText(/A different person saved version 2/)).toBeInTheDocument();
    expect(within(line).getByRole("textbox")).toHaveValue("Do the next task. Today.");
    await userEvent.click(within(rule).getByRole("button", { name: "Save a new version" }));
    await waitFor(() => expect(sentJson(api, `PUT ${PROPOSAL}`)).toMatchObject({ base_version: 2 }));
  });

  it("keeps the text of the editor when the session ends", async () => {
    const { router } = open(section({ proposals: [proposal()] }), { [`PUT ${PROPOSAL}`]: NOT_LOGGED_IN });
    await press("Change the proposal");
    await userEvent.type(within(screen.getByRole("group", { name: "Do" })).getByRole("textbox"), " Today.");
    await press("Save a new version");
    await heading("Staff log in");
    await router.navigate(START);
    expect(within(await screen.findByRole("group", { name: "Do" })).getByRole("textbox")).toHaveValue("Do the next task. Today.");
  });

  it.each([
    ["a person of a different area", { body: ME }, proposal(), "forbidden"],
    ["an approved proposal", EXPERT, proposal({ status: "approved", review_status: "approved" }), "not_open"],
  ])("gives no editor for %s", async (_name, me, one, reason) => {
    open(section({ proposals: [one] }), { me, [REVIEW]: { body: review({ status: one.review_status, ...cannot(reason) }) } });
    const rule = await card();
    await within(rule).findByText("0 of 2 approvals");
    expect(within(rule).queryByRole("button")).toBeNull();
  });
});

describe("the answers and the next pass", () => {
  const ANSWER = "POST /api/v1/study-questions/q1/decision";
  const REPEAT = `POST ${SECTION}/repeat`;
  const answer = () => screen.findByRole("listitem", { name: "Why act?" });

  it("an expert corrects an answer, and the page tells the second-person rule first", async () => {
    const [first, second] = section().questions;
    const { api } = open(section(), {
      [ANSWER]: { body: section({ questions: [{ ...first, status: "corrected", correction: "Because it is your duty.", decided_by: ME.id }, second] }) },
    });
    const box = await answer();
    await userEvent.click(within(box).getByRole("button", { name: "Correct the answer" }));
    expect(box).toHaveTextContent("If a new pass uses your answer, a different person must approve the new proposals.");
    const field = within(box).getByRole("textbox", { name: "Your answer" });
    expect(field).toHaveFocus();
    await userEvent.type(field, "Because it is your duty.");
    await userEvent.click(within(box).getByRole("button", { name: "Save your answer" }));
    expect(await within(box).findByText("Because it is your duty.")).toBeInTheDocument();
    expect(sentJson(api, ANSWER)).toEqual({ decision: "correct", answer: "Because it is your duty." });
    expect(box).toHaveTextContent("Corrected");
    expect(box).toHaveFocus();
  });

  it("an expert approves an answer", async () => {
    const [first] = section().questions;
    const { api } = open(section(), { [ANSWER]: { body: section({ questions: [{ ...first, status: "approved" }] }) } });
    await userEvent.click(within(await answer()).getByRole("button", { name: "Approve the answer" }));
    await waitFor(() => expect(sentJson(api, ANSWER)).toEqual({ decision: "approve" }));
  });

  it("names the question of each decision button", async () => {
    open(section());
    for (const name of ["Approve the answer", "Reject the answer", "Correct the answer"]) {
      expect(within(await answer()).getByRole("button", { name })).toHaveAccessibleDescription("Why act?");
    }
  });

  it("loads the new state if an answer needs a judgement first", async () => {
    open([{ body: section() }, { body: section() }, { body: hidden() }], { [ANSWER]: errorAnswer(409, "judgement_required") });
    await userEvent.click(within(await answer()).getByRole("button", { name: "Approve the answer" }));
    expect(await screen.findByRole("heading", { level: 4, name: "Judge the verses first" })).toBeInTheDocument();
  });

  it.each([
    ["study_starter", "You started this study run. A different person must decide on it."],
    ["forbidden", "Your role does not permit a decision in this area."],
  ])("gives no decision on an answer if the server refuses it: %s", async (reason, text) => {
    open(section({ questions: section().questions.map((one) => ({ ...one, ...cannot(reason) })) }));
    // The reason is the same for each answer, so it shows one time.
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve the answer" })).toBeNull();
  });

  it("uses the fields of the server, and not the person who started the run", async () => {
    open(section(), { [RUNS]: { body: [run({ started_by: ME.id })] } });
    expect(within(await answer()).getByRole("button", { name: "Approve the answer" })).toBeInTheDocument();
  });

  it("shows the reason of a refusal at an answer", async () => {
    open(section(), { [ANSWER]: refusal("study_starter") });
    await userEvent.click(within(await answer()).getByRole("button", { name: "Approve the answer" }));
    expect(await within(await answer()).findByRole("alert")).toHaveTextContent("You started this study run.");
  });

  it("tells the rule at the comment field, and sends the comment to a new pass", async () => {
    const { api } = open(section(), {
      [REPEAT]: { status: 201, body: section({ id: "s2", pass_number: 2, status: "queued" }) },
      [RUN]: [{ body: { ...run(), sections: [row()] } }, { body: { ...run(), sections: [row({ id: "s2", pass_number: 2, status: "queued" })] } }],
      "/api/v1/study-sections/s2": { body: section({ id: "s2", pass_number: 2, status: "queued", understanding: [], questions: [] }) },
    });
    const field = await screen.findByRole("textbox", { name: "Comment for the next pass (optional)" });
    expect(field).toHaveAccessibleDescription("If you send a comment, a different person must approve the new proposals.");
    await userEvent.type(field, "Look at the exceptions.");
    await press("Study this section again");
    expect(await screen.findByText("The language model did not study this section yet.")).toBeInTheDocument();
    expect(sentJson(api, REPEAT)).toEqual({ comment: "Look at the exceptions." });
  });

  it("tells that a new pass needs new information", async () => {
    open(section(), { [REPEAT]: errorAnswer(422, "comment_needed") });
    await press("Study this section again");
    expect(await screen.findByText("Write a comment, or correct an answer first.")).toBeInTheDocument();
  });
});

describe("the links to other books", () => {
  const DECIDE = "POST /api/v1/study-links/l1/decision";
  const card = () => screen.findByRole("listitem", { name: "Link 1" });
  const OPEN = { status: "open", type: null, link_item_id: null, link_status: null, review_item_id: null, review_status: null } as const;

  it("shows the exact words, the schools, the reason, and the two verses together", async () => {
    open(section({ links: [link()] }), { "/api/v1/review/r7": { body: review({ id: "r7", item_type: "link" }) } });
    const one = await card();
    expect(one).toHaveTextContent("RULE-0001 supports CLAIM-0008");
    expect(one).toHaveTextContent("The two verses teach steady work.");
    expect(one).toHaveTextContent("work is your right");
    expect(one).toHaveTextContent("for a long time");
    expect(one).toHaveTextContent("School: Advaita");
    expect(one).toHaveTextContent("School: Not stated");
    expect(one).toHaveTextContent("Model: qwen3 · Models that agree: 1");
    expect(within(one).getByText("स तु दीर्घकाल")).not.toBeVisible();
    await userEvent.click(within(one).getByText("Show the two verses"));
    expect(within(one).getByText("स तु दीर्घकाल")).toBeVisible();
    expect(await within(one).findByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it.each([
    ["Draft", { status: "accepted", link_status: "draft" }],
    ["Approved", { status: "proposed", link_status: "approved" }],
    ["Rejected", { status: "proposed", link_status: "rejected" }],
    ["Accepted", { ...OPEN, status: "accepted", kind: "same_item" }],
  ] as const)("shows the true state of a link: %s", async (state, change) => {
    open(section({ links: [link(change)] }), { "/api/v1/review/r7": { body: review({ id: "r7", item_type: "link" }) } });
    const head = within(await card()).getByText("Link 1").parentElement;
    expect(head).toHaveTextContent(`Link 1${state}`);
  });

  it("an expert gives the type if the model is not sure", async () => {
    const made = link({ status: "accepted", type: "bridges_to" });
    const { api } = open(section({ links: [link(OPEN)] }), {
      [DECIDE]: { body: section({ links: [made] }) },
      "/api/v1/review/r7": { body: review({ id: "r7", item_type: "link", ...cannot("author") }) },
    });
    const one = await card();
    expect(one).toHaveTextContent("The model is not sure of the relation.");
    expect(one).toHaveTextContent("If you give the type, you cannot approve or release the link. A different person must do it.");
    const choice = within(one).getByRole("combobox", { name: "Type of the relation" });
    expect(within(choice).getAllByRole("option")).toHaveLength(7);
    await userEvent.click(within(one).getByRole("button", { name: "Propose the link" }));
    expect(within(one).getByText("Select the type first.")).toBeInTheDocument();
    expect(api.count(DECIDE)).toBe(0);
    await userEvent.selectOptions(choice, "bridges_to");
    await userEvent.click(within(one).getByRole("button", { name: "Propose the link" }));
    expect(await within(one).findByText("You wrote this item. A different person must decide on it.")).toBeInTheDocument();
    expect(sentJson(api, DECIDE)).toEqual({ decision: "accept", type: "bridges_to" });
  });

  it("an expert accepts new evidence for a present item without a type", async () => {
    const same = link({ ...OPEN, kind: "same_item", from_item: null, to_passage: null });
    const { api } = open(section({ links: [same] }), {
      [DECIDE]: { body: section({ links: [{ ...same, status: "accepted" }] }) },
    });
    const one = await card();
    expect(one).toHaveTextContent("This verse says the same as CLAIM-0008.");
    await userEvent.click(within(one).getByRole("button", { name: "Accept as new evidence" }));
    expect(await within(one).findByRole("link", { name: "Rule updates" })).toHaveAttribute("href", "/staff/updates");
    expect(sentJson(api, DECIDE)).toEqual({ decision: "accept" });
  });

  it("tells why a person cannot decide on an open link", async () => {
    open(section({ links: [link({ ...OPEN, ...cannot("study_starter") })] }));
    const one = await card();
    expect(one).toHaveTextContent("You started this study run. A different person must decide on it.");
    expect(within(one).queryByRole("button")).toBeNull();
    expect(within(one).queryByRole("combobox")).toBeNull();
  });

  it("gives no reason at a link that has its decision", async () => {
    open(section({ links: [link({ ...OPEN, status: "rejected", ...cannot("already_decided") })] }));
    const one = await card();
    expect(one).toHaveTextContent("Rejected");
    expect(one).not.toHaveTextContent("You already approved or rejected this item.");
  });

  it("shows the refusal of the server at an open link", async () => {
    open(section({ links: [link(OPEN)] }), { [DECIDE]: errorAnswer(409, "already_decided") });
    const one = await card();
    await userEvent.click(within(one).getByRole("button", { name: "Reject the link" }));
    expect(await within(one).findByRole("alert")).toHaveTextContent("A different person already decided. The page shows the new state.");
  });

  it("tells that there is no link", async () => {
    open(section());
    expect(await screen.findByText("The study found no link to a different book. It does not show a pair with no relation.")).toBeInTheDocument();
  });
});
