import type { ForgeDraft } from "../api/forge";
import type { DataStep, ItemData } from "../api/knowledge";
import { RULE_LINES, STEP_LINES, type RuleLine } from "../api/engine";

export const DRAFT_ID = "00000000-0000-4000-8000-000000000001";
export const DRAFT = `/api/v1/forge/drafts/${DRAFT_ID}`;

export const textLine = (text: string, change: Partial<RuleLine> = {}): RuleLine => ({
  text,
  label: "INFERENCE",
  passage_item_id: null,
  ...change,
});

export function ruleData(change: ItemData = {}): ItemData {
  return {
    ...Object.fromEntries(RULE_LINES.map((name) => [name, textLine("Not stated")])),
    what: textLine("Act, and do not claim the fruit.", { label: "TEXT", passage_item_id: "p1" }),
    why: textLine("The fruit is not in your control.", { label: "COMMENTATOR", passage_item_id: "p1" }),
    do: textLine("Do the next task."),
    evidence_groups: [["p1"]],
    rule_type: "INTERPRETIVE",
    school: "Not stated",
    risk: "high",
    condition_expr: null,
    exception_expr: null,
    computable_id: null,
    needed_facts: ["role"],
    ...change,
  };
}

export function dataStep(id: string, action: string, change: Partial<DataStep> = {}): DataStep {
  const none = Object.fromEntries(STEP_LINES.map((name) => [name, textLine("Not stated")]));
  return { ...(none as Record<(typeof STEP_LINES)[number], RuleLine>), id, action: textLine(action), computable_id: null, next: [], ...change };
}

export function procedureData(change: ItemData = {}): ItemData {
  return ruleData({
    rule_type: "PROCEDURE",
    purpose: textLine("Eat in moderation."),
    materials: [textLine("Warm food.")],
    steps: [
      dataStep("check", "Ask if you are hungry.", {
        why: textLine("A habit is not hunger.", { label: "TEXT", passage_item_id: "p1" }),
        next: [{ condition_expr: { eq: ["is_hungry", true] }, go_to: "eat" }],
      }),
      dataStep("wait", "Wait for some time."),
      dataStep("eat", "Eat slowly."),
    ],
    ...change,
  });
}

/** The draft before the judgement of an expert: the server hides its text. */
export function hiddenDraft(change: Partial<ForgeDraft> = {}): ForgeDraft {
  return forgeDraft({ state: "expert_review", label: null, judgement_needed: true, ...change });
}

export function forgeDraft(change: Partial<ForgeDraft> = {}): ForgeDraft {
  return {
    id: DRAFT_ID,
    state: "temp",
    label: "Work and its fruit",
    area: "gita_yoga",
    passage_item_ids: ["p1"],
    connection: null,
    claims: [],
    rule: null,
    doubts: [],
    counter_cases: [],
    line_changes: [],
    questions: [],
    expert_note: null,
    revision: 4,
    node_code: null,
    created_at: "2026-12-20T10:00:00Z",
    expires_at: "2027-01-19T10:00:00Z",
    judgement_needed: false,
    no_source: false,
    judgement: null,
    llm_step: null,
    llm_error: null,
    safety_flags: [],
    passages: [
      { item_id: "p1", ref: "BG 2.47", text: "कर्मण्येवाधिकारस्ते", translation: "Thy business is with the action only." },
    ],
    ...change,
  };
}
