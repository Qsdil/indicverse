// These types match the JSON of POST /api/v1/quote/check (backend/app/modules/quote/routes.py).

export type Verdict = "found" | "close_match" | "not_found";
export type MatchKind = "reference" | "exact" | "chars" | "translation" | "semantic";
export type UiLanguage = "en" | "hi";
export type InputScript = "devanagari" | "iast" | "latin";

// The API sends this value for a missing text field.
export const NOT_STATED = "Not stated";

export interface Token {
  text: string;
  same: boolean;
}

export interface ComparisonRow {
  pada_index: number;
  stored: Token[];
  user: Token[];
}

export interface Nameboard {
  dev: string;
  iast: string;
  en: string;
  hi: string;
}

export interface EditionInfo {
  code: string;
  title: string;
  year: number | null;
}

export interface QuoteTranslation {
  text: string;
  translator: string;
  language: string;
}

export interface QuoteCredits {
  edition: string;
  translator: string;
  approver: string;
  version: number;
}

export interface QuoteResult {
  ref: string;
  match_kind: MatchKind;
  score: number;
  nameboard: Nameboard;
  edition: EditionInfo;
  padas: string[];
  comparison: ComparisonRow[];
  translation: QuoteTranslation | null;
  credits: QuoteCredits;
  /** The URLs of the public page images of the verse, in the order of the text. */
  page_images: string[];
  /** The page number of each URL in "page_images". */
  page_numbers: number[];
  /** The quote is an exact part of the stored text, and not all of it. */
  is_part: boolean;
  /** The reference that the user typed, if it is not the reference of this verse. */
  typed_ref: string | null;
  /** The language of the text that matched. It is null if the Sanskrit text matched. */
  matched_language: string | null;
}

/** One part of a paste. A speaker line that is correct is "found", and it has no results. */
export interface QuotePart {
  text: string;
  verdict: Verdict;
  input_script: InputScript;
  input_too_short: boolean;
  results: QuoteResult[];
  /** The part of the text that the check used. It is null if the check used all the text. */
  compared_text: string | null;
}

export interface QuoteCheckResponse {
  /** The text needed the search by meaning, but this search did not run. */
  semantic_skipped: boolean;
  verdict: Verdict;
  input_script: InputScript;
  editions_searched: EditionInfo[];
  results: QuoteResult[];
  input_too_short: boolean;
  /** Empty if the text was checked as one text. Else "results" is empty. */
  parts: QuotePart[];
  /** The part of the text that the check used. It is null if the check used all the text. */
  compared_text: string | null;
}

export interface QuoteCheckRequest {
  text: string;
  ui_language: UiLanguage;
  consent: boolean;
}
