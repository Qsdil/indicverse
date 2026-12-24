// These types match the JSON of backend/app/modules/bin/routes.py and of
// backend/app/modules/knowledge/updates.py (the function "present").
import type { ItemData } from "./knowledge";

export type BinItemType = "passage" | "translation" | "commentary";

/** What a delete does to a rule or to a summary of a rule. */
export interface Effect {
  type?: string;
  code?: string;
  version?: number;
  item_id?: string;
  effect: "suspended" | "stale" | "deleted";
}

/** The JSON of GET /api/v1/bin/impact/{item_type}/{item_id}. */
export interface Impact {
  rules: Effect[];
  links: string[];
  summaries: Effect[];
  answers: number;
  personal_rules: number;
  drafts: number;
  token: string;
}

export interface BinItem {
  id: string;
  item_type: BinItemType;
  item_id: string;
  ref: string;
  area: string;
  reason: string;
  impact: Omit<Impact, "token">;
  deleted_at: string;
  restored_at: string | null;
  restore_reason: string | null;
  purged_at: string | null;
}

export interface PurgeLines {
  removed: string[];
  unclear: string[];
  token: string;
}

export interface Purged {
  row: BinItem;
  lost: string[];
  remaining: string[];
  removed_lines: number;
  unclear: string[];
}

export interface Notice {
  id: string;
  kind: string;
  data: { ref?: string; rules?: number };
  created_at: string;
  read_at: string | null;
}

export const DECISIONS = ["accept", "edit", "reject", "keep_both", "ask_expert"] as const;
export type UpdateDecision = (typeof DECISIONS)[number];

/** The newest run of a test set in which the engine examined the version. */
export interface TestRun {
  run_id: string;
  set: string;
  set_version: number;
  status: "passed" | "failed" | "measured";
  at: string;
  cases: number;
  passed: number;
  /** The keys of the failed cases. */
  failed: string[];
}

/** One item of GET /api/v1/rule-updates. */
export interface RuleUpdate {
  id: string;
  code: string;
  area: string;
  trigger: string;
  kind: string;
  /** The fields depend on the trigger. */
  evidence: { text?: string | null; passage_item_id?: string };
  decision: UpdateDecision | null;
  reason: string | null;
  at: string;
  /** The delete that caused the update. */
  removal: { bin_id: string; ref: string; reason: string; at: string } | null;
  /** A rule with the status "suspended" was stopped by a delete. It takes no decision. */
  old: { version: number; label: string; data: ItemData; status: string; tests: TestRun[] };
  /** The label and the data are null before the judgement of the user (R5). */
  new: {
    version: number;
    label: string | null;
    data: ItemData | null;
    status: string;
    tests: TestRun[];
    judgement_needed: boolean;
    review_item_id: string | null;
    source_passage_ids: string[];
  } | null;
}
