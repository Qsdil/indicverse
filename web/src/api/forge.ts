// These types match the JSON of backend/app/modules/forge/routes.py.
import type { RuleLine } from "./engine";
import type { ItemData, PassageRef } from "./knowledge";

export const CONNECTIONS = ["citation", "commentary", "same_concept", "analogy"] as const;
export type Connection = (typeof CONNECTIONS)[number];
export type DraftState = "temp" | "expert_review" | "expert_approved" | "user_approved" | "stored";

/** A line that lost its label, or a verse that changed. */
export interface LineChange {
  /** The name of a line, "claims.N", "evidence_groups", or "passages". */
  line: string;
  old_label: string | null;
  passage_item_id: string | null;
}

/** A line with a blocked topic. The engine does not use an item with a flag. */
export interface SafetyFlag {
  /** "label", "school", the name of a line, "needed_facts.NAME", or "rule" for the lines together. */
  line: string;
  topics: string[];
}

/** A draft in a list. */
export interface ForgeDraftRow {
  id: string;
  state: DraftState;
  /** Null before the judgement of the expert. The other texts are then empty too. */
  label: string | null;
  area: string;
  passage_item_ids: string[];
  connection: Connection | null;
  claims: RuleLine[];
  rule: ItemData | null;
  doubts: string[];
  counter_cases: string[];
  line_changes: LineChange[];
  questions: string[];
  expert_note: string | null;
  revision: number;
  node_code: string | null;
  created_at: string;
  /** Only a draft in the state "temp" expires. */
  expires_at: string;
  /** The expert must read the verses and judge them first (R5). */
  judgement_needed: boolean;
  /** No released verse supports the draft. */
  no_source: boolean;
  /** For an expert: the own judgement. For the owner: the newest one, after the review. */
  judgement: string | null;
  /** The step of the language model that runs now. */
  llm_step: { step: "claims" | "rule"; since: string } | null;
  /** The error code of the last step. */
  llm_error: string | null;
}

export interface ForgeDraft extends ForgeDraftRow {
  /** A verse that is no longer released is not here. */
  passages: (PassageRef & { text: string; translation: string | null })[];
  /** The flags of the saved text. */
  safety_flags: SafetyFlag[];
}

/** A released verse of GET /api/v1/forge/passages. */
export interface FoundVerse extends PassageRef {
  text: string;
  translation: string | null;
  edition_code: string;
  edition_title: string;
}

export interface ForgeConflict {
  item_id: string;
  version: number;
  code: string;
  label: string;
  reasons: string[];
  do: string;
  do_not: string;
  /** The codes of the other rules of the list that contradict this rule. */
  contradicts: string[];
}
