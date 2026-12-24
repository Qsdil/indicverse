// These types match the JSON of backend/app/modules/questions/routes.py.
export interface EverydayQuestion {
  language: "en" | "hi";
  text: string;
}

/** The JSON of the two routes of /api/v1/knowledge/{code}/questions. */
export interface RuleQuestions {
  rule_version: number;
  /** The newest version of the questions. It is null if the rule has none. */
  version: number | null;
  status: "draft" | "approved" | "rejected" | "replaced" | null;
  /** The questions are for a different version of the rule, so the search does not use them. */
  stale: boolean;
  /** The version that the search uses. */
  used_version: number | null;
  model: string | null;
  review_item_id: string | null;
  review_status: string | null;
  questions: EverydayQuestion[];
}
