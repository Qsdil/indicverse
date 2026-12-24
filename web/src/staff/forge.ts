import { useLocation } from "react-router";
import type { Connection, DraftState, ForgeDraft } from "../api/forge";
import type { RuleLine } from "../api/engine";
import type { ItemData } from "../api/knowledge";
import type { IconName } from "../components/LabelMark";
import { EMPTY_PROCEDURE, isProcedure, needsPassage, readData, readLine, writeData, writeLine, type DataDraft } from "../components/ruleData";

export const DRAFTS = "/api/v1/forge/drafts";
export const REVIEWS = "/api/v1/forge/reviews";

/** The Rule Forge is a reader page and a staff page. Give the path of the present one. */
export function useForgeBase(): string {
  return useLocation().pathname.startsWith("/staff") ? "/staff/forge" : "/forge";
}

export const STATE_MARKS: Record<DraftState, { icon: IconName; tone?: "approved" | "pending" }> = {
  temp: { icon: "text" },
  expert_review: { icon: "clock", tone: "pending" },
  expert_approved: { icon: "check", tone: "approved" },
  user_approved: { icon: "check", tone: "approved" },
  stored: { icon: "check" },
};

export const FORGE_ERRORS = {
  stale_version: "forge.error.stale",
  llm_unavailable: "forge.error.noText",
  passage_not_released: "forge.error.notReleased",
  too_many_drafts: "forge.error.tooMany",
  wrong_state: "forge.error.state",
  no_rule: "forge.error.noRule",
  no_evidence: "forge.error.noEvidence",
  invalid_data: "knowledge.error.data",
  invalid_condition: "ruleEdit.error.condition",
  unknown_computable: "ruleEdit.error.function",
  fact_kind_conflict: "ruleEdit.error.factKind",
  unknown_passage: "ruleEdit.error.passage",
};

export type StepKind = NonNullable<ForgeDraft["llm_step"]>["step"];

/** The parts of a draft that the owner can edit. A text that is not stated is empty. */
export interface Edit {
  label: string;
  connection: Connection | "";
  claims: RuleLine[];
  rule: DataDraft;
  doubts: string[];
  counter_cases: string[];
  /** The questions for the expert. */
  questions: string[];
}

/** Tell if the user started a rule. A rule that nobody started is not a rule with empty lines. */
export function hasOwnRule(edit: Edit): boolean {
  return JSON.stringify(edit.rule) !== JSON.stringify(readData("rule", {}));
}

export function readEdit(draft: ForgeDraft): Edit {
  return {
    label: draft.label ?? "",
    connection: draft.connection ?? "",
    claims: draft.claims.map(readLine),
    rule: readData("rule", draft.rule ?? {}),
    doubts: draft.doubts,
    counter_cases: draft.counter_cases,
    questions: draft.questions.length > 0 ? draft.questions : [""],
  };
}

/**
 * Give the edit for a save before the language model writes a procedure. An edit with steps becomes
 * a procedure, because a save with a different type removes the steps of a person. The server
 * refuses a procedure with no steps, so a procedure that nobody started keeps the old type until then.
 */
export function beforeSteps(edit: Edit, draft: ForgeDraft): Edit {
  const { rule } = edit.rule;
  if (!rule) return edit;
  const typed = (rule_type: string) => ({ ...edit, rule: { ...edit.rule, rule: { ...rule, rule_type } } });
  if (rule.procedure?.steps.length) return isProcedure(rule) ? edit : typed("PROCEDURE");
  const started = JSON.stringify(rule.procedure ?? EMPTY_PROCEDURE) !== JSON.stringify(EMPTY_PROCEDURE);
  if (!isProcedure(rule) || started) return edit;
  return typed(draft.rule?.rule_type ?? "INTERPRETIVE");
}

/** Give the texts that are not empty. */
export const statedTexts = (values: string[]) => values.map((text) => text.trim()).filter(Boolean);

interface Body {
  /** The revision that the page read. The server refuses a save over a different one. */
  revision: number;
  label: string;
  connection?: Connection;
  claims: RuleLine[];
  rule?: ItemData;
  doubts: string[];
  counter_cases: string[];
}

/** Give the body of a save. `wrong` is true if the user must correct a field first. */
export function writeEdit(edit: Edit, draft: ForgeDraft): { body: Body; wrong: boolean } {
  const rule = writeData(edit.rule);
  const hasRule = draft.rule !== null || hasOwnRule(edit);
  const label = edit.label.trim();
  return {
    body: {
      revision: draft.revision,
      label,
      ...(edit.connection ? { connection: edit.connection } : {}),
      claims: edit.claims.filter(({ text }) => text.trim()).map(writeLine),
      ...(hasRule ? { rule: rule.data } : {}),
      doubts: statedTexts(edit.doubts),
      counter_cases: statedTexts(edit.counter_cases),
    },
    wrong: !label || edit.claims.some(needsPassage) || (hasRule && rule.wrong),
  };
}
