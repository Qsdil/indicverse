// These types match the JSON of the Ask routes (backend/app/modules/engine).
import type { Condition } from "./knowledge";
import type { EditionInfo, Nameboard, QuoteCredits, QuoteTranslation, UiLanguage } from "./types";

export type FactKind = "text" | "number" | "bool";
export type FactValue = boolean | number | string;

export interface FactQuestion {
  name: string;
  question: string;
  kind: FactKind;
  /** Only a text fact can have choices. */
  choices: string[];
}

export const TEXT_FACTS = ["who", "goal", "limits", "time", "place"] as const;
export type TextFact = (typeof TEXT_FACTS)[number];

export interface Facts extends Record<TextFact, string> {
  values: Record<string, FactValue>;
}

export type RuleOutcome = "applies" | "does_not_apply" | "needs_facts" | "shown_only";
export type AnswerLabel = "PAGE" | "APPROVED" | "RECALLED" | "INFERENCE" | "UNKNOWN";
export type LineLabel = "TEXT" | "COMMENTATOR" | "INFERENCE";

/** The names of the lines of a rule, in the order of the backend. */
export const RULE_LINES = [
  "what",
  "why",
  "how",
  "when",
  "where",
  "who",
  "do",
  "do_not",
  "condition",
  "exception",
  "voice",
  "reference",
] as const;
export type LineName = (typeof RULE_LINES)[number];

export interface RuleLine {
  text: string;
  label: LineLabel;
  passage_item_id: string | null;
}

/** The names of the lines of a step, in the order of the backend. */
export const STEP_LINES = ["action", "why", "when", "where", "how", "use", "result", "caution"] as const;
export type StepLineName = (typeof STEP_LINES)[number];

/** A step of a procedure. The first true condition of `next` gives the step after it. */
export interface ProcedureStep extends Record<StepLineName, RuleLine> {
  id: string;
  next: { condition_expr: Condition; go_to: string }[];
}

/** One comparison of the condition or of the exception of a rule. */
export interface TraceStep {
  part: "condition" | "exception";
  /** The place in the expression, for example "all[1].not". */
  path: string;
  op: "eq" | "in" | "lt" | "gt" | "exists";
  fact: string;
  expected: FactValue | FactValue[] | null;
  given: FactValue | null;
  value: "true" | "false" | "unknown";
  reason: "fact_missing" | "type_mismatch" | null;
}

/** A stable code of an engine text, with its values. The page translates it. */
export interface Coded {
  code: string;
  values: Record<string, string | string[]>;
}

export interface Computed {
  id: string;
  version: number;
  value: string;
  /** The English texts. An answer from before the codes has only these. */
  steps: string[];
  unit_note: string;
  step_codes: Coded[];
  unit_note_code: string | null;
}

export interface CitedPassage {
  item_id: string;
  ref: string;
  nameboard: Nameboard;
  edition: EditionInfo;
  padas: string[];
  translation: QuoteTranslation | null;
  credits: QuoteCredits;
  page_images: string[];
  page_numbers: number[];
}

/** A step of an answer: the approved lines, and what the facts tell about them. */
export interface AnswerStep extends ProcedureStep {
  computed: Computed | null;
  note: string | null;
  note_code: Coded | null;
  /** Null: it is the last step, or a fact is missing, or the application only shows the rule. */
  next_step: string | null;
}

export type RuleMark = "update pending" | "reference removed" | "rule removed" | "newer version";

export interface RuleResult {
  item_id: string;
  code: string;
  version: number;
  label: string;
  school: string;
  rule_type: string;
  library: string;
  outcome: RuleOutcome;
  trace: TraceStep[];
  /** The exception of the rule is true. */
  excluded: boolean;
  /** A rule that does not apply has only the lines that tell why. */
  lines: Partial<Record<LineName, RuleLine>>;
  passages: CitedPassage[];
  computed: Computed | null;
  /** An English text of the engine. An answer from before the codes has only this. */
  note: string | null;
  note_code: Coded | null;
  /** No expert wrote this rule. */
  is_sample: boolean;
  marks: RuleMark[];
  /** The codes of the rules that also apply and that are an exception to this rule. */
  exceptions: string[];
  /** The fixed text of each procedure, in the language of the answer. */
  caution: string | null;
  /** The parts of a procedure that applies or that the application shows. */
  purpose: RuleLine | null;
  materials: RuleLine[];
  steps: AnswerStep[];
}

export interface Conflict {
  rule: string;
  other_rule: string;
  other_school: string;
  kind: "contradicts" | "action";
}

export interface SchoolGroup {
  school: string;
  results: RuleResult[];
  conflicts_with: Conflict[];
}

export interface Statement {
  text: string;
  label: AnswerLabel;
  /** The codes of the rules and the references of the passages. */
  sources: string[];
  origin: "rule" | "llm" | "engine";
}

export interface Premise {
  said: string;
  contradicted_by: {
    code: string;
    version: number;
    text: string;
    passages: CitedPassage[];
    marks: RuleMark[];
  }[];
}

export interface EngineAnswer {
  id: string | null;
  verdict: "answered" | "needs_facts" | "no_rule" | "blocked" | "path_off";
  language: UiLanguage;
  message: string | null;
  support: string;
  care: boolean;
  care_message: string | null;
  query_class: string | null;
  facts: Facts;
  groups: SchoolGroup[];
  questions: FactQuestion[];
  statements: Statement[];
  premises: Premise[];
  llm_used: boolean;
  search_complete: boolean;
  /** False if a limit dropped an approved exception of a rule. */
  exceptions_complete: boolean;
  exceptions_note: string | null;
  exceptions_note_code: Coded | null;
}

/** The answer of POST /api/v1/ask. A blocked question has an answer and no situation. */
export interface Asked {
  situation_id: string | null;
  language: UiLanguage;
  facts: Facts;
  /** The form of each fact in "facts.values". */
  known: FactQuestion[];
  /** The facts that a rule needs and that are not known. */
  questions: FactQuestion[];
  support: string;
  care: boolean;
  care_message: string | null;
  llm_available: boolean;
  answer: EngineAnswer | null;
}

export type NodeStatus =
  | "draft"
  | "approved"
  | "rejected"
  | "released"
  | "replaced"
  | "stale"
  | "suspended"
  | "purged";
