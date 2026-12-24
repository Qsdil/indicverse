// These types match the JSON of backend/app/modules/knowledge (routes.py and types.py), and the
// condition forms of backend/app/modules/engine/conditions.py.
import type { SafetyFlag } from "./forge";
import type { FactKind, FactValue, LineName, NodeStatus, ProcedureStep, RuleLine } from "./engine";

/** A condition is an object with one operator. */
export type Condition =
  | { all: Condition[] }
  | { any: Condition[] }
  | { not: Condition }
  | { eq: [string, FactValue] }
  | { lt: [string, number] }
  | { gt: [string, number] }
  | { in: [string, FactValue[]] }
  | { exists: string };

interface NeededFact {
  name: string;
  kind: FactKind;
  choices: string[];
  question_en: string | null;
  question_hi: string | null;
}

export const NODE_TYPES = [
  "source",
  "passage",
  "word",
  "sense",
  "entity",
  "claim",
  "rule",
  "principle",
  "problem",
  "idea",
  "question",
  "shelf",
] as const;

export const NODE_STATES = [
  "draft",
  "approved",
  "released",
  "stale",
  "rejected",
  "replaced",
  "suspended",
  "purged",
] as const satisfies NodeStatus[];

export const RULE_TYPES = ["COMPUTABLE", "CONDITIONAL", "INTERPRETIVE", "PROCEDURE"];

/** The data of a node. A rule and a claim have 12 lines. The other types have only a note. */
export type ItemData = Partial<Record<LineName | "note", RuleLine>> & {
  evidence_groups?: string[][];
  rule_type?: string;
  school?: string;
  risk?: string;
  condition_expr?: Condition | null;
  exception_expr?: Condition | null;
  computable_id?: string | null;
  needed_facts?: (string | NeededFact)[];
  /** Only a procedure has a text in these fields. */
  purpose?: RuleLine;
  materials?: RuleLine[];
  steps?: DataStep[];
};

export interface DataStep extends ProcedureStep {
  computable_id: string | null;
}

export interface KnowledgeItem {
  item_id: string;
  version: number;
  type: string;
  code: string;
  /** The label, the data, and the reason are null before the judgement of the user (R5). */
  label: string | null;
  data: ItemData | null;
  area: string;
  status: NodeStatus;
  library: "shared" | "personal";
  owner_id: string | null;
  created_by: string;
  created_at: string;
  reason: string | null;
  /** A rollback can use only a version that had a release. */
  had_release: boolean;
  /** The user must judge the source verses first. The review item takes the judgement. */
  judgement_needed: boolean;
  review_item_id: string | null;
  source_passage_ids: string[];
  /** Only one item has it, not the list. */
  safety_flags?: SafetyFlag[];
}

/** The ends, the type, and the weight are null before the judgement of the user. */
export interface KnowledgeLink {
  item_id: string;
  version: number;
  from_item_id: string | null;
  to_item_id: string | null;
  type: string | null;
  weight: number | null;
  status: NodeStatus;
  judgement_needed: boolean;
  review_item_id: string | null;
}

/** The JSON of GET /api/v1/knowledge/{code}. */
export interface ItemDetail {
  code: string;
  item_id: string;
  versions: KnowledgeItem[];
  links: KnowledgeLink[];
}

/** A verse that a line can refer to. */
export interface PassageRef {
  item_id: string;
  ref: string;
}
