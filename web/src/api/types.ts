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
  page_image_url: string | null;
}

export interface QuoteCheckResponse {
  verdict: Verdict;
  input_script: InputScript;
  editions_searched: EditionInfo[];
  results: QuoteResult[];
  input_too_short: boolean;
}

export interface QuoteCheckRequest {
  text: string;
  ui_language: UiLanguage;
  consent: boolean;
}
