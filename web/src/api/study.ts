// These types match the JSON of backend/app/modules/study/routes.py.
import type { RuleLine } from "./engine";
import type { ItemData, PassageRef } from "./knowledge";

/** Tell if the present user can approve or reject. The judgement of the verses is separate. */
export interface CanDecide {
  can_decide: boolean;
  /** The server can add a new reason. It is null only if the user can decide. */
  cannot_decide_reason: string | null;
}

export type SectionStatus = "queued" | "waiting" | "done" | "failed";

export interface StudyRun {
  id: string;
  edition_id: string;
  edition_code: string;
  /** Null: the study has all the chapters. */
  chapter: number | null;
  status: "running" | "paused" | "done";
  model: string;
  prompt_version: string;
  started_by: string;
  created_at: string;
  /** The number of the sections for each status. */
  counts: Record<SectionStatus, number>;
}

interface SectionRow {
  id: string;
  pass_number: number;
  passage_item_ids: string[];
  status: SectionStatus;
  error: string | null;
}

export interface StudyRunDetail extends StudyRun {
  /** The newest pass of each section. */
  sections: SectionRow[];
}

export interface StudyPassage extends PassageRef {
  version: number;
  text: string;
  translation: string | null;
}

export interface StudyQuestion extends CanDecide {
  id: string;
  kind: string;
  question: string;
  answer: string;
  label: "PAGE" | "APPROVED" | "RECALLED" | "UNKNOWN";
  /** The verses of a PAGE answer, or the knowledge items of an APPROVED answer. */
  source_item_ids: string[];
  status: "open" | "approved" | "corrected" | "rejected";
  correction: string | null;
  decided_by: string | null;
}

export interface StudyProposal extends CanDecide {
  id: string;
  kind: "claim" | "rule" | "procedure";
  item_id: string;
  code: string;
  version: number;
  status: string;
  /** The label and the data are null before the judgement, and after the delete of a verse. */
  label: string | null;
  data: ItemData | null;
  doubts: string[];
  judgement_needed: boolean;
  review_item_id: string | null;
  review_status: string | null;
}

interface ItemRef {
  item_id: string;
  code: string;
  label: string;
}

export const STUDY_LINK_TYPES = [
  "supports",
  "contradicts",
  "exception_to",
  "comments_on",
  "variant_of",
  "bridges_to",
] as const;

export interface StudyLink extends CanDecide {
  id: string;
  /** `same_item`: the verse says the same as a present item, so it is possibly new evidence. */
  kind: "link" | "same_item";
  /** `open` waits for a type or a decision here. `proposed` has its own review. */
  status: "open" | "proposed" | "accepted" | "rejected" | "replaced";
  model: string;
  models_agree: number;
  link_item_id: string | null;
  link_status: string | null;
  review_item_id: string | null;
  review_status: string | null;
  from_passage: StudyPassage | null;
  to_passage: StudyPassage | null;
  /** Each field after this one is null before the judgement, and after the delete of a verse. */
  judgement_needed: boolean;
  /** Null also if the model is not sure of the relation. */
  type: (typeof STUDY_LINK_TYPES)[number] | null;
  reason: string | null;
  from_item: ItemRef | null;
  to_item: ItemRef | null;
  words_from: string | null;
  words_to: string | null;
  school_from: string | null;
  school_to: string | null;
}

export interface StudySection {
  id: string;
  run_id: string;
  position: number;
  pass_number: number;
  passes: { id: string; pass_number: number }[];
  status: SectionStatus;
  error: string | null;
  area: string;
  model: string;
  judgement_needed: boolean;
  reference_removed: boolean;
  passages: StudyPassage[];
  comment: string | null;
  understanding: RuleLine[];
  questions: StudyQuestion[];
  proposals: StudyProposal[];
  links: StudyLink[];
}
