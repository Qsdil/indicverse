// These values match the Literal types in backend/app/modules/auth/models.py and register/routes.py.
export const AREAS = ["gita_yoga", "mathematics", "jyotisha", "mantra_tantra", "ayurveda"];
export const PERIODS = ["ancient", "medieval", "modern"];
export const RIGHTS = ["unknown", "public_domain", "licensed", "permission"];
export const TAGS = [
  "shruti",
  "vedanga",
  "upanga",
  "upaveda",
  "itihasa",
  "darshana",
  "agama_tantra",
  "stotra_kavya_niti",
  "kala",
  "regional",
  "other_traditions",
  "unplaced",
];

/** The name of a language in the user language. */
export function languageName(code: string, ui: string): string {
  try {
    return new Intl.DisplayNames(ui, { type: "language" }).of(code) ?? code;
  } catch {
    return code;
  }
}
